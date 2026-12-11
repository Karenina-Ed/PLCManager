"""Windows 桌面入口与 PyInstaller 工作进程入口。"""

import argparse
import os
import sys
from pathlib import Path


def main():
    if "--worker" in sys.argv:
        from .worker import main as worker_main

        worker_main(sys.argv[sys.argv.index("--worker") + 1 :])
        return 0
    parser = argparse.ArgumentParser(description="PLC Manager · 模拟环境")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--demo", action="store_true", help="只在空数据库装载模拟示例")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .storage import Store
    from .ui.window import MainWindow
    from .worker import recover

    app = QApplication(sys.argv)
    app.setApplicationName("PLC Manager")
    root = args.data_dir or Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PLCManager" / "mock"
    root.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(root / "application.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.warning(None, "PLC Manager", "该数据目录已由另一个 PLC Manager 窗口打开。")
        return 1
    store = Store(root)
    recover(store)
    if args.demo and not store.rows("SELECT id FROM devices LIMIT 1"):
        from .demo import seed

        seed(store)
    window = MainWindow(store)
    window.show()

    def exception_hook(kind, value, traceback):
        import traceback as trace

        with (root / "application-error.log").open("a", encoding="utf-8") as stream:
            trace.print_exception(kind, value, traceback, file=stream)
        QMessageBox.warning(window, "程序异常", f"{value}\n详情已记录到 application-error.log")

    sys.excepthook = exception_hook
    if args.smoke_test:
        from PySide6.QtCore import QTimer

        def smoke():
            import json

            report = {
                "environment": "mock",
                "pages": window.stack.count(),
                "frozen": bool(getattr(sys, "frozen", False)),
            }
            for index in range(window.stack.count()):
                window.nav.setCurrentRow(index)
                app.processEvents()
                window.grab().save(str(root / f"smoke-page-{index}.png"))
            (root / "smoke-report.json").write_text(json.dumps(report), "utf-8")
            app.quit()

        QTimer.singleShot(500, smoke)
    result = app.exec()
    lock.unlock()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
