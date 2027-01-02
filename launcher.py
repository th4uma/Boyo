"""Entry point shared by the portable executable and the source checkout."""
import errno
import os
import sys
import traceback
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))


def report_failure(local, error, interactive):
    details = traceback.format_exc()
    if isinstance(error, PermissionError) or getattr(error, "errno", None) == errno.EROFS:
        message = "无法写入文件。请检查目录权限；便携版应完整解压到当前用户可写的文件夹。"
    elif getattr(error, "errno", None) == errno.ENOSPC or getattr(error, "winerror", None) in (39, 112):
        message = "磁盘空间不足。请腾出空间，再启动 Boyo。"
    else:
        message = str(error) or type(error).__name__
    error_log = None
    if local is not None:
        try:
            target = local / "logs" / "startup-error.log"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(details, encoding="utf-8")
            error_log = target
        except OSError:
            pass  # A full or read-only disk can prevent the log itself from being saved.
    if error_log is not None:
        message += f"\n\n错误记录：{error_log}"
    elif local is not None:
        message += f"\n\n数据目录：{local}\n无法保存错误记录。"
    if sys.stderr is not None:
        sys.stderr.write(details)
    if interactive and os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Boyo 启动失败", 0x10)


def run():
    if getattr(sys, "frozen", False):
        import multiprocessing
        multiprocessing.freeze_support()
    local = None
    worker = "--learning-worker" in sys.argv
    try:
        from boyo.runtime_paths import prepare_runtime, runtime_home
        local = runtime_home()
        if worker:
            sys.argv.remove("--learning-worker")
            from boyo.learning_worker import main
        else:
            prepare_runtime(local)
            from boyo.cli import main
        return main() or 0
    except Exception as error:
        report_failure(local, error, not worker and len(sys.argv) == 1)
        return 1


if __name__ == "__main__":
    sys.exit(run())
