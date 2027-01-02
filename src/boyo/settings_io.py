import json
import os
import tempfile
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Lock
from PySide6.QtCore import QObject, Signal

_replace_lock = Lock()


class SettingsWriter(QObject):
    finished = Signal(str)

    def __init__(self, runtime, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='boyo-settings')
        self.lock = Lock()
        self.pending = None
        self.unsaved = None
        self.running = False

    def save(self, settings):
        snapshot = deepcopy(settings)
        with self.lock:
            self.pending = snapshot
            self.unsaved = snapshot
            if not self.running:
                self.running = True
                self.pool.submit(self.write)

    def retry(self):
        with self.lock:
            snapshot = self.unsaved
        if snapshot is not None:
            self.save(snapshot)

    def write(self):
        while True:
            with self.lock:
                snapshot, self.pending = self.pending, None
                if snapshot is None:
                    self.running = False
                    return
            try:
                self.runtime.save_settings(snapshot)
            except (OSError, TypeError, ValueError) as exc:
                logging.exception('设置保存失败')
                self.finished.emit(str(exc))
            else:
                with self.lock:
                    if self.unsaved is snapshot: self.unsaved = None
                self.finished.emit('')


def atomic_json(path, value):
    """Atomically replace the file; briefly retry Windows sharing conflicts."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix=path.stem+"-", suffix=".tmp", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        with _replace_lock:
            # Another process or antivirus can briefly hold a file open on
            # Windows. Retry only that class of error; permanent failures
            # still propagate and the original file remains untouched.
            for delay in (0.05, 0.1, 0.2, 0.4, None):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError as error:
                    if delay is None or getattr(error, 'winerror', None) not in (5, 32, 33):
                        raise
                    time.sleep(delay)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
