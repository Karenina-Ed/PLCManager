"""程序备份上载：独立只读桥接进程、完整性校验与本地归档。"""

import json
import os
import shutil
import subprocess
import threading
import uuid
import zipfile
import zlib
from pathlib import Path

from .current_program import validate_current_program
from .gateway import DEFAULT_IDE, PLUGIN_SHA, ROUTE, connection_project, run_gateway
from .service import ensure_idle, sha256
from .storage import canonical, now

KINDS = {
    "current": "上载当前程序镜像",
    "download": "历史：下载时备份",
    "online": "历史：在线修改备份",
    "manual": "历史：已有手动备份",
}
DEFAULT_TOOL = r"C:\Inovance Control\InoProShop\InoProShopTool"
COMM_SHA = "94953979fd6cb87a5108b5c41231ead6f62f9092d5163d2a8084479c3135c988"
TOOL_SHA = "af6c2abe6ba956fa09ab8093be5536b152d23f8101864c61ceb17f8b48537d24"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def validate_tool(directory):
    directory = Path(directory)
    for filename, expected in (("Communication.dll", COMM_SHA), ("InoProShopTool.exe", TOOL_SHA)):
        path = directory / filename
        if not path.is_file() or sha256(path) != expected:
            raise ValueError("本机工具组件未匹配已核对版本，请使用 InoProShopTool 1.3.130.5 原始安装")
    return directory.resolve()


def prepare_bridge(root, directory):
    """使用本机 .NET Framework 编译自有桥接代码，不复制或分发厂商组件。"""
    directory = validate_tool(directory)
    source = Path(__file__).parent / "vendor" / "ReadOnlyBridge.cs"
    folder = Path(root) / "bridge" / sha256(source)[:16]
    executable = folder / "ReadOnlyBridge.exe"
    if executable.is_file():
        return executable
    compiler = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        raise ValueError("未找到 .NET Framework C# 编译器；上载功能需要本机 Windows/.NET Framework")
    folder.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:exe",
            f"/out:{executable}",
            "/r:System.Web.Extensions.dll",
            f"/r:{directory / 'Communication.dll'}",
            str(source),
        ],
        capture_output=True,
        creationflags=NO_WINDOW,
        timeout=60,
    )
    if result.returncode or not executable.is_file():
        raise RuntimeError("只读桥接编译失败：" + result.stdout.decode("utf-8", errors="replace"))
    return executable


def run_vendor(root, tool_dir, request, on_event, timeout=900):
    directory = validate_tool(tool_dir)
    executable = prepare_bridge(root, directory)
    timed_out = threading.Event()
    with subprocess.Popen(
        [str(executable), str(directory)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        creationflags=NO_WINDOW,
        cwd=root,
    ) as process:

        def expire():
            timed_out.set()
            # 此子进程只有只读上载能力，与发布/下载进程分离。
            process.kill()

        timer = threading.Timer(timeout, expire)
        timer.daemon = True
        timer.start()
        complete, error = False, ""
        try:
            process.stdin.write(canonical(request) + "\n")
            process.stdin.flush()
            process.stdin.close()
            for line in process.stdout:
                data = json.loads(line.lstrip("\ufeff"))
                if data["type"] == "error":
                    error = data["message"]
                if data["type"] == "complete":
                    complete = True
                on_event(data)
            code = process.wait()
            if timed_out.is_set():
                raise TimeoutError("只读上载超时，未生成有效备份")
            if code or error or not complete:
                raise RuntimeError(error or "只读桥接异常退出，未生成有效备份")
        except BaseException:
            if process.poll() is None:
                process.kill()
            process.wait()
            raise
        finally:
            timer.cancel()


def create_upload(store, device_id, environment, kind, operator):
    if environment not in ("mock", "production_readonly") or kind not in KINDS:
        raise ValueError("上载环境或备份类型无效")
    if not operator.strip():
        raise ValueError("请填写操作人")
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        if row is None or row["model"] != "AM521":
            raise ValueError("请选择 AM521 设备")
        if environment == "mock" and row["current_source"] == "plc":
            raise ValueError("该设备已有现场备份，请使用独立模拟设备")
        ensure_idle(db, device_id)
        identity = uuid.uuid4().hex
        timestamp = now()
        db.execute(
            "INSERT INTO program_backups(id,device_id,device_code,ip,model,environment,kind,operator,"
            "status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                identity,
                device_id,
                row["code"],
                row["ip"],
                row["model"],
                environment,
                kind,
                operator.strip(),
                "queued",
                timestamp,
                timestamp,
            ),
        )
        db.execute(
            "UPDATE program_backups SET metadata=? WHERE id=?", (canonical({"route": ROUTE}), identity)
        )
    return identity


def log_upload(store, identity, message):
    with store.connect() as db:
        db.execute(
            "UPDATE program_backups SET log=substr(log || ?, -200000),updated_at=? WHERE id=?",
            (f"{now()}  {message}\n", now(), identity),
        )


def mock_upload(store, task, folder, receive):
    device = store.one("SELECT * FROM devices WHERE id=?", (task["device_id"],))
    if not device["mock_online"]:
        raise ConnectionError("模拟设备离线")
    if device["mock_fault"]:
        raise RuntimeError("模拟上载故障；设备参数和版本保持不变")
    runtime = store.one("SELECT * FROM mock_runtime WHERE device_id=?", (task["device_id"],))
    receive({"type": "identity", "model": "AM521", "name": device["code"], "simulated": True})
    if task["kind"] == "current":
        code = uuid.uuid5(uuid.NAMESPACE_URL, "mock-code:" + runtime["version"])
        data = uuid.uuid5(uuid.NAMESPACE_URL, "mock-data:" + runtime["version"])
        state = {"application": "Application", "state": "run", "code_guid": str(code), "data_guid": str(data)}
        contents = [
            b"\x81\x01\xd4\x00\x70\x8c\x80\x00Application\x00\x71\xa0\x80\x00"
            + code.bytes_le
            + data.bytes_le
            + b"MOCK ONLY",
            b"MOCK ONLY CRC",
        ]
        receive({"type": "files", "count": 2})
        for index, (name, content) in enumerate(zip(("Application.app", "Application.crc"), contents)):
            path = folder / f"{index:03}.bin"
            path.write_bytes(content)
            receive(
                {
                    "type": "file",
                    "index": index,
                    "remote": "PlcLogic/Application/" + name,
                    "size": len(content),
                    "crc32": zlib.crc32(content),
                }
            )
        receive({"type": "runtime", "before": state, "after": state.copy()})
        receive({"type": "complete"})
        return
    receive({"type": "backups", "description": "仅模拟数据，不是有效 PLC 程序"})
    content = canonical(
        {"mock_only": True, "version": runtime["version"], "parameters": json.loads(runtime["parameters"])}
    ).encode("utf-8")
    (folder / "000.bin").write_bytes(content)
    receive({"type": "files", "count": 1})
    receive(
        {
            "type": "file",
            "index": 0,
            "remote": "mock-program.json",
            "size": len(content),
            "crc32": zlib.crc32(content),
        }
    )
    receive({"type": "complete"})


def run_upload(store, identity, credentials=None, *, vendor_runner=None):
    from .worker import worker_lock

    with worker_lock(store.root):
        task = store.one("SELECT * FROM program_backups WHERE id=?", (identity,))
        with store.connect() as db:
            if (
                db.execute(
                    "UPDATE program_backups SET status='running',updated_at=? WHERE id=? AND status='queued'",
                    (now(), identity),
                ).rowcount
                != 1
            ):
                raise ValueError("上载任务状态不允许启动，请新建任务")
        folder = store.root / "program-backups" / identity
        metadata, files = {}, []
        route = json.loads(task["metadata"]).get("route")
        expected_count = None
        committed = False

        def receive(data):
            nonlocal expected_count
            kind = data["type"]
            if kind in ("identity", "backups"):
                metadata[kind] = data
                if kind == "identity":
                    model = data.get("model", "")
                    if model != "AM521" and not model.startswith("AM521-"):
                        raise ValueError("实际设备型号不是 AM521，已停止上载")
                    log_upload(store, identity, f"设备身份已读取：{model}")
                else:
                    log_upload(store, identity, "已有备份信息已读取")
            elif kind == "files":
                expected_count = data["count"]
                log_upload(store, identity, f"待上载文件：{expected_count} 个")
            elif kind == "file":
                index = data["index"]
                if type(index) is not int or index != len(files):
                    raise ValueError("上载文件序号无效")
                path = folder / f"{index:03}.bin"
                content = path.read_bytes()
                if "sha256" in data:
                    if (
                        len(content) != data["size"]
                        or sha256(path) != data["sha256"]
                        or data.get("verification") != "double-read-sha256"
                    ):
                        raise ValueError("上载文件长度或双重读取 SHA256 校验失败")
                elif len(content) != data["size"] or zlib.crc32(content) != data["crc32"]:
                    raise ValueError("上载文件长度或 CRC32 校验失败")
                files.append({**data, "path": path.name, "sha256": sha256(path)})
                log_upload(
                    store, identity, f"文件 {index + 1} 已通过完整性及 SHA256 校验，共 {len(content)} 字节"
                )
            elif kind == "message":
                log_upload(store, identity, data["message"])
            elif kind == "runtime":
                metadata["runtime"] = data
            elif kind == "progress":
                log_upload(store, identity, f"正在读取文件 {data['index'] + 1}：{data['bytes']} 字节")

        try:
            device = store.one("SELECT * FROM devices WHERE id=?", (task["device_id"],))
            if (
                any(task[key] != device[key] for key in ("ip", "model"))
                or task["device_code"] != device["code"]
            ):
                raise ValueError("设备身份发生变化，请重新确认目标")
            if task["model"] != "AM521":
                raise ValueError("仅支持 AM521")
            folder.mkdir(parents=True, exist_ok=False)
            log_upload(
                store,
                identity,
                f"{'真实只读' if task['environment'] == 'production_readonly' else '模拟'}上载开始：{task['ip']} / {KINDS[task['kind']]}",
            )
            if task["environment"] == "mock":
                mock_upload(store, task, folder, receive)
            elif task["environment"] == "production_readonly":
                if route != ROUTE:
                    raise ValueError("旧任务未确认 CPE 网关通道，请核对设备 CPE IP 后重新上载")
                runner = vendor_runner or run_gateway
                runner(
                    store.root,
                    store.setting("inopro_ide_path", DEFAULT_IDE),
                    {
                        "mode": "upload",
                        "ip": task["ip"],
                        "kind": task["kind"],
                        "output": str(folder),
                        "route": route,
                        "template": connection_project(store),
                        "username": (credentials or {}).get("username", ""),
                        "password": (credentials or {}).get("password", ""),
                    },
                    receive,
                )
            else:
                raise ValueError("未知上载环境")
            if not metadata.get("identity") or expected_count != len(files) or not files:
                raise ValueError("备份文件不完整，拒绝归档")
            if not sum(item["size"] for item in files):
                raise ValueError("备份文件均为空，拒绝归档")
            current = None
            if task["kind"] == "current":
                if "runtime" not in metadata:
                    raise ValueError("没有实机运行标识，不能归档当前镜像")
                current = validate_current_program(
                    metadata["runtime"], files, folder, simulated=task["environment"] == "mock"
                )
                # 当前程序仅允许两个已核对的固定文件名，导出后可直接识别文件用途。
                for item in files:
                    original = folder / item["path"]
                    item["path"] = Path(item["remote"]).name
                    original.rename(folder / item["path"])
            manifest = {
                "format": "plc-manager-backup-v1",
                "id": identity,
                "created_at": now(),
                "device_code": task["device_code"],
                "ip": task["ip"],
                "model": task["model"],
                "environment": task["environment"],
                "kind": task["kind"],
                "operator": task["operator"],
                "warning": "PLC 已有备份，不保证等于当前运行程序；不是可编辑工程或可直接发布的 userprg",
                "route": route,
                "gateway_plugin_sha256": PLUGIN_SHA if task["environment"] == "production_readonly" else "",
                "metadata": metadata,
                "files": files,
                "current_program": current,
            }
            if current:
                manifest["warning"] = (
                    "采集时当前程序镜像；运行标识与应用文件头已核对。不是可编辑工程或已验证可发布的 userprg。"
                )
            pending = folder / "backup.partial"
            with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                for item in files:
                    archive.write(folder / item["path"], item["path"])
            final = folder / "program.plcbackup.zip"
            pending.replace(final)
            with store.connect() as db:
                db.execute(
                    "UPDATE program_backups SET status='succeeded',updated_at=?,path=?,sha256=?,size=?,metadata=? "
                    "WHERE id=? AND status='running'",
                    (
                        now(),
                        str(final.relative_to(store.root)),
                        sha256(final),
                        final.stat().st_size,
                        canonical(manifest),
                        identity,
                    ),
                )
                if current:
                    changed = db.execute(
                        "UPDATE devices SET current_version=CASE WHEN ?1='plc' AND current_source!='plc' THEN '' ELSE current_version END,"
                        "last_query_at=CASE WHEN ?1='plc' AND current_source!='plc' THEN '' ELSE last_query_at END,"
                        "online=CASE WHEN ?1='plc' AND current_source!='plc' THEN NULL ELSE online END,"
                        "query_error=CASE WHEN ?1='plc' AND current_source!='plc' THEN '' ELSE query_error END,"
                        "current_source=?1,current_observation=?,current_fingerprint=?,updated_at=? "
                        "WHERE id=? AND ip=? AND model=? AND code=?",
                        (
                            current["source"],
                            identity,
                            current["fingerprint"],
                            now(),
                            task["device_id"],
                            task["ip"],
                            task["model"],
                            task["device_code"],
                        ),
                    ).rowcount
                    if changed != 1:
                        raise ValueError("设备身份已改变，未归档当前镜像")
            committed = True
            for item in files:
                (folder / item["path"]).unlink()
            log_upload(
                store,
                identity,
                ("当前程序镜像已归档：" + current["backup_label"])
                if current
                else "历史备份已归档；未改变设备当前版本",
            )
            return True
        except Exception as exc:
            if committed:
                # 归档和备份标识已在同一事务中提交；清理失败不能改写已完成结果。
                return True
            message = str(exc)
            for value in (credentials or {}).values():
                if value:
                    message = message.replace(value, "***")
            with store.connect() as db:
                db.execute(
                    "UPDATE program_backups SET status='failed',error=?,updated_at=? WHERE id=?",
                    (message, now(), identity),
                )
            log_upload(store, identity, "上载失败：" + message)
            return False


def verified_backup(store, identity):
    task = store.one("SELECT * FROM program_backups WHERE id=?", (identity,))
    if task["status"] != "succeeded":
        raise ValueError("此上载任务没有已完成的备份")
    path = (store.root / task["path"]).resolve()
    if not path.is_relative_to(store.root / "program-backups") or sha256(path) != task["sha256"]:
        raise ValueError("备份 SHA256 校验失败或路径越界")
    return path


def export_backup(store, identity, destination):
    source = verified_backup(store, identity)
    expected = store.one("SELECT sha256 FROM program_backups WHERE id=?", (identity,))["sha256"]
    destination = Path(destination).resolve()
    if destination == source:
        return source
    # 用户确认过目标后才允许替换；临时文件只在完整复制和校验后转为正式文件。
    temporary = destination.with_name(destination.name + "." + uuid.uuid4().hex + ".partial")
    try:
        shutil.copyfile(source, temporary)
        if sha256(temporary) != expected:
            raise ValueError("导出备份校验失败")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
