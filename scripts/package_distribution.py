"""封装 Windows 分发目录，避免 PowerShell 压缩器独占读取 DLL/ZIP 的问题。"""

import argparse
import hashlib
import uuid
import zipfile
from pathlib import Path


def package(root):
    root = Path(root).resolve()
    workspace = Path(__file__).resolve().parents[1]
    if not root.is_relative_to(workspace) or root == workspace:
        raise ValueError("分发目录必须位于项目目录内")
    if not (root / "PLCManager/PLCManager.exe").is_file():
        raise ValueError("缺少待打包的 Windows 程序")
    target = root / "PLCManager-0.1.0-windows-x64.zip"
    temporary = root / ("package-" + uuid.uuid4().hex + ".partial")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in ("PLCManager", "Install.ps1", "README.md", "docs"):
                entry = root / name
                files = sorted(entry.rglob("*")) if entry.is_dir() else [entry]
                for path in files:
                    if path.is_file():
                        archive.write(path, path.relative_to(root).as_posix())
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    with target.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    (root / "SHA256.txt").write_text(f"{digest}  {target.name}\n", "utf-8")
    print("Windows 分发包与 SHA256 已生成：" + str(target))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    package(parser.parse_args().directory)
