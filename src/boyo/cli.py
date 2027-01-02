from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

from .config import Runtime
from .portability import open_workspace
from .branding import APP_NAME,app_icon


def main():
    started = time.perf_counter()
    if sys.platform=='win32':
        import ctypes
        kernel=ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype=ctypes.c_void_p
        stamp=ctypes.c_uint64();end=ctypes.c_uint64();system=ctypes.c_uint64();user=ctypes.c_uint64()
        kernel.GetProcessTimes.argtypes=[ctypes.c_void_p,*[ctypes.POINTER(ctypes.c_uint64)]*4]
        if kernel.GetProcessTimes(kernel.GetCurrentProcess(),ctypes.byref(stamp),ctypes.byref(end),ctypes.byref(system),ctypes.byref(user)):
            started-=time.time()-(stamp.value/10000000-11644473600)
    parser = argparse.ArgumentParser(description=f"{APP_NAME}：本地照片整理。CLI 仅提供只读扫描/分析，不提供文件移动命令。")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--scan", type=Path, help="只读扫描拍摄组")
    parser.add_argument("--analyze", action="store_true", help="扫描后分析并缓存，不移动照片")
    parser.add_argument("--screenshot", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--album", help="启动时选择已登记的拍摄组（不自动分析）")
    parser.add_argument("--view", choices=["图库", "精简复核", "文件整理", "图集", "学习与资源"], help=argparse.SUPPRESS)
    args = parser.parse_args()
    runtime = Runtime.default(); runtime.prepare()
    from logging.handlers import RotatingFileHandler
    logging.basicConfig(handlers=[RotatingFileHandler(runtime.home / "logs" / "app.log",
                        maxBytes=2*1024*1024, backupCount=3, encoding="utf-8")], level=logging.INFO)
    if args.scan:
        from PySide6.QtCore import QLockFile
        lock=QLockFile(str(runtime.home/"tmp/gui.lock"));lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            message="请先关闭正在使用同一图库的Boyo，再运行命令行扫描。"
            logging.error(message)
            if sys.stderr is not None:print(message,file=sys.stderr)
            return 2
        try:
            settings = runtime.settings()
            logging.info('启动阶段：设置读取完成 %.3f 秒',time.perf_counter()-started)
            from .scanner import Scanner
            selected = args.workspace or settings.get("workspace")
            if not selected:
                raise ValueError("尚未选择图库，请使用 --workspace 指定图库总目录。")
            root = Path(selected).resolve(strict=True)
            store = open_workspace(runtime, root)
            result = Scanner(store, root).scan(args.scan)
            if args.analyze and result["complete"]:
                from .analysis import Control, analyze
                result["analysis"] = analyze(store, runtime, root, result["album"], settings,
                                            lambda n, total, label: None, Control())
            if result["complete"]:
                settings["workspace"] = str(root); settings["last_album"] = result["album"]
                runtime.save_settings(settings)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        finally:lock.unlock()
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont, QFontDatabase
    app = QApplication(sys.argv)
    logging.info('启动阶段：Qt初始化完成 %.3f 秒',time.perf_counter()-started)
    from .instance import SingleInstance
    instance = SingleInstance(runtime) if not args.screenshot else None
    def confirm_recovery(pid, host, app_name):
        choice = QMessageBox.question(None, "恢复迁移后的启动",
            f"检测到另一台电脑 {host}（进程 {pid}）的启动锁。\n\n"
            "只有确认旧电脑的Boyo已退出，并且没有其他电脑使用这个图库时，才能恢复启动。"
            "是否移除旧启动锁并继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return choice == QMessageBox.StandardButton.Yes
    if instance and not instance.claim(confirm_recovery):
        logging.info("重复启动或已取消恢复启动锁")
        return
    # Acquire the GUI lock before opening or updating local state.
    try:
        settings = runtime.settings()
    except Exception:
        if instance: instance.close()
        raise
    logging.info('启动阶段：设置读取完成 %.3f 秒',time.perf_counter()-started)
    # Windows already registers these fonts; manually loading full TTC files is
    # only needed by the offscreen verification platform.
    if app.platformName() == "offscreen":
        for font_name in ("msyh.ttc", "msyhbd.ttc"):
            font_path = Path("C:/Windows/Fonts") / font_name
            if font_path.exists(): QFontDatabase.addApplicationFont(str(font_path))
    app.setFont(QFont("Microsoft YaHei", 10))
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setWindowIcon(app_icon())
    from .workspace_choice import startup_workspace
    root = startup_workspace(runtime, settings, args.workspace, bool(args.screenshot))
    if root is None:
        if instance: instance.close()
        return
    store = open_workspace(runtime, root)
    from .gui import MainWindow
    logging.info('启动阶段：工作区与界面模块就绪 %.3f 秒',time.perf_counter()-started)
    if args.album: settings["last_album"] = args.album
    if settings.get("workspace") != str(root) or not (runtime.home / "settings" / "settings.json").exists():
        settings["workspace"] = str(root); runtime.save_settings(settings)
    window = MainWindow(store, runtime, root, settings, defer_loading=True, initial_view=args.view)
    logging.info('启动阶段：界面构建完成 %.3f 秒',time.perf_counter()-started)
    window.ready.connect(lambda:logging.info('当前页面可操作：%.3f 秒',time.perf_counter()-started))
    if instance:
        def activate():
            window.showNormal(); window.raise_(); window.activateWindow()
        instance.activationRequested.connect(activate)
    window.show()
    logging.info("主窗口已显示：%.3f 秒；分析库未预加载", time.perf_counter()-started)
    if not args.screenshot:
        window.raise_(); window.activateWindow()
    if args.screenshot:
        def capture():
            window.grab().save(str(args.screenshot))
            app.quit()
        QTimer.singleShot(1500, capture)
    code = app.exec()
    window.settings_writer.pool.shutdown(wait=True)
    window.decision_pool.shutdown(wait=True)
    if instance: instance.close()
    return code
