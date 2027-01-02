import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from boyo.config import Runtime


class StartupTests(unittest.TestCase):
    def test_frozen_runtime_ignores_external_runtime_variables_and_tracks_executable(self):
        for part in ("portable", "移动后的 工具"):
            with patch.dict(os.environ, {"BOYO_LOCAL": "wrong-new", "LIUJI_LOCAL": "wrong-old"}, clear=True), \
                    patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(Path(part, "Boyo.exe").resolve())):
                self.assertEqual(Runtime.default().home, Path(part, "local").resolve())

    def test_source_uses_sibling_local_with_explicit_test_override_only(self):
        source = Path(__file__).resolve().parents[1]
        with patch.dict(os.environ, {"LIUJI_LOCAL": "unrelated-old-env"}, clear=True):
            self.assertEqual(Runtime.default().home, source.parent / "local")
            os.environ["BOYO_LOCAL"] = str(Path("temporary-runtime").resolve())
            self.assertEqual(Runtime.default().home, Path("temporary-runtime").resolve())

    def test_windows_entry_points_are_ascii_crlf(self):
        repo = Path(__file__).resolve().parents[1]
        data = (repo / "启动Boyo.cmd").read_bytes()
        data.decode("ascii")
        self.assertIn(b"\r\n", data)
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.assertNotIn(b"\r", data.replace(b"\r\n", b""))

    def test_development_launcher_only_starts_existing_environment(self):
        repo = Path(__file__).resolve().parents[1]
        data = (repo / "启动Boyo.cmd").read_text(encoding="ascii")
        self.assertIn('set "BOYO_LOCAL=%~dp0..\\local"', data)
        self.assertIn('"%~dp0launcher.py"', data)
        self.assertIn('environment\\Scripts\\pythonw.exe', data)
        self.assertNotIn("portable_env", data)
        self.assertNotIn("venv", data)
        self.assertFalse((repo / "portable_env.py").exists())

    def test_installation_uses_standard_venv_without_copying_python(self):
        repo = Path(__file__).resolve().parents[1]
        setup = (repo / "安装环境.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("-m venv $environment", setup)
        self.assertNotIn("robocopy", setup.lower())
        self.assertNotIn("Copy-Item", setup)
        self.assertNotIn("portable_env", setup)
        self.assertNotIn("local\\python", setup)

    def test_build_only_produces_staged_bundle_not_a_second_installation(self):
        repo = Path(__file__).resolve().parents[1]
        script = (repo / "build.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("tmp\\package-output", script)
        self.assertIn("--distpath $output", script)
        for old in ("$Deploy", "$Recover", "Copy-Item", "deploy_portable"):
            self.assertNotIn(old, script)
        self.assertFalse((repo / "tools/deploy_portable.py").exists())

    def test_shared_runtime_preparation_overwrites_stale_cache_configuration(self):
        from boyo.runtime_paths import prepare_runtime
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve() / "local"
            with patch.dict(os.environ, {"HF_HOME": "stale", "BOYO_LOCAL": "stale"}, clear=False), \
                    patch.object(sys, "pycache_prefix", None):
                prepare_runtime(home)
                self.assertEqual(os.environ["BOYO_LOCAL"], str(home))
                self.assertEqual(os.environ["HF_HOME"], str(home/"cache/huggingface"))
                self.assertEqual(os.environ["TORCH_HOME"], str(home/"cache/torch"))
                self.assertEqual(os.environ["PYTHONPYCACHEPREFIX"], str(home/"cache/pycache"))
                self.assertEqual(sys.pycache_prefix, str(home/"cache/pycache"))
                self.assertEqual(os.environ["HF_HUB_OFFLINE"], "1")
                self.assertEqual(os.environ["OMP_NUM_THREADS"], "1")

    def test_frozen_learning_worker_rejects_another_runtime(self):
        from boyo.learning_worker import main
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            portable = folder / "portable"
            other = folder / "other"
            args = ["Boyo.exe", "--home", str(other), "--database", str(other/"data/library.sqlite3"),
                    "--root", str(folder), "--result", str(other/"tmp/result.json")]
            with patch.object(sys, "argv", args), patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(portable/"Boyo.exe")):
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 2)
            self.assertFalse(other.exists())


if __name__ == "__main__":
    unittest.main()
