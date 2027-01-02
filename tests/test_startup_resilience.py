import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QSysInfo
from PySide6.QtWidgets import QApplication
from boyo.config import Runtime
from boyo.instance import SingleInstance
from boyo.settings_io import atomic_json


def sharing_conflict():
    error = PermissionError("temporary sharing conflict")
    error.winerror = 5
    return error


class StartupResilienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_atomic_replace_retries_windows_sharing_violation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "binding.json"
            path.write_text('{"old":true}', encoding="utf-8")
            real_replace = os.replace
            attempts = []
            def replace(src, dst):
                attempts.append(src)
                if len(attempts) < 3:
                    raise sharing_conflict()
                return real_replace(src, dst)
            with patch("boyo.settings_io.os.replace", side_effect=replace), patch("boyo.settings_io.time.sleep"):
                atomic_json(path, {"new": True})
            self.assertEqual(len(attempts), 3)
            self.assertEqual(json.loads(path.read_text()), {"new": True})
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_settings_flush_failure_preserves_original_and_cleans_temporary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "binding.json"
            path.write_bytes(b'{"old":true}')
            with patch("boyo.settings_io.os.fsync", side_effect=OSError("disk unavailable")):
                with self.assertRaises(OSError):
                    atomic_json(path, {"new": True})
            self.assertEqual(path.read_bytes(), b'{"old":true}')
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_persistent_sharing_violation_keeps_original(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "binding.json"
            original = b'{"old":true}'
            path.write_bytes(original)
            with patch("boyo.settings_io.os.replace", side_effect=sharing_conflict()), patch("boyo.settings_io.time.sleep"):
                with self.assertRaises(PermissionError):
                    atomic_json(path, {"new": True})
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_foreign_lock_requires_explicit_recovery_consent(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Runtime(Path(folder))
            runtime.prepare()
            lock = runtime.home / "tmp/gui.lock"
            raw = b"999999999\nBoyo\nBoyo-foreign-machine\nforeign-machine-id\n"
            lock.write_bytes(raw)
            owner_seen = []
            instance = SingleInstance(runtime)
            try:
                self.assertFalse(instance.claim(lambda *owner: owner_seen.append(owner) or False))
                self.assertEqual(len(owner_seen), 1)
                self.assertEqual(owner_seen[0][1], "Boyo-foreign-machine")
                self.assertEqual(lock.read_bytes(), raw)
            finally:
                instance.close()
            instance = SingleInstance(runtime)
            try:
                self.assertTrue(instance.claim(lambda *owner: True))
                self.assertTrue(instance.acquired)
            finally:
                instance.close()
            self.assertFalse(lock.exists())

    def test_cli_scan_requires_explicit_or_remembered_gallery(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "tool/local"
            album = root / "gallery/album"
            album.mkdir(parents=True)
            launcher = Path(__file__).resolve().parents[1] / "launcher.py"
            env = {**os.environ, "BOYO_LOCAL": str(runtime), "QT_QPA_PLATFORM": "offscreen"}
            proc = subprocess.run([sys.executable, str(launcher), "--scan", str(album)],
                                  env=env, capture_output=True, timeout=25)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(list((runtime / "data").iterdir()), [])
            self.assertFalse((runtime / "settings/settings.json").exists())

    def test_duplicate_gui_does_not_read_or_repair_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = Runtime(Path(folder))
            runtime.prepare()
            settings = runtime.home / "settings/settings.json"
            raw = b"not valid JSON"
            settings.write_bytes(raw)
            instance = SingleInstance(runtime)
            try:
                self.assertTrue(instance.claim())
                launcher = Path(__file__).resolve().parents[1] / "launcher.py"
                env = {**os.environ, "BOYO_LOCAL": str(runtime.home), "QT_QPA_PLATFORM": "offscreen"}
                proc = subprocess.run([sys.executable, str(launcher)], env=env, capture_output=True, timeout=25)
                self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
                self.assertEqual(settings.read_bytes(), raw)
                self.assertFalse((runtime.home / "logs/startup-error.log").exists())
            finally:
                instance.close()


    def test_cli_scan_refuses_active_gui_lock_before_any_database_write(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);runtime=Runtime(root/'tools/local');runtime.prepare()
            library=root/'photos';(library/'album/jpg').mkdir(parents=True)
            instance=SingleInstance(runtime)
            try:
                self.assertTrue(instance.claim())
                launcher=Path(__file__).resolve().parents[1]/'launcher.py'
                env={**os.environ,'BOYO_LOCAL':str(runtime.home),'QT_QPA_PLATFORM':'offscreen'}
                proc=subprocess.run([sys.executable,str(launcher),'--workspace',str(library),'--scan',str(library/'album')],env=env,capture_output=True,timeout=25)
                self.assertNotEqual(proc.returncode,0)
                self.assertEqual(list((runtime.home/'data').iterdir()),[])
                self.assertFalse((runtime.home/'settings/workspace-binding.json').exists())
            finally:instance.close()

class FirstRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.runtime = Runtime(self.base / 'tool/local')
        self.runtime.prepare()
        self.gallery = self.base / 'photos'
        (self.gallery / 'trip/jpg').mkdir(parents=True)
        self.photo = self.gallery / 'trip/jpg/photo.jpg'
        self.photo.write_bytes(b'original photograph')

    def interact(self, decisions):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QFileDialog, QDialog, QLabel, QPushButton
        from boyo.workspace_choice import startup_workspace
        events = []
        remaining = list(decisions)
        timer = QTimer()
        timer.setInterval(20)
        checks = 0

        def answer():
            nonlocal checks
            dialog = QApplication.activeModalWidget()
            checks += 1
            if checks > 100:
                events.append('timeout')
                if dialog:
                    dialog.reject()
                return
            if not remaining or dialog is None:
                return
            expected, action = remaining[0]
            if expected == 'intro' and isinstance(dialog, QDialog) and dialog.windowTitle() == '选择摄影图库':
                remaining.pop(0)
                events.append(expected)
                actual_labels = [label.text() for label in dialog.findChildren(QLabel)]
                expected_labels = [
                    '请选择包含各次拍摄文件夹的总目录。例如：',
                    '摄影\n　├ 2026-01 上海\n　├ 2026-02 杭州\n　└ 2026-03 北京',
                    'Boyo 会记住这个位置，筛选记录存在软件自己的目录中。选择图库不会移动或删除照片。',
                ]
                if actual_labels != expected_labels:
                    events.append(('wrong intro labels', actual_labels))
                if sorted(button.text() for button in dialog.findChildren(QPushButton)) != ['取消', '选择图库']:
                    events.append('wrong intro buttons')
                if action == 'cancel':
                    next(b for b in dialog.findChildren(QPushButton) if b.text() == '取消').click()
                elif action == 'close':
                    dialog.close()
                else:
                    next(b for b in dialog.findChildren(QPushButton) if b.text() == '选择图库').click()
            elif expected == 'picker' and isinstance(dialog, QFileDialog):
                remaining.pop(0)
                events.append(expected)
                if action == 'cancel':
                    dialog.reject()
                else:
                    dialog.setDirectory(str(self.gallery))
                    dialog.accept()

        timer.timeout.connect(answer)
        timer.start()
        try:
            selected = startup_workspace(self.runtime, self.runtime.settings())
        finally:
            timer.stop()
        self.assertFalse(remaining, events)
        self.assertNotIn('timeout', events)
        return selected, events

    def no_database(self):
        self.assertEqual(list((self.runtime.home / 'data').iterdir()), [])
        self.assertFalse((self.runtime.home / 'settings/settings.json').exists())
        self.assertFalse((self.runtime.home / 'settings/workspace-binding.json').exists())

    def test_close_intro_does_not_open_picker_or_create_database(self):
        selected, events = self.interact([('intro', 'close')])
        self.assertIsNone(selected)
        self.assertEqual(events, ['intro'])
        self.no_database()

    def test_cancel_intro_button_does_not_open_picker_or_create_database(self):
        selected, events = self.interact([('intro', 'cancel')])
        self.assertIsNone(selected)
        self.assertEqual(events, ['intro'])
        self.no_database()

    def test_cancel_picker_does_not_create_database(self):
        selected, events = self.interact([('intro', 'choose'), ('picker', 'cancel')])
        self.assertIsNone(selected)
        self.assertEqual(events, ['intro', 'picker'])
        self.no_database()

    def test_explicit_choice_creates_tool_local_db_and_next_start_skips_dialog(self):
        from boyo.portability import open_workspace
        from boyo.workspace_choice import startup_workspace
        selected, events = self.interact([('intro', 'choose'), ('picker', 'select')])
        self.assertEqual(selected, self.gallery)
        self.assertEqual(events, ['intro', 'picker'])
        self.no_database()
        store = open_workspace(self.runtime, selected)
        self.runtime.save_settings({**self.runtime.settings(), 'workspace': str(selected)})
        self.assertEqual(store.path.parent, self.runtime.home / 'data')
        with patch('boyo.workspace_choice.choose_initial_workspace') as intro, \
                patch('boyo.workspace_choice.recover_missing') as recover:
            self.assertEqual(startup_workspace(self.runtime, self.runtime.settings()), selected)
            intro.assert_not_called()
            recover.assert_not_called()
        self.assertEqual(list(self.gallery.rglob('*.sqlite3')), [])
        self.assertEqual(self.photo.read_bytes(), b'original photograph')

    def test_missing_remembered_path_uses_existing_relocation_flow(self):
        from boyo.portability import open_workspace, repair_workspace
        from boyo.workspace_choice import startup_workspace
        root = self.gallery
        original = open_workspace(self.runtime, root).path
        self.runtime.save_settings({**self.runtime.settings(), 'workspace': str(root)})
        moved = self.base / 'moved'
        root.rename(moved)
        before = original.read_bytes()
        def recover(parent, runtime, old):
            self.assertEqual(old, root)
            repair_workspace(runtime, moved, previous=old, confirmed=True)
            return moved
        with patch('boyo.workspace_choice.choose_initial_workspace') as intro, \
                patch('boyo.workspace_choice.recover_missing', side_effect=recover) as relocate:
            selected = startup_workspace(self.runtime, self.runtime.settings())
            intro.assert_not_called()
            relocate.assert_called_once()
        self.assertEqual(selected, moved)
        self.assertEqual(self.runtime.database(moved), original)
        self.assertEqual(original.read_bytes(), before)
        self.assertFalse(list(moved.rglob('*.sqlite3')))

if __name__ == "__main__":
    unittest.main()
