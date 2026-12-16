"""独立 PLC 工作进程：串行发布，不提供强制中断下载入口。"""

import argparse
import hashlib
import json
import os
import time
from contextlib import contextmanager

from .adapters import make_adapter
from .gateway import VersionHost, query_plc_version
from .service import ACTIVE, Service, payload_sha
from .storage import Store, canonical, event, now

LABELS = {
    "preflight": "预检查",
    "backing_up": "备份独立参数",
    "downloading": "下载模拟程序",
    "verifying": "回读版本与参数",
    "succeeded": "成功",
    "failed": "失败，保持维护隔离",
}


@contextmanager
def worker_lock(root):
    path = root / "worker.lock"
    with path.open("a+b") as stream:
        stream.seek(0)
        if not stream.read(1):
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def recover(store):
    """仅在工作进程锁可获取时恢复；失联下载结果一律视为未知。"""
    try:
        with worker_lock(store.root):
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "UPDATE program_backups SET status='interrupted',error=?,updated_at=? "
                    "WHERE status IN ('queued','running')",
                    ("上载工作进程已退出，备份未完成；请重新发起上载", now()),
                )
                tasks = db.execute(
                    "SELECT * FROM tasks WHERE status IN ('preflight','backing_up','downloading','verifying')"
                ).fetchall()
                for task in tasks:
                    db.execute(
                        "UPDATE tasks SET failure_stage=status,status='unknown',error=?,finished_at=?,updated_at=? WHERE id=?",
                        ("工作进程异常退出，实际结果未知；禁止自动重试", now(), now(), task["id"]),
                    )
                    db.execute("UPDATE devices SET maintenance=1 WHERE id=?", (task["device_id"],))
                    event(db, task["batch_id"], task["id"], "异常恢复：结果未知，保留隔离", "ERROR")
                db.execute(
                    "UPDATE batches SET status='paused',pause_requested=1 "
                    "WHERE status IN ('queued','running','pausing')"
                )
            return True
    except OSError:
        return False


def transition(store, task, state, error=""):
    with store.connect() as db:
        old = db.execute("SELECT status FROM tasks WHERE id=?", (task["id"],)).fetchone()[0]
        allowed = {
            "preflight": {"waiting"},
            "backing_up": {"preflight"},
            "downloading": {"backing_up"},
            "verifying": {"downloading"},
            "succeeded": {"verifying"},
            "failed": set(ACTIVE),
        }
        if old not in allowed[state]:
            raise ValueError(f"非法任务状态转换：{old} → {state}")
        db.execute(
            "UPDATE tasks SET status=?,error=?,updated_at=? WHERE id=?", (state, error, now(), task["id"])
        )
        if state == "failed":
            db.execute("UPDATE tasks SET failure_stage=?,finished_at=? WHERE id=?", (old, now(), task["id"]))
        event(
            db,
            task["batch_id"],
            task["id"],
            task["device_code"] + " · " + LABELS[state] + ("：" + error if error else ""),
            "ERROR" if state == "failed" else "INFO",
        )


def execute_task(store, task, batch, delay):
    service = Service(store)
    device = None
    try:
        device = store.one("SELECT * FROM devices WHERE id=?", (task["device_id"],))
        if device["current_source"] == "plc":
            raise ValueError("禁止模拟发布覆盖现场记录")
        if device["model"] != "AM521":
            raise ValueError("仅支持 AM521，旧型号任务禁止继续执行")
        if device["code"] != task["device_code"] or any(device[key] != task[key] for key in ("ip", "model")):
            raise ValueError("设备身份发生变化，拒绝执行")
        if device["parameters"] != task["expected_parameters"]:
            raise ValueError("独立参数基线发生变化，拒绝执行")
        artifact = service.verified_artifact(batch["version_id"], task["model"])
        if artifact["sha256"] != task["artifact_sha"]:
            raise ValueError("产物与已确认计划不一致")
        adapter = make_adapter(batch["environment"], store, device, delay)
        before = adapter.query()
        if canonical(json.loads(before["parameters"])) != task["expected_parameters"]:
            raise ValueError("设备参数与受保护基线不一致，禁止下载")
        with store.connect() as db:
            db.execute(
                "UPDATE devices SET online=1,current_version=?,last_query_at=?,query_error='',updated_at=? WHERE id=?",
                (before["version"], now(), now(), device["id"]),
            )
            db.execute("UPDATE tasks SET previous_version=? WHERE id=?", (before["version"], task["id"]))
        transition(store, task, "backing_up")
        backup = adapter.backup_parameters()
        with store.connect() as db:
            db.execute(
                "INSERT INTO parameter_backups VALUES (?,?,?,?)",
                (task["id"], canonical(backup), payload_sha(backup), now()),
            )
        transition(store, task, "downloading")
        # 下载前再次验证，避免预检查后产物被改变。
        service.verified_artifact(batch["version_id"], task["model"])
        if adapter.download(batch["version_name"], store.root / artifact["path"]) is not True:
            raise ConnectionError("下载结果未知，必须重新连接核实")
        transition(store, task, "verifying")
        try:
            result = adapter.verify()
        except Exception as exc:
            raise ConnectionError("下载后无法核实状态：" + str(exc)) from exc
        with store.connect() as db:
            db.execute(
                "UPDATE tasks SET actual_version=?,run_state=? WHERE id=?",
                (result["version"], result["run_state"], task["id"]),
            )
        if result["run_state"] != "RUN":
            raise ValueError("运行状态异常")
        if result["version"] != batch["version_name"]:
            raise ValueError("版本回读与目标不一致")
        if payload_sha(json.loads(result["parameters"])) != payload_sha(backup):
            raise ValueError("独立参数校验失败，保留备份和维护隔离")
        # 成功状态、台账版本和解除隔离必须原子提交。
        with store.connect() as db:
            db.execute(
                "UPDATE devices SET current_version=?,maintenance=0,online=1,query_error='',last_query_at=?,updated_at=? WHERE id=?",
                (result["version"], now(), now(), device["id"]),
            )
            db.execute(
                "UPDATE tasks SET status='succeeded',finished_at=?,updated_at=? WHERE id=? AND status='verifying'",
                (now(), now(), task["id"]),
            )
            event(db, task["batch_id"], task["id"], task["device_code"] + " · 成功，版本和参数回读一致")
        return True
    except Exception as exc:
        stage = store.one("SELECT status FROM tasks WHERE id=?", (task["id"],))["status"]
        if stage in ("downloading", "verifying") and isinstance(exc, (ConnectionError, TimeoutError)):
            with store.connect() as db:
                db.execute(
                    "UPDATE tasks SET failure_stage=status,status='unknown',error=?,finished_at=?,updated_at=? WHERE id=?",
                    (str(exc), now(), now(), task["id"]),
                )
                event(db, task["batch_id"], task["id"], "下载结果未知，禁止直接重试：" + str(exc), "ERROR")
        else:
            transition(store, task, "failed", str(exc))
        with store.connect() as db:
            db.execute(
                "UPDATE devices SET maintenance=1,online=?,query_error=?,updated_at=? WHERE id=?",
                (
                    0 if stage == "preflight" and device and not device["mock_online"] else None,
                    str(exc),
                    now(),
                    task["device_id"],
                ),
            )
        return False


def run_batch(store, batch_id, delay=0.12):
    with worker_lock(store.root):
        batch = store.one(
            "SELECT b.*,v.name AS version_name FROM batches b JOIN versions v ON v.id=b.version_id "
            "WHERE b.id=?",
            (batch_id,),
        )
        if batch["environment"] != "mock":
            raise RuntimeError("生产发布未开放")
        with store.connect() as db:
            if (
                db.execute(
                    "UPDATE batches SET status='running' WHERE id=? AND status IN ('queued','pausing')",
                    (batch_id,),
                ).rowcount
                != 1
            ):
                raise ValueError("批次状态不允许启动")
            event(db, batch_id, None, f"模拟工作进程启动，PID={os.getpid()}")
        while True:
            # 暂停判断和领取任务由同一个事务串行化；暂停不撤销已领取的任务。
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
                task = db.execute(
                    "SELECT * FROM tasks WHERE batch_id=? AND status='waiting' ORDER BY id LIMIT 1",
                    (batch_id,),
                ).fetchone()
                if task is None:
                    errors = db.execute(
                        "SELECT 1 FROM tasks WHERE batch_id=? AND status!='succeeded'", (batch_id,)
                    ).fetchone()
                    db.execute(
                        "UPDATE batches SET status=? WHERE id=?",
                        ("completed_errors" if errors else "completed", batch_id),
                    )
                    event(db, batch_id, None, "模拟批次结束")
                    return
                if current["pause_requested"]:
                    db.execute("UPDATE batches SET status='paused' WHERE id=?", (batch_id,))
                    event(db, batch_id, None, "当前任务已安全结束，后续任务已暂停")
                    return
                task = dict(task)
                db.execute(
                    "UPDATE tasks SET status='preflight',started_at=?,updated_at=? WHERE id=?",
                    (now(), now(), task["id"]),
                )
                db.execute("UPDATE devices SET maintenance=1 WHERE id=?", (task["device_id"],))
                event(db, batch_id, task["id"], task["device_code"] + " · 预检查，已进入维护隔离")
            succeeded = execute_task(store, task, batch, delay)
            if not succeeded:
                with store.connect() as db:
                    db.execute("UPDATE batches SET pause_requested=1 WHERE id=?", (batch_id,))
                    event(db, batch_id, task["id"], "失败后自动暂停后续任务，等待人工处理", "WARN")


def query_devices(store, ids, delay=0.12, token=""):
    """仅用于离线演示和测试。桌面刷新和 --query 只走 refresh_versions。"""
    with worker_lock(store.root):
        timeout = float(store.setting("query_timeout", "5"))
        for device_id in dict.fromkeys(ids):
            if token and store.setting("cancel_query") == token:
                with store.connect() as db:
                    event(db, None, None, "已取消剩余模拟查询")
                break
            rows = store.rows("SELECT * FROM devices WHERE id=?", (device_id,))
            if not rows:
                continue
            device = rows[0]
            if device["current_source"] == "plc":
                with store.connect() as db:
                    event(
                        db, None, None, f"跳过现场设备 {device['code']}：模拟回读不能覆盖现场当前版本", "WARN"
                    )
                continue
            if device["model"] != "AM521":
                with store.connect() as db:
                    event(db, None, None, f"跳过旧型号记录 {device['code']}：仅支持 AM521", "WARN")
                continue
            try:
                started = time.monotonic()
                if delay > timeout:
                    raise TimeoutError("模拟查询超时")
                runtime = make_adapter("mock", store, device, delay).query()
                if time.monotonic() - started > timeout:
                    raise TimeoutError("模拟查询超时")
                with store.connect() as db:
                    db.execute(
                        "UPDATE devices SET current_version=?,online=1,query_error='',last_query_at=?,updated_at=? WHERE id=? AND ip=? AND code=? AND current_source='mock' ",
                        (runtime["version"], now(), now(), device_id, device["ip"], device["code"]),
                    )
                    event(db, None, None, f"模拟回读 {device['code']}：{runtime['version'] or '未安装'}")
            except Exception as exc:
                with store.connect() as db:
                    db.execute(
                        "UPDATE devices SET online=?,query_error=?,updated_at=? WHERE id=? AND ip=? AND code=? AND current_source='mock'",
                        (
                            0 if not device["mock_online"] else None,
                            str(exc),
                            now(),
                            device_id,
                            device["ip"],
                            device["code"],
                        ),
                    )
                    event(db, None, None, f"模拟回读 {device['code']} 失败：{exc}", "WARN")


def query_targets(store, ids):
    devices = {row["id"]: row for row in store.rows("SELECT id,code,ip,model FROM devices")}
    targets = [devices[i] for i in dict.fromkeys(ids) if i in devices]
    return targets, hashlib.sha256(canonical(targets).encode("utf-8")).hexdigest()


def refresh_versions(store, ids, token, credentials, *, reader=None):
    """按界面确认的台账快照串行读取。失败时不能沿用模拟数据。"""
    with worker_lock(store.root):
        targets, digest = query_targets(store, ids)
        if not token or not targets or credentials.get("targets") != digest:
            raise ValueError("设备列表已变化，请重新核对后刷新")
        timeout = int(store.setting("plc_query_timeout", "240"))
        for device in targets:
            if store.setting("cancel_query") == token:
                with store.connect() as db:
                    event(db, None, None, "已取消剩余实机版本查询")
                break
            identity = tuple(device[k] for k in ("id", "code", "ip", "model"))
            where = " WHERE id=? AND code=? AND ip=? AND model=?"
            if device["model"] != "AM521" or not store.rows("SELECT id FROM devices" + where, identity):
                continue
            with store.connect() as db:
                if db.execute(
                    "SELECT 1 FROM tasks WHERE device_id=? AND status IN ('waiting','preflight','backing_up','downloading','verifying')",
                    (device["id"],),
                ).fetchone():
                    event(db, None, None, device["code"] + " 有未完成发布任务，跳过查询", "WARN")
                    continue
            try:
                value = (reader or query_plc_version)(store, device, credentials, timeout)
            except Exception as exc:
                error = str(exc) or "读取运行工程编号失败"
                for key in ("username", "password"):
                    if credentials.get(key):
                        error = error.replace(credentials[key], "***")
                with store.connect() as db:
                    db.execute(
                        "UPDATE devices SET current_version=CASE WHEN current_source='plc' THEN current_version ELSE '' END,"
                        "last_query_at=CASE WHEN current_source='plc' THEN last_query_at ELSE '' END,"
                        "current_source='plc',online=?,query_error=?,updated_at=?" + where,
                        (0 if isinstance(exc, ConnectionError) else None, error, now(), *identity),
                    )
                    event(db, None, None, f"{device['code']} 在线版本查询失败：{error}", "WARN")
            else:
                with store.connect() as db:
                    changed = db.execute(
                        "UPDATE devices SET current_source='plc',current_version=?,runtime_project=?,online=1,query_error='',last_query_at=?,updated_at=?"
                        + where,
                        (value, value, now(), now(), *identity),
                    ).rowcount
                    if changed:
                        event(db, None, None, f"{device['code']} 在线版本：{value or '未知'}")
            store.set_setting("query_progress", token + "|" + device["code"])


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--batch")
    parser.add_argument("--query", nargs="*", type=int)
    parser.add_argument("--token", default="")
    parser.add_argument("--upload")
    args = parser.parse_args(argv)
    store = Store(args.data_dir)
    if args.upload or args.query:
        import sys

        from .backups import run_upload

        if sys.stdin is not None:
            raw = sys.stdin.buffer.readline(16384)
        elif os.name == "nt":
            # PyInstaller 的无控制台进程不创建 sys.stdin，但父进程传入的管道句柄仍然有效。
            import ctypes
            import msvcrt

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetStdHandle.argtypes = [ctypes.c_ulong]
            kernel.GetStdHandle.restype = ctypes.c_void_p
            handle = kernel.GetStdHandle(ctypes.c_ulong(-10).value)
            if not handle or handle == ctypes.c_void_p(-1).value:
                raise RuntimeError("只读工作进程缺少凭据输入管道")
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            with os.fdopen(descriptor, "rb") as stream:
                raw = stream.readline(16384)
        else:
            raise RuntimeError("只读工作进程缺少标准输入")
        credentials = json.loads(raw.decode("utf-8") or "{}")
        if args.query:
            host = VersionHost()
            try:
                refresh_versions(store, args.query, args.token, credentials, reader=host.read)
            finally:
                host.close()
        else:
            run_upload(store, args.upload, credentials)
    elif args.batch:
        run_batch(store, args.batch)


if __name__ == "__main__":
    main()
