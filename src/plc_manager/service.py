"""设备、不可变版本归档和发布计划的业务约束。"""

import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import uuid
from collections import Counter
from pathlib import Path

from .project_parser import ProjectParser, sha256
from .storage import canonical, event, now

MODELS = ("AM521",)
ACTIVE = ("preflight", "backing_up", "downloading", "verifying")
FAULTS = (
    "",
    "preflight",
    "backing_up",
    "downloading",
    "verifying",
    "parameters",
    "disconnect",
    "mismatch",
    "stopped",
)
MAX_IP_BATCH = 1000


def payload_sha(payload):
    return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()


def validate_device(values):
    result = {key: str(values.get(key, "")).strip() for key in ("code", "ip", "model", "project", "workshop")}
    if any(not value for value in result.values()):
        raise ValueError("设备编号、IP、型号、项目和车间均为必填项")
    if len(result["code"]) > 64:
        raise ValueError("设备编号不能超过 64 个字符")
    for field in ("name", "remarks"):
        result[field] = str(values.get(field, "")).strip()
    address = ipaddress.ip_address(result["ip"])
    if (
        address.version != 4
        or address.is_multicast
        or address.is_unspecified
        or str(address) == "255.255.255.255"
    ):
        raise ValueError("请输入有效的 IPv4 单播地址")
    result["ip"] = str(address)
    if result["model"] not in MODELS:
        raise ValueError("仅支持 AM521")
    parameters = values.get("parameters", {})
    if isinstance(parameters, str):
        parameters = json.loads(parameters)
    if not isinstance(parameters, dict):
        raise ValueError("独立参数必须是 JSON 对象")
    result["parameters"] = canonical(parameters)
    result["mock_online"] = int(bool(values.get("mock_online", True)))
    result["mock_fault"] = values.get("mock_fault", "")
    if result["mock_fault"] not in FAULTS:
        raise ValueError("不支持的模拟故障类型")
    return result


def ensure_idle(db, device_id):
    if db.execute(
        "SELECT 1 FROM program_backups WHERE device_id=? AND status IN ('queued','running')",
        (device_id,),
    ).fetchone():
        raise ValueError("设备存在未结束的上载任务，不能修改、删除或发布")
    if db.execute(
        "SELECT 1 FROM tasks WHERE device_id=? AND status IN "
        "('waiting','preflight','backing_up','downloading','verifying')",
        (device_id,),
    ).fetchone():
        raise ValueError("设备存在未结束的发布任务，不能修改或删除")


def generate_ip_devices(
    *,
    model,
    project,
    workshop,
    prefix="OHT-",
    start_number=1,
    digits=3,
    numbering="sequence",
    start_ip="",
    end_ip="",
    ip_list=None,
):
    """按输入顺序生成设备台账，不探测网络，也不复制任何车辆独立参数。"""
    if numbering not in ("sequence", "last_octet") or not 1 <= digits <= 8 or start_number < 0:
        raise ValueError("设备编号规则无效")
    if ip_list is None:
        try:
            first = ipaddress.IPv4Address(start_ip.strip())
            last = ipaddress.IPv4Address(end_ip.strip())
        except ipaddress.AddressValueError as exc:
            raise ValueError("请输入有效的起始和结束 IPv4 地址") from exc
        count = int(last) - int(first) + 1
        if count <= 0:
            raise ValueError("结束 IP 不能小于起始 IP")
        if count > MAX_IP_BATCH:
            raise ValueError(f"单次最多添加 {MAX_IP_BATCH} 台设备，请缩小 IP 范围")
        addresses = [str(ipaddress.IPv4Address(int(first) + offset)) for offset in range(count)]
    else:
        addresses = [item for item in re.split(r"[\s,，;；]+", ip_list.strip()) if item]
        if not addresses:
            raise ValueError("请填写至少一个 IPv4 地址")
        if len(addresses) > MAX_IP_BATCH:
            raise ValueError(f"单次最多添加 {MAX_IP_BATCH} 台设备")
    result = []
    for index, address in enumerate(addresses):
        try:
            ip = str(ipaddress.IPv4Address(address))
            number = start_number + index if numbering == "sequence" else int(ip.rsplit(".", 1)[1])
            result.append(
                validate_device(
                    {
                        "code": f"{prefix.strip()}{number:0{digits}d}",
                        "ip": ip,
                        "model": model,
                        "project": project,
                        "workshop": workshop,
                        "parameters": {},
                    }
                )
            )
        except ValueError as exc:
            raise ValueError(f"第 {index + 1} 个地址（{address}）：{exc}") from exc
    return result


def device_addition_preview(values, existing):
    ip_counts = Counter(value["ip"] for value in values)
    code_counts = Counter(value["code"] for value in values)
    existing_ips = {value["ip"] for value in existing}
    existing_codes = {value["code"] for value in existing}
    result = []
    for value in values:
        conflicts = []
        if ip_counts[value["ip"]] > 1:
            conflicts.append("本批次 IP 重复")
        if code_counts[value["code"]] > 1:
            conflicts.append("本批次编号重复")
        if value["ip"] in existing_ips:
            conflicts.append("IP 已存在")
        if value["code"] in existing_codes:
            conflicts.append("编号已存在")
        result.append({**value, "conflicts": conflicts})
    return result


class Service:
    def __init__(self, store):
        self.store = store

    def preview_device_additions(self, values):
        if not values or len(values) > MAX_IP_BATCH:
            raise ValueError(f"请选择 1～{MAX_IP_BATCH} 台设备")
        normalized = [validate_device(value) for value in values]
        return device_addition_preview(normalized, self.store.rows("SELECT code,ip FROM devices"))

    def add_devices(self, values):
        """提交时重新核对冲突；设备台账与模拟运行记录在同一事务中创建。"""
        if not values or len(values) > MAX_IP_BATCH:
            raise ValueError(f"请选择 1～{MAX_IP_BATCH} 台设备")
        normalized = [validate_device(value) for value in values]
        ids = []
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            preview = device_addition_preview(
                normalized, db.execute("SELECT code,ip FROM devices").fetchall()
            )
            conflicts = [row for row in preview if row["conflicts"]]
            if conflicts:
                first = conflicts[0]
                raise ValueError(
                    f"发现 {len(conflicts)} 台冲突，未添加任何设备：{first['ip']} / "
                    f"{first['code']}：{'、'.join(first['conflicts'])}"
                )
            for value in normalized:
                cursor = db.execute(
                    f"INSERT INTO devices({','.join(value)},updated_at) VALUES "
                    f"({','.join('?' for _ in range(len(value) + 1))})",
                    (*value.values(), now()),
                )
                ids.append(cursor.lastrowid)
                db.execute(
                    "INSERT INTO mock_runtime VALUES (?,?,?)", (cursor.lastrowid, "", value["parameters"])
                )
            event(db, None, None, f"按 IP 批量添加设备，共 {len(ids)} 台；初始状态未查询")
        return ids

    def save_device(self, values, device_id=None):
        value = validate_device(values)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if device_id is None:
                keys = list(value)
                cursor = db.execute(
                    f"INSERT INTO devices({','.join(keys)},updated_at) VALUES "
                    f"({','.join('?' for _ in range(len(keys) + 1))})",
                    (*value.values(), now()),
                )
                device_id = cursor.lastrowid
                db.execute("INSERT INTO mock_runtime VALUES (?,?,?)", (device_id, "", value["parameters"]))
            else:
                ensure_idle(db, device_id)
                old = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
                if old is None:
                    raise ValueError("设备不存在")
                if old["model"] != "AM521":
                    raise ValueError("旧型号记录仅供历史追溯，禁止更改设备身份")
                if old["maintenance"] and any(
                    value[k] != old[k] for k in ("code", "ip", "model", "parameters")
                ):
                    raise ValueError("隔离期间不能改变设备身份或参数，只能调整模拟故障设置")
                db.execute(
                    f"UPDATE devices SET {','.join(k + '=?' for k in value)},updated_at=? WHERE id=?",
                    (*value.values(), now(), device_id),
                )
                if any(value[key] != old[key] for key in ("ip", "model", "code")):
                    db.execute("UPDATE mock_runtime SET version='' WHERE device_id=?", (device_id,))
                    db.execute(
                        "UPDATE devices SET current_version='',current_source='mock',current_observation='',current_fingerprint='',runtime_project='',last_query_at='',query_error='',target_version='',online=NULL WHERE id=?",
                        (device_id,),
                    )
                # 模拟器允许空闲时设置参数；这不是实际 PLC 的参数写入接口。
                if not old["maintenance"]:
                    db.execute(
                        "UPDATE mock_runtime SET parameters=? WHERE device_id=?",
                        (value["parameters"], device_id),
                    )
        return device_id

    def delete_devices(self, ids):
        if not ids:
            raise ValueError("请先选择设备")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for device_id in ids:
                ensure_idle(db, device_id)
                if db.execute("SELECT 1 FROM tasks WHERE device_id=?", (device_id,)).fetchone():
                    raise ValueError("设备已有发布历史，保留设备以保障追溯")
                db.execute("DELETE FROM devices WHERE id=? AND maintenance=0", (device_id,))

    def import_devices(self, path):
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=False)
        try:
            sheet = workbook.active
            rows = sheet.iter_rows(values_only=True)
            headers = next(rows, ())
            expected = ["设备编号", "CPE IP地址", "PLC型号", "项目", "车间", "独立参数JSON"]
            normalized = ["CPE IP地址" if value == "IP地址" else value for value in headers]
            if normalized != expected:
                raise ValueError("表头必须依次为：" + "、".join(expected))
            values = []
            for line, row in enumerate(rows, 2):
                if not any(value is not None for value in row):
                    continue
                try:
                    value = dict(
                        zip(
                            ("code", "ip", "model", "project", "workshop", "parameters"),
                            ("" if v is None else v for v in row),
                        )
                    )
                    value["parameters"] = value["parameters"] or "{}"
                    values.append(validate_device(value))
                except (ValueError, TypeError) as exc:
                    raise ValueError(f"第 {line} 行：{exc}") from exc
                if len(values) > 10000:
                    raise ValueError("单次导入不超过 10000 台设备")
            if not values:
                raise ValueError("导入文件没有设备记录")
            with self.store.connect() as db:
                for value in values:
                    keys = list(value)
                    cursor = db.execute(
                        f"INSERT INTO devices({','.join(keys)},updated_at) VALUES "
                        f"({','.join('?' for _ in range(len(keys) + 1))})",
                        (*value.values(), now()),
                    )
                    db.execute(
                        "INSERT INTO mock_runtime VALUES (?,?,?)", (cursor.lastrowid, "", value["parameters"])
                    )
            return len(values)
        finally:
            workbook.close()

    def archive_project(self, source, author, notes, *, confirmed_sha=""):
        info = ProjectParser().parse(source)
        if confirmed_sha and confirmed_sha != info.sha256:
            raise ValueError("预览后工程已变化，请重新确认")
        if info.mismatch and not confirmed_sha:
            raise ValueError("文件名不一致，请确认工程 SHA256")
        name = info.version or "待确认-" + info.sha256[:16]
        return self.archive_version(name, author, notes, source, {}, info=info)

    def archive_version(self, name, author, notes, source, artifacts, mock_only=False, *, info=None):
        if not name.strip() or not author.strip() or not notes.strip():
            raise ValueError("版本名称、修改人员、修改说明不能为空")
        if (not artifacts and info is None) or set(artifacts) - set(MODELS):
            raise ValueError("至少提供一种受支持型号的独立构建产物")
        if self.store.rows("SELECT id FROM versions WHERE name=?", (name.strip(),)):
            old = self.store.one("SELECT source_sha FROM versions WHERE name=?", (name.strip(),))
            incoming = sha256(source)
            if old["source_sha"] == incoming:
                raise ValueError("版本名称已存在，重复导入")
            with self.store.connect() as db:
                db.execute("UPDATE versions SET review='冲突' WHERE name=?", (name.strip(),))
                event(
                    db,
                    None,
                    None,
                    f"工程冲突：{name} 原始 {old['source_sha']} 新文件 {incoming}",
                    "WARN",
                )
            raise ValueError("版本名称已存在，SHA256 冲突，已禁止发布")
        paths = {model: Path(path).resolve() for model, path in artifacts.items()}
        for path in [Path(source), *paths.values()]:
            if not path.is_file() or path.stat().st_size == 0:
                raise ValueError("工程和产物必须是非空文件")
        for path in paths.values():
            if path.suffix.lower() != ".userprg":
                raise ValueError("构建产物必须是 .userprg 文件；不会假设包内格式")
        version_id = uuid.uuid4().hex
        folder = self.store.root / "versions" / version_id
        folder.mkdir(parents=True)
        try:
            source_target = folder / ("source" + Path(source).suffix)
            shutil.copyfile(source, source_target)
            source_hash = sha256(source_target)
            if info and source_hash != info.sha256:
                raise ValueError("复制期间工程已变化")
            review = ("待确认" if not info.version or info.plc_model != "AM521" else "已解析") if info else ""
            records = []
            for model, path in paths.items():
                target = folder / model / "Application.userprg"
                target.parent.mkdir()
                shutil.copyfile(path, target)
                records.append(
                    (
                        version_id,
                        model,
                        str(target.relative_to(self.store.root)),
                        sha256(target),
                        target.stat().st_size,
                    )
                )
            manifest = {
                "id": version_id,
                "name": name.strip(),
                "author": author.strip(),
                "notes": notes.strip(),
                "mock_only": bool(mock_only),
                "source_sha256": source_hash,
                "filename": Path(source).name,
                "plc_model": info.plc_model if info else None,
                "warnings": info.warnings if info else [],
                "artifacts": [{"model": r[1], "sha256": r[3], "size": r[4]} for r in records],
            }
            (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
            (folder / ".gitattributes").write_text("* -text\n", "utf-8")
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

            def git(*args):
                return subprocess.run(
                    [
                        "git",
                        "-c",
                        "core.autocrlf=false",
                        "-c",
                        "user.name=PLC Manager",
                        "-c",
                        "user.email=archive@plc-manager.local",
                        "-c",
                        "commit.gpgsign=false",
                        *args,
                    ],
                    cwd=folder,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=True,
                    creationflags=flags,
                    timeout=120,
                ).stdout.strip()

            git("init")
            git("add", "--all")
            git("commit", "-m", "归档 PLC 工程")
            commit = git("rev-parse", "HEAD")
            with self.store.connect() as db:
                db.execute(
                    "INSERT INTO versions(id,name,notes,author,created_at,source_path,source_sha,git_commit,mock_only,filename,plc_model,review,warnings) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        version_id,
                        name.strip(),
                        notes.strip(),
                        author.strip(),
                        now(),
                        str(source_target.relative_to(self.store.root)),
                        source_hash,
                        commit,
                        int(mock_only),
                        Path(source).name,
                        (info.plc_model or "") if info else "",
                        review,
                        " / ".join(info.warnings) if info else "",
                    ),
                )
                db.executemany("INSERT INTO artifacts VALUES (?,?,?,?,?)", records)
            return version_id
        except Exception:
            # 仅清理本次生成的 UUID 目录，不触碰用户原始工程。
            if folder.parent == (self.store.root / "versions") and folder.name == version_id:
                shutil.rmtree(folder, ignore_errors=True)
            raise

    def verified_artifact(self, version_id, model):
        version = self.store.one("SELECT * FROM versions WHERE id=?", (version_id,))
        if not version["review"] and not version["mock_only"]:
            raise ValueError("旧工程未经内部版本解析，请先核对并重新导入")
        if version["review"] in ("待确认", "冲突"):
            raise ValueError("版本" + version["review"] + "，禁止发布")
        if version["review"] == "已解析":
            if model != "AM521" or version["plc_model"] != model:
                raise ValueError("工程型号不兼容")
            self.verify_version(version_id)
            return {"path": version["source_path"], "sha256": version["source_sha"]}
        row = self.store.one("SELECT * FROM artifacts WHERE version_id=? AND model=?", (version_id, model))
        path = (self.store.root / row["path"]).resolve()
        if not path.is_relative_to(self.store.root / "versions") or sha256(path) != row["sha256"]:
            raise ValueError("构建产物 SHA256 校验失败或路径越界")
        return row

    def verify_version(self, version_id):
        version = self.store.one("SELECT * FROM versions WHERE id=?", (version_id,))
        path = (self.store.root / version["source_path"]).resolve()
        if not path.is_relative_to(self.store.root / "versions") or sha256(path) != version["source_sha"]:
            raise ValueError("工程归档 SHA256 校验失败")
        for artifact in self.store.rows("SELECT * FROM artifacts WHERE version_id=?", (version_id,)):
            target = (self.store.root / artifact["path"]).resolve()
            if (
                not target.is_relative_to(self.store.root / "versions")
                or sha256(target) != artifact["sha256"]
            ):
                raise ValueError("构建产物 SHA256 校验失败或路径越界")

    def preview(self, ids, version_id, kind="deploy", allow_isolated=False):
        if not ids:
            raise ValueError("请先选择设备")
        if kind not in ("deploy", "rollback", "retry"):
            raise ValueError("未知发布类型")
        version = self.store.one("SELECT * FROM versions WHERE id=?", (version_id,))
        self.verify_version(version_id)
        artifact = self.verified_artifact(version_id, "AM521")
        result = []
        for device_id in dict.fromkeys(ids):
            device = self.store.one("SELECT * FROM devices WHERE id=?", (device_id,))
            if device["current_source"] == "plc":
                raise ValueError(device["code"] + " 已有现场备份，模拟发布不能覆盖现场记录")
            if device["model"] not in MODELS:
                raise ValueError("仅支持 AM521；旧型号记录仅供历史追溯")
            if device["maintenance"] and not allow_isolated:
                raise ValueError(device["code"] + " 处于维护隔离，请使用受控失败重试或回滚")
            with self.store.connect() as db:
                ensure_idle(db, device_id)
            if self.store.rows("SELECT 1 FROM tasks WHERE device_id=? AND status='unknown'", (device_id,)):
                raise ValueError(device["code"] + " 存在结果未知的任务，必须先人工核实，禁止直接发布或回滚")
            history = self.store.rows(
                "SELECT v.created_at FROM versions v JOIN batches b ON b.version_id=v.id "
                "JOIN tasks t ON t.batch_id=b.id WHERE t.device_id=? AND t.status='succeeded' "
                "ORDER BY v.created_at DESC",
                (device_id,),
            )
            if kind == "deploy" and history and version["created_at"] < history[0]["created_at"]:
                raise ValueError("目标版本早于已发布版本，请使用受控回滚")
            if kind == "rollback":
                prior = self.store.rows(
                    "SELECT 1 FROM tasks t JOIN batches b ON t.batch_id=b.id "
                    "WHERE t.device_id=? AND b.version_id=? AND t.status='succeeded'",
                    (device_id, version_id),
                )
                if not prior:
                    raise ValueError(device["code"] + " 没有该版本的成功发布记录，不能执行历史回滚")
            result.append({**device, "artifact_sha": artifact["sha256"], "version_name": version["name"]})
        return result

    def create_batch(self, ids, version_id, operator, reason="", kind="deploy", retry_tasks=None):
        if not operator.strip() or (kind != "deploy" and not reason.strip()):
            raise ValueError("操作人必填；重试与回滚还必须填写原因")
        retries = retry_tasks or {}
        if kind == "retry" and set(retries) != set(ids):
            raise ValueError("重试必须关联原失败任务")
        plan = self.preview(ids, version_id, kind, allow_isolated=kind != "deploy")
        batch_id = uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM batches WHERE status IN ('queued','running','pausing','paused')"
            ).fetchone():
                raise ValueError("已有未结束的发布批次，请完成或取消其等待任务")
            db.execute(
                "INSERT INTO batches VALUES (?,?,?,?,?,?,0,?,'mock')",
                (batch_id, version_id, kind, reason.strip(), operator.strip(), "queued", now()),
            )
            for device in plan:
                ensure_idle(db, device["id"])
                if kind == "retry":
                    original = db.execute(
                        "SELECT t.*, b.version_id FROM tasks t JOIN batches b ON b.id=t.batch_id "
                        "WHERE t.id=?",
                        (retries[device["id"]],),
                    ).fetchone()
                    if (
                        not original
                        or original["device_id"] != device["id"]
                        or original["version_id"] != version_id
                    ):
                        raise ValueError("重试任务与设备或目标版本不一致")
                    if original["status"] != "failed":
                        raise ValueError("仅允许人工确认后的失败任务重试；未知结果需先核实")
                    if db.execute(
                        "SELECT 1 FROM tasks WHERE device_id=? AND id>?", (device["id"], original["id"])
                    ).fetchone():
                        raise ValueError("该设备已有后续任务，请从最新失败任务发起重试")
                db.execute(
                    "INSERT INTO tasks(batch_id,device_id,device_code,model,ip,previous_version,"
                    "expected_parameters,artifact_sha,updated_at,retry_of) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        batch_id,
                        device["id"],
                        device["code"],
                        device["model"],
                        device["ip"],
                        device["current_version"],
                        device["parameters"],
                        device["artifact_sha"],
                        now(),
                        retries.get(device["id"]),
                    ),
                )
                db.execute(
                    "UPDATE devices SET target_version=? WHERE id=?", (device["version_name"], device["id"])
                )
            event(
                db, batch_id, None, f"已创建模拟批次，共 {len(plan)} 台；操作人：{operator}；原因：{reason}"
            )
        return batch_id

    def pause(self, batch_id):
        with self.store.connect() as db:
            db.execute(
                "UPDATE batches SET pause_requested=1,status='pausing' WHERE id=? "
                "AND status IN ('queued','running')",
                (batch_id,),
            )
            event(db, batch_id, None, "已请求暂停后续任务；正在执行的任务继续到安全结束")

    def resume(self, batch_id):
        with self.store.connect() as db:
            if (
                db.execute(
                    "UPDATE batches SET pause_requested=0,status='queued' WHERE id=? AND status='paused'",
                    (batch_id,),
                ).rowcount
                != 1
            ):
                raise ValueError("只有已暂停批次可以继续")
            event(db, batch_id, None, "人工继续等待任务")

    def cancel_waiting(self, batch_id):
        with self.store.connect() as db:
            batch = db.execute("SELECT status FROM batches WHERE id=?", (batch_id,)).fetchone()
            if not batch or batch[0] != "paused":
                raise ValueError("请先暂停批次，等待当前任务结束")
            db.execute(
                "UPDATE tasks SET status='cancelled',finished_at=?,updated_at=? WHERE batch_id=? AND status='waiting'",
                (now(), now(), batch_id),
            )
            db.execute("UPDATE batches SET status='completed_errors' WHERE id=?", (batch_id,))
            event(db, batch_id, None, "人工取消剩余等待任务；已执行任务保留原状态")

    def reconcile(self, device_id, operator, reason):
        if not operator.strip() or not reason.strip():
            raise ValueError("解除隔离必须填写操作人与核实原因")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ensure_idle(db, device_id)
            device = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            runtime = db.execute("SELECT * FROM mock_runtime WHERE device_id=?", (device_id,)).fetchone()
            if device and device["current_source"] == "plc":
                raise ValueError("模拟核实不能覆盖现场当前版本")
            if not device or not device["mock_online"] or device["mock_fault"]:
                raise ValueError("请先清除模拟故障并确认模拟设备在线")
            if canonical(json.loads(runtime["parameters"])) != device["parameters"]:
                raise ValueError("参数不一致，不能解除隔离；请通过模拟参数恢复功能处理")
            db.execute(
                "UPDATE devices SET maintenance=0,current_version=?,online=1,last_query_at=?,query_error='',updated_at=? WHERE id=?",
                (runtime["version"], now(), now(), device_id),
            )
            db.execute(
                "UPDATE tasks SET status='reconciled',actual_version=?,run_state='RUN',error=error || '；人工已核实',updated_at=? "
                "WHERE device_id=? AND status='unknown'",
                (runtime["version"], now(), device_id),
            )
            event(db, None, None, f"模拟隔离核实：{device['code']}；{operator}；{reason}")

    def restore_mock_parameters(self, device_id, operator, reason):
        if not operator.strip() or not reason.strip():
            raise ValueError("模拟恢复必须填写操作人和原因")
        with self.store.connect() as db:
            ensure_idle(db, device_id)
            device = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            db.execute(
                "UPDATE mock_runtime SET parameters=? WHERE device_id=?", (device["parameters"], device_id)
            )
            event(db, None, None, f"仅模拟参数恢复：{device['code']}；{operator}；{reason}")
