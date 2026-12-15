import json
import os
import subprocess
import sys
import time

import pytest

from plc_manager.service import payload_sha
from plc_manager.worker import query_devices, recover, run_batch, transition, worker_lock


def test_success_and_parameter_backup(service, store, device, version):
    batch = service.create_batch([device], version, "测试工程师")
    run_batch(store, batch, delay=0)
    assert store.one("SELECT status FROM tasks")["status"] == "succeeded"
    assert store.one("SELECT status FROM batches")["status"] == "completed"
    row = store.one("SELECT * FROM devices")
    assert row["current_version"] == "1.0.0"
    assert row["maintenance"] == 0
    backup = store.one("SELECT * FROM parameter_backups")
    assert backup["sha256"] == payload_sha(json.loads(row["parameters"]))
    assert json.loads(backup["payload"]) == json.loads(row["parameters"])


@pytest.mark.parametrize("fault", ["preflight", "backing_up", "downloading", "verifying", "parameters"])
def test_failure_isolates_and_pauses_following(service, store, device, version, fault):
    row = store.one("SELECT * FROM devices")
    service.save_device({**row, "mock_fault": fault}, device)
    second = service.save_device({**row, "code": "OHT-002", "ip": "192.0.2.2"})
    batch = service.create_batch([device, second], version, "测试工程师")
    run_batch(store, batch, delay=0)
    assert [t["status"] for t in store.rows("SELECT status FROM tasks ORDER BY id")] == [
        ("unknown" if fault == "verifying" else "failed"),
        "waiting",
    ]
    assert store.one("SELECT maintenance FROM devices WHERE id=?", (device,))["maintenance"] == 1
    assert store.one("SELECT status FROM batches")["status"] == "paused"
    assert store.one("SELECT version FROM mock_runtime WHERE device_id=?", (second,))["version"] == ""


def test_pause_does_not_start_task_and_resume(service, store, device, version):
    batch = service.create_batch([device], version, "工程师")
    service.pause(batch)
    run_batch(store, batch, delay=0)
    assert store.one("SELECT status FROM tasks")["status"] == "waiting"
    service.resume(batch)
    run_batch(store, batch, delay=0)
    assert store.one("SELECT status FROM tasks")["status"] == "succeeded"


def test_retry_requires_confirmation_and_new_audit_record(service, store, device, version):
    row = store.one("SELECT * FROM devices")
    service.save_device({**row, "mock_fault": "downloading"}, device)
    batch = service.create_batch([device], version, "工程师")
    run_batch(store, batch, delay=0)
    task = store.one("SELECT * FROM tasks")
    with pytest.raises(ValueError):
        service.create_batch([device], version, "工程师", kind="retry")
    service.save_device({**row, "mock_fault": ""}, device)
    retry = service.create_batch(
        [device], version, "工程师", "已核实模拟下载故障", "retry", {device: task["id"]}
    )
    run_batch(store, retry, delay=0)
    assert store.one("SELECT status FROM tasks WHERE id=?", (task["id"],))["status"] == "failed"
    assert store.one("SELECT status FROM tasks WHERE retry_of=?", (task["id"],))["status"] == "succeeded"


def test_recovery_preserves_unknown_and_never_retries(service, store, device, version):
    batch = service.create_batch([device], version, "工程师")
    with store.connect() as db:
        db.execute("UPDATE tasks SET status='downloading'")
        db.execute("UPDATE batches SET status='running'")
    assert recover(store)
    assert store.one("SELECT status FROM tasks")["status"] == "unknown"
    assert store.one("SELECT maintenance FROM devices")["maintenance"] == 1
    service.cancel_waiting(batch)
    task = store.one("SELECT id FROM tasks")
    with pytest.raises(ValueError, match="未知"):
        service.create_batch([device], version, "工程师", "再次尝试", "retry", {device: task["id"]})
    assert len(store.rows("SELECT * FROM batches")) == 1


def test_active_worker_lock_prevents_recovery(store):
    with worker_lock(store.root):
        assert recover(store) is False


def test_process_execution_and_query(service, store, device, version):
    batch = service.create_batch([device], version, "进程测试")
    result = subprocess.run(
        [sys.executable, "-m", "plc_manager.worker", "--data-dir", str(store.root), "--batch", batch],
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    event = store.one("SELECT message FROM events WHERE message LIKE '%PID=%'")
    assert f"PID={os.getpid()}" not in event["message"]
    with store.connect() as db:
        db.execute("UPDATE devices SET current_version='错误台账版本'")
    query_devices(store, [device], delay=0)
    assert store.one("SELECT current_version FROM devices")["current_version"] == "1.0.0"


def test_tamper_after_plan_blocks_download(service, store, device, version):
    batch = service.create_batch([device], version, "工程师")
    path = store.root / store.one("SELECT path FROM artifacts WHERE model='AM521'")["path"]
    path.write_bytes(b"corrupted")
    run_batch(store, batch, delay=0)
    assert store.one("SELECT status FROM tasks")["status"] == "failed"
    assert store.one("SELECT version FROM mock_runtime")["version"] == ""


def test_illegal_state_transition(service, store, device, version):
    service.create_batch([device], version, "工程师")
    task = store.one("SELECT * FROM tasks")
    with pytest.raises(ValueError, match="非法"):
        transition(store, task, "verifying")


def test_rollback_requires_success_history(service, store, device, version, tmp_path):
    with pytest.raises(ValueError, match="成功发布记录"):
        service.preview([device], version, "rollback")
    batch = service.create_batch([device], version, "工程师")
    run_batch(store, batch, delay=0)
    new = service.archive_version(
        "2.0.0", "工程师", "新版本", tmp_path / "source.project", {"AM521": tmp_path / "AM521.userprg"}, True
    )
    next_batch = service.create_batch([device], new, "工程师")
    run_batch(store, next_batch, delay=0)
    with pytest.raises(ValueError, match="回滚"):
        service.preview([device], version)
    rollback = service.create_batch([device], version, "工程师", "模拟兼容性回退", "rollback")
    run_batch(store, rollback, delay=0)
    assert store.one("SELECT current_version FROM devices")["current_version"] == "1.0.0"


def test_parameter_mismatch_cannot_be_silently_released(service, store, device, version):
    row = store.one("SELECT * FROM devices")
    service.save_device({**row, "mock_fault": "parameters"}, device)
    batch = service.create_batch([device], version, "工程师")
    run_batch(store, batch, delay=0)
    service.save_device({**row, "mock_fault": ""}, device)
    with pytest.raises(ValueError, match="参数不一致"):
        service.reconcile(device, "工程师", "核实")
    service.restore_mock_parameters(device, "工程师", "恢复模拟基线")
    service.reconcile(device, "工程师", "已核实参数")
    assert store.one("SELECT maintenance FROM devices")["maintenance"] == 0


def test_pause_during_download_finishes_current_task(service, store, device, version):
    row = store.one("SELECT * FROM devices")
    second = service.save_device({**row, "code": "OHT-002", "ip": "192.0.2.2"})
    batch = service.create_batch([device, second], version, "暂停测试")
    process = subprocess.Popen(
        [sys.executable, "-m", "plc_manager.worker", "--data-dir", str(store.root), "--batch", batch],
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if store.one("SELECT status FROM tasks ORDER BY id LIMIT 1")["status"] == "downloading":
            service.pause(batch)
            break
        time.sleep(0.01)
    else:
        process.wait(timeout=30)
        pytest.fail("未观察到模拟下载阶段")
    assert process.wait(timeout=30) == 0
    assert [row["status"] for row in store.rows("SELECT status FROM tasks ORDER BY id")] == [
        "succeeded",
        "waiting",
    ]
    assert store.one("SELECT status FROM batches")["status"] == "paused"


def test_120_devices_complete_without_parameter_cross_contamination(service, store, version):
    ids = []
    for number in range(1, 121):
        ids.append(
            service.save_device(
                {
                    "code": f"OHT-{number:03}",
                    "ip": f"192.0.2.{number}",
                    "model": "AM521",
                    "project": "大批次",
                    "workshop": "一车间",
                    "parameters": {"车辆编号": number, "校准值": number * 0.01},
                }
            )
        )
    batch = service.create_batch(ids, version, "批量测试")
    run_batch(store, batch, delay=0)
    assert store.one("SELECT count(*) AS n FROM tasks WHERE status='succeeded'")["n"] == 120
    assert store.one("SELECT count(*) AS n FROM parameter_backups")["n"] == 120
    assert store.one("SELECT count(*) AS n FROM devices WHERE maintenance=1")["n"] == 0
    for row in store.rows(
        "SELECT d.id,d.parameters AS expected,r.parameters AS actual FROM devices d JOIN mock_runtime r ON r.device_id=d.id"
    ):
        assert json.loads(row["expected"]) == json.loads(row["actual"])
        assert json.loads(row["actual"])["车辆编号"] == row["id"]
