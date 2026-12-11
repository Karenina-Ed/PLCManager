from plc_manager.ui.dialogs import DeviceDialog, PlanDialog
from plc_manager.ui.window import MainWindow, selected_ids


def test_six_pages_search_and_selection(qtbot, store, service, device, version):
    window = MainWindow(store)
    qtbot.addWidget(window)
    window.show()
    assert window.stack.count() == 6
    for index in range(6):
        window.nav.setCurrentRow(index)
        assert window.stack.currentIndex() == index
    window.nav.setCurrentRow(1)
    assert window.devices.rowCount() == 1
    window.search.setText("不存在")
    assert window.devices.rowCount() == 0
    window.search.clear()
    window.devices.selectRow(0)
    assert selected_ids(window.devices) == [device]
    window.refresh_devices()
    assert selected_ids(window.devices) == [device]
    assert window.target.currentData() == version


def test_plan_requires_operator_and_confirmation(qtbot):
    from PySide6.QtWidgets import QDialogButtonBox

    dialog = PlanDialog([], "1.0.0", "", "rollback")
    qtbot.addWidget(dialog)
    box = dialog.findChild(QDialogButtonBox)
    ok = box.button(QDialogButtonBox.StandardButton.Ok)
    assert not ok.isEnabled()
    dialog.operator.setText("工程师")
    dialog.confirm.setChecked(True)
    assert not ok.isEnabled()
    dialog.reason.setText("已核实回滚原因")
    assert ok.isEnabled()


def test_device_dialog_roundtrip(qtbot):
    dialog = DeviceDialog()
    qtbot.addWidget(dialog)
    qtbot.keyClicks(dialog.fields["code"], "OHT-123")
    assert dialog.values()["code"] == "OHT-123"
    assert dialog.values()["mock_online"] is True


def test_ui_remains_responsive_during_process(qtbot, store, service, device, version):
    window = MainWindow(store)
    qtbot.addWidget(window)
    batch = service.create_batch([device], version, "界面测试")
    window.active_batch = batch
    window.start_worker(["--batch", batch])
    window.nav.setCurrentRow(1)
    window.search.setText("OHT")
    assert window.devices.rowCount() == 1
    qtbot.waitUntil(lambda: all(p.poll() is not None for p in window.processes), timeout=30000)
    window.tick()
    assert store.one("SELECT status FROM batches")["status"] == "completed"
    window.nav.setCurrentRow(3)
    assert window.progress.value() == 100


def test_resume_waits_for_previous_process_exit(qtbot, store, service, device, version, monkeypatch):
    window = MainWindow(store)
    qtbot.addWidget(window)
    batch = service.create_batch([device], version, "竞态测试")
    service.pause(batch)
    from plc_manager.worker import run_batch

    run_batch(store, batch, delay=0)
    window.active_batch = batch

    class ExitingProcess:
        def poll(self):
            return None

    window.processes.append(ExitingProcess())
    errors = []
    monkeypatch.setattr(window, "error", errors.append)
    window.resume()
    assert errors
    assert store.one("SELECT status FROM batches")["status"] == "paused"
    window.processes.clear()


def test_launch_failure_leaves_batch_resumable(qtbot, store, service, device, version, monkeypatch):
    import pytest

    window = MainWindow(store)
    qtbot.addWidget(window)
    batch = service.create_batch([device], version, "启动失败测试")

    def fail(*args, **kwargs):
        raise OSError("模拟进程启动失败")

    monkeypatch.setattr("plc_manager.ui.window.subprocess.Popen", fail)
    with pytest.raises(OSError):
        window.start_worker(["--batch", batch])
    assert store.one("SELECT status FROM batches")["status"] == "paused"
    assert store.one("SELECT status FROM tasks")["status"] == "waiting"
