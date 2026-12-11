"""只读扫描明确指定的安装目录；不启动 EXE、不加载 DLL、不扫描网络。"""

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path


def inspect(root, package=None):
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError("安装目录不存在")
    targets = [
        root / "InoProShopTool" / "InoProShopTool.exe",
        root / "InoProShopTool" / "zh-CHS" / "Tool Manual.pdf",
        root / "CODESYS" / "Common" / "InoProShop.exe",
        root / "CODESYS" / "Common" / "ScriptEngine.dll",
        root / "CODESYS" / "Online Help" / "ScriptEngine.chm",
    ]
    targets += list((root / "CODESYS" / "Profiles").glob("InoProShop*.profile"))
    plugins = root / "CODESYS" / "PlugIns"
    targets += list(plugins.glob("*/*/ScriptDriver*.dll"))
    records = []
    for path in targets:
        record = {"path": str(path), "exists": path.is_file()}
        if path.is_file():
            data = path.read_bytes()
            record.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
            # 文件静态版本信息，不执行厂商代码。
            if path.suffix.lower() in (".exe", ".dll"):
                try:
                    import pefile

                    pe = pefile.PE(data=data, fast_load=True)
                    pe.parse_data_directories(
                        directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
                    )
                    fixed = getattr(pe, "VS_FIXEDFILEINFO", [])
                    if fixed:
                        v = fixed[0]
                        record["file_version"] = ".".join(
                            map(
                                str,
                                [
                                    v.FileVersionMS >> 16,
                                    v.FileVersionMS & 65535,
                                    v.FileVersionLS >> 16,
                                    v.FileVersionLS & 65535,
                                ],
                            )
                        )
                    pe.close()
                except (ImportError, ValueError) as exc:
                    record["version_note"] = "未提取版本信息：" + str(exc)
                strings = re.findall(rb"[\x20-\x7e]{8,180}", data)
                hints = [
                    s.decode("ascii")
                    for s in strings
                    if any(
                        term in s.lower()
                        for term in (b"commandline", b"runscript", b"userprg", b"getcommandlineargs")
                    )
                ]
                record["unverified_static_hints"] = sorted(set(hints))[:30]
        records.append(record)
    package_record = None
    if package:
        path = Path(package).resolve()
        if not path.is_file():
            raise ValueError("指定的用户程序包不存在")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        package_record = {
            "path": str(path),
            "size": path.stat().st_size,
            "sha256": digest.hexdigest(),
            "format": "未解析；型号兼容性与签名尚未验证",
        }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "offline-files-only",
        "plc_network_access": False,
        "vendor_executable_started": False,
        "production_ready": False,
        "files": records,
        "package": package_record,
        "limitations": [
            "静态字符串不代表公开或可用的命令行接口",
            "脚本组件存在不代表支持下载或参数备份",
            "未验证 AM521/AM522 在线身份、下载握手、重启、运行版本、参数区保留",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-root", required=True, type=Path)
    parser.add_argument("--package", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = inspect(args.install_root, args.package)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print("离线证据已写入：" + str(args.output))


if __name__ == "__main__":
    main()
