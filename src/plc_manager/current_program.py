"""实机运行标识与已验证 AM521 应用文件头的一致性校验。"""

import hashlib
import uuid

from .storage import canonical


def application_header_guids(content):
    # 本机 V1.9.1.6 / AM521 3.5.11.50 实测格式；格式变化时明确拒绝。
    if (
        len(content) < 56
        or content[:2] != b"\x81\x01"
        or content[4:24] != b"\x70\x8c\x80\x00Application\x00\x71\xa0\x80\x00"
    ):
        raise ValueError("当前应用文件头不是已验证的 AM521 Application 格式")
    return str(uuid.UUID(bytes_le=content[24:40])), str(uuid.UUID(bytes_le=content[40:56]))


def validate_current_program(runtime, files, folder, *, simulated=False):
    before, after = runtime["before"], runtime["after"]
    keys = ("application", "code_guid", "data_guid")
    if any(before.get(key) != after.get(key) for key in keys):
        raise ValueError("上载期间 PLC 当前程序发生变化，未更新当前版本")
    if before.get("application") != "Application":
        raise ValueError("当前仅验证单个 Application 应用")
    for key in ("code_guid", "data_guid"):
        if uuid.UUID(before[key]).int == 0:
            raise ValueError("PLC 当前程序校验标识为空")
    by_remote = {item["remote"]: item for item in files}
    expected = {"PlcLogic/Application/Application.app", "PlcLogic/Application/Application.crc"}
    if set(by_remote) != expected or len(files) != 2:
        raise ValueError("当前程序文件集合不完整")
    app = folder / by_remote["PlcLogic/Application/Application.app"]["path"]
    code, data = application_header_guids(app.read_bytes()[:128])
    if (code, data) != (before["code_guid"], before["data_guid"]):
        raise ValueError("PLC 磁盘程序与当前运行程序不一致，未更新当前版本")
    identity = {"model": "AM521", **{key: before[key] for key in keys}}
    fingerprint = hashlib.sha256(canonical(identity).encode("utf-8")).hexdigest()
    return {
        "backup_label": ("模拟-" if simulated else "现场-") + fingerprint[:12],
        "fingerprint": fingerprint,
        "source": "mock" if simulated else "plc",
        "runtime": runtime,
        "application_header_matches_runtime": True,
        "file_sha256": by_remote["PlcLogic/Application/Application.app"]["sha256"],
    }


VERSION_SYMBOL = "GVL_系统.PLC版本"


def version_status(device, archived, target=""):
    if device["online"] == 0:
        return "设备离线"
    if device["query_error"]:
        return "查询失败"
    version = device["current_version"]
    if not version or not device["last_query_at"]:
        return "版本未知"
    if version not in archived:
        return "未归档版本"
    target = target or device["target_version"]
    if not target:
        return "已归档"
    return "已是目标版本" if target == version else "与目标版本不同"
