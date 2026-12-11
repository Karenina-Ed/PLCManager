"""在隔离模拟数据库中渲染全部页面，便于可视化验收。"""

import argparse
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from plc_manager.backups import create_upload, run_upload
from plc_manager.demo import seed
from plc_manager.service import Service
from plc_manager.storage import Store
from plc_manager.ui.backups import BackupHistoryDialog, UploadDialog
from plc_manager.ui.batch_devices import BatchDeviceDialog
from plc_manager.ui.window import MainWindow
from plc_manager.worker import query_devices, run_batch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("docs/screenshots"))
    parser.add_argument("--data-dir", type=Path, default=Path("tmp/ui-preview"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    # Windows 的 offscreen 平台不自动枚举系统字体，显式加载本机字体用于截图。
    for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "segoeuib.ttf"):
        font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename
        if font.exists():
            QFontDatabase.addApplicationFont(str(font))
    store = Store(args.data_dir)
    if not store.rows("SELECT id FROM devices"):
        seed(store)
        query_devices(store, list(range(1, 121)), delay=0)
        service = Service(store)
        versions = store.rows("SELECT * FROM versions ORDER BY rowid")
        batch = service.create_batch(list(range(1, 121)), versions[0]["id"], "演示工程师")
        run_batch(store, batch, delay=0)
        # 演示包含离线失败、后续等待和隔离，保持真实的模拟结果。
    window = MainWindow(store)
    window.resize(1500, 940)
    window.show()
    for index, name in enumerate(("overview", "devices", "versions", "publish", "history", "settings")):
        window.nav.setCurrentRow(index)
        if index == 2 and window.versions.rowCount():
            window.versions.selectRow(0)
        app.processEvents()
        window.grab().save(str(args.output / (name + ".png")))
    window.timer.stop()
    dialog = BatchDeviceDialog(Service(store), window)
    dialog.start_ip.setText("192.168.1.101")
    dialog.end_ip.setText("192.168.1.220")
    dialog.start_number.setValue(121)
    dialog.preview()
    dialog.show()
    app.processEvents()
    dialog.grab().save(str(args.output / "batch-add-devices.png"))
    dialog.model.showPopup()
    app.processEvents()
    dialog.model.view().window().grab().save(str(args.output / "combo-popup.png"))
    dialog.model.grab().save(str(args.output / "combo-expanded.png"))
    dialog.model.hidePopup()
    dialog.model.setEnabled(False)
    app.processEvents()
    dialog.model.grab().save(str(args.output / "combo-disabled.png"))
    dialog.reject()
    upload = UploadDialog(store, store.one("SELECT * FROM devices WHERE id=1"), lambda *args: None, window)
    upload.operator.setText("测试工程师")
    upload.show()
    app.processEvents()
    upload.grab().save(str(args.output / "upload-dialog.png"))
    upload.reject()
    if not store.rows("SELECT id FROM program_backups"):
        identity = create_upload(store, 1, "mock", "download", "测试工程师")
        run_upload(store, identity)
    history = BackupHistoryDialog(store, window)
    history.show()
    app.processEvents()
    history.grab().save(str(args.output / "upload-history.png"))
    history.reject()
    print("六个页面截图已保存到：" + str(args.output))


if __name__ == "__main__":
    main()
