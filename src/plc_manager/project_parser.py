"""只读解析工程的共享字符串表，不能代替厂商编译和在线回读。"""

import hashlib
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

TABLE = "__shared_data_storage_string_table__.auxiliary"
SCHEMA = "__shared_data_storage_schema_table__.auxiliary"


@dataclass
class ProjectInfo:
    filename: str
    version: str | None
    plc_model: str | None
    sha256: str
    file_size: int
    warnings: list[str]
    symbols: tuple[str, ...] = ()
    mismatch: bool = False


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def strings(data):
    # 首段为有效记录数、连续编号、UTF-8 字节长度和内容。旧文件尾部可能保留无效字节。
    pos = 0

    def number():
        nonlocal pos
        value = 0
        for shift in range(0, 35, 7):
            if pos >= len(data):
                break
            byte = data[pos]
            pos += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value
        raise ValueError("字符串表长度无效")

    for index in range(number()):
        if number() != index:
            raise ValueError("字符串表索引异常")
        length = number()
        if pos + length > len(data):
            raise ValueError("字符串表截断")
        yield data[pos : pos + length].decode("utf-8")
        pos += length


def inspect_strings(lines, warnings):
    versions = set()
    models = set()
    uncertain = False
    for line in lines:
        if model := re.fullmatch(r"(AM\d{3,4})(?:-[A-Z0-9/]+)?", line.strip(), re.I):
            models.add(model[1].upper())
        if "PLC版本" not in line:
            continue
        code = re.sub(r"\(\*.*?\*\)|//[^\n]*", "", line, flags=re.S)
        for part in code.splitlines():
            if re.search(r"(?<!\w)PLC版本\s*:=", part, re.I):
                match = re.fullmatch(
                    r"\s*(?:GVL_系统\s*\.\s*)?PLC版本\s*:=\s*'([^'\r\n$]+)'\s*;\s*", part, re.I
                )
                if match and match[1].strip() == match[1]:
                    versions.add(match[1])
                else:
                    uncertain = True
    version = next(iter(versions)) if len(versions) == 1 and not uncertain else None
    model = next(iter(models)) if len(models) == 1 else None
    if not version:
        warnings.append("PLC版本赋值缺失、存在多个候选或无法确定生效值，待确认")
    if model != "AM521":
        warnings.append("型号不兼容或无法唯一确认 AM521")
    return version, model


class ProjectParser:
    calculate_sha256 = staticmethod(sha256)

    def parse(self, path):
        path = Path(path)
        if path.suffix.lower() != ".project":
            raise ValueError("请选择 .project 工程")
        warnings, symbols = [], set()
        digest = sha256(path)
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if (
                    len(set(names)) != len(names)
                    or not all(
                        any(n.endswith(ext) and archive.getinfo(n).file_size for n in names)
                        for ext in (".object", ".meta")
                    )
                    or sum(x.file_size for x in archive.infolist()) > 512 * 1024 * 1024
                    or archive.testzip()
                ):
                    raise ValueError("工程结构、大小或 CRC 异常")
                if TABLE not in names or SCHEMA not in names or not archive.getinfo(SCHEMA).file_size:
                    raise ValueError("缺少共享字符串表或架构表")
                version, model = inspect_strings(strings(archive.read(TABLE)), warnings)
                for name in names:
                    if name.lower().endswith(".xml") and archive.getinfo(name).file_size < 4 * 1024 * 1024:
                        try:
                            for node in ElementTree.fromstring(archive.read(name)).iter():
                                if node.tag.split("}")[-1].lower() in ("node", "variable", "symbol"):
                                    if key := node.get("name") or node.get("Name"):
                                        symbols.add(key)
                        except ElementTree.ParseError:
                            warnings.append("无法解析 XML：" + name)
        except (zipfile.BadZipFile, RuntimeError, UnicodeError) as exc:
            raise ValueError("工程损坏、已加密或编码不受支持") from exc
        if digest != sha256(path):
            raise ValueError("解析期间文件发生变化")
        token = re.search(r"(?:[A-Z0-9]+-)*V\d+(?:\.\d+)+(?:-[A-Z0-9-]*\[\d{8}\])?", path.stem, re.I)
        mismatch = bool(
            version and token and not re.search(re.escape(token[0]) + r"(?![\d.])", version, re.I)
        )
        if mismatch:
            warnings.append("文件名版本与内部赋值不一致，请核对后确认")
        return ProjectInfo(
            path.name, version, model, digest, path.stat().st_size, warnings, tuple(sorted(symbols)), mismatch
        )

    def extract_version(self, path):
        return self.parse(path).version

    def extract_plc_model(self, path):
        return self.parse(path).plc_model

    def compare(self, old, new):
        def entries(path):
            self.parse(path)
            with zipfile.ZipFile(path) as archive:
                return {n: hashlib.sha256(archive.read(n)).hexdigest() for n in archive.namelist()}

        a, b = entries(old), entries(new)
        return {
            "added": sorted(b.keys() - a.keys()),
            "removed": sorted(a.keys() - b.keys()),
            "changed": sorted(n for n in a.keys() & b.keys() if a[n] != b[n]),
        }
