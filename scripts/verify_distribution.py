"""验证冻结 EXE 的 GUI 和独立模拟工作进程，不连接 PLC。"""

import argparse
import json
import os
import subprocess
from pathlib import Path

from plc_manager.backups import create_upload, verified_backup
from plc_manager.demo import seed
from plc_manager.service import Service
from plc_manager.storage import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, default=Path("dist/PLCManager/PLCManager.exe"))
    parser.add_argument("--data-dir", type=Path, default=Path("tmp/distribution-check"))
    args = parser.parse_args()
    root = args.data_dir.resolve()
    store = Store(root)
    if store.rows("SELECT id FROM devices"):
        raise ValueError("安装包验收需要新的隔离数据目录")
    seed(store, count=3)
    executable = args.exe.resolve()
    env = dict(os.environ)
    env.pop("QT_QPA_PLATFORM", None)
    gui = subprocess.run([str(executable), "--data-dir", str(root), "--smoke-test"], env=env, timeout=40)
    if gui.returncode != 0:
        raise RuntimeError("冻结应用 GUI 启动失败")
    report = json.loads((root / "smoke-report.json").read_text("utf-8"))
    if report["pages"] != 6 or not report["frozen"]:
        raise RuntimeError("冻结应用页面检查失败")
    if report.get("ip_batch_preview_rows") != 2 or not report.get("ip_batch_can_save"):
        raise RuntimeError("冻结应用按 IP 批量添加界面检查失败")
    if not report.get("device_error_keeps_form") or not report.get("device_retry_saved"):
        raise RuntimeError("冻结应用校验失败后的表单保留或再次保存检查失败")
    if not report.get("upload_defaults_mock") or report.get("supported_models") != ["AM521"]:
        raise RuntimeError("冻结应用上载入口或 AM521 单型号限制检查失败")
    version = store.one("SELECT id FROM versions ORDER BY rowid DESC LIMIT 1")["id"]
    batch = Service(store).create_batch([1, 2, 3], version, "安装包验收")
    worker = subprocess.run(
        [str(executable), "--worker", "--data-dir", str(root), "--batch", batch], timeout=40
    )
    if worker.returncode != 0:
        raise RuntimeError("冻结应用工作进程失败")
    statuses = store.rows("SELECT status FROM tasks")
    if any(task["status"] != "succeeded" for task in statuses):
        raise RuntimeError("冻结应用模拟发布未全部成功")
    report.update(worker_tasks=len(statuses), worker_status="succeeded", vendor_network_access=False)
    upload = create_upload(store, 1, "mock", "download", "安装包验收")
    upload_worker = subprocess.run(
        [str(executable), "--worker", "--data-dir", str(root), "--upload", upload], input=b"{}\n", timeout=40
    )
    if upload_worker.returncode != 0:
        raise RuntimeError("冻结应用模拟上载进程失败")
    report["upload_archive"] = str(verified_backup(store, upload))
    report["upload_status"] = "succeeded"
    current = create_upload(store, 2, "mock", "current", "当前版本安装包验收")
    subprocess.run(
        [str(executable), "--worker", "--data-dir", str(root), "--upload", current],
        input=b"{}\n",
        timeout=40,
        check=True,
    )
    record = store.one("SELECT current_version,current_source,current_observation FROM devices WHERE id=2")
    if (
        record["current_version"] != store.one("SELECT name FROM versions WHERE id=?", (version,))["name"]
        or record["current_source"] != "mock"
        or record["current_observation"] != current
    ):
        raise RuntimeError("冻结程序的上载镜像后版本被错误修改")
    verified_backup(store, current)
    report["current_program_registration"] = record
    for name in ("gateway_bootstrap.py", "gateway_upload.py", "offline_build.py", "version_read.py", "runtime_info.py", "version_host.py"):
        if not (executable.parent / "_internal/plc_manager/vendor" / name).is_file():
            raise RuntimeError("冻结应用缺少网关只读脚本：" + name)
    report["gateway_scripts_packaged"] = True
    # 使用不存在的 IDE 路径阻断厂商进程，验证冻结刷新入口不会回退到模拟运行表。
    from plc_manager.worker import query_targets

    store.set_setting("inopro_ide_path", str(root / "不存在的程序.exe"))
    payload = json.dumps({"targets": query_targets(store, [1])[1]}).encode("utf-8")
    subprocess.run(
        [str(executable), "--worker", "--data-dir", str(root), "--token", "offline-check", "--query", "1"],
        input=payload + b"\n",
        timeout=40,
        check=True,
    )
    checked = store.one("SELECT * FROM devices WHERE id=1")
    if checked["current_source"] != "plc" or checked["current_version"] or not checked["query_error"]:
        raise RuntimeError("实机只读查询未正确阻断模拟回退")
    report["query_rejected_no_ide"] = True
    Path("docs/evidence/distribution-v4.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
    )
    print("冻结应用验收通过：六页 GUI、三台 AM521 模拟发布、模拟上载及备份校验。")


if __name__ == "__main__":
    main()
