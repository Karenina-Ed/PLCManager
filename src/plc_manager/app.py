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
            from .service import Service
            from .ui.backups import UploadDialog
            from .ui.batch_devices import BatchDeviceDialog
            from .ui.dialogs import DeviceDialog

            dialog = BatchDeviceDialog(Service(store), window)
            dialog.start_ip.setText("192.0.2.201")
            dialog.end_ip.setText("192.0.2.202")
            dialog.project.setEditText("安装包验收")
            dialog.workshop.setEditText("本地模拟")
            dialog.prefix.setText("验收-")
            dialog.preview()
            dialog.show()
            app.processEvents()
            dialog.grab().save(str(root / "smoke-ip-batch.png"))
            report["ip_batch_preview_rows"] = dialog.table.rowCount()
            report["ip_batch_can_save"] = dialog.save_button.isEnabled()
            dialog.reject()
            device_dialog = DeviceDialog(parent=window, on_save=Service(store).save_device)
            for key, value in {"code": "表单验收", "ip": "192.0.2.203", "project": "安装包验收"}.items():
                device_dialog.fields[key].setText(value)
            device_dialog.show()
            app.processEvents()
            snapshot = device_dialog.values()

            def dismiss_warning():
                message = app.activeModalWidget()
                if isinstance(message, QMessageBox):
                    message.accept()

            QTimer.singleShot(50, dismiss_warning)
            device_dialog.accept()
            report["device_error_keeps_form"] = (
                device_dialog.isVisible() and device_dialog.values() == snapshot
            )
            device_dialog.grab().save(str(root / "smoke-device-form-preserved.png"))
            device_dialog.fields["workshop"].setText("本地模拟")
            device_dialog.accept()
            report["device_retry_saved"] = not device_dialog.isVisible() and bool(
                store.rows("SELECT id FROM devices WHERE code='表单验收'")
            )
            upload_dialog = UploadDialog(store, store.one("SELECT * FROM devices LIMIT 1"), lambda *args: None, window)
            upload_dialog.show()
            app.processEvents()
            report["upload_defaults_mock"] = upload_dialog.environment.currentData() == "mock"
            report["supported_models"] = [device_dialog.model.itemText(i) for i in range(device_dialog.model.count())]
            upload_dialog.grab().save(str(root / "smoke-upload-dialog.png"))
            upload_dialog.reject()
            (root / "smoke-report.json").write_text(json.dumps(report), "utf-8")
            app.quit()

        QTimer.singleShot(500, smoke)
    result = app.exec()
    lock.unlock()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
