"""通过已验证的 InoProShop 网关启动独立只读上载进程。"""

import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from .project_parser import ProjectParser, sha256
from .storage import event

DEFAULT_IDE = r"C:\Inovance Control\InoProShop\CODESYS\Common\InoProShop.exe"
IDE_SHA = "e44173fe6f3a06718a4e48840777507852cc38ac4f5f0eb3dfb6d66f62bc1582"
PLUGIN_SHA = "85d9845cf404dd938824588c055371cd500a8da4cda4538d6b224191cd7ecd57"
ONLINE_SHA = "cec19656590a4b8e42556d1afa65397e1e3e46865ecf8a90d8be058c6366f841"
ROUTE = {"transport": "inopro_gateway", "port": 1217, "node": "0000"}


def validate_install(executable):
    executable = Path(executable).resolve()
    plugin = (
        executable.parent.parent
        / "PlugIns/5f1b495e-ddb5-4118-96f9-987784f0f277/1.9.1.6/ScriptDriverOnline.plugin.dll"
    )
    manager = (
        executable.parent.parent
        / "PlugIns/2049ae0d-d8cf-43f6-8fe0-94eefede32e9/1.9.1.6/InoOnlineManager.plugin.dll"
    )
    for path, expected in ((executable, IDE_SHA), (plugin, PLUGIN_SHA), (manager, ONLINE_SHA)):
        if not path.is_file() or sha256(path) != expected:
            raise ValueError("InoProShop 组件与已验证的 V1.9.1.6 不匹配")
    return executable


def connection_project(store):
    """复用已配置工程或本机已校验的 AM521 归档，禁止扫描用户目录。"""
    configured = Path(store.setting("inopro_gateway_template").strip())
    if configured.suffix.lower() == ".project" and configured.is_file():
        return str(configured)
    root = (store.root / "versions").resolve()
    for row in store.rows(
        "SELECT source_path,source_sha,plc_model FROM versions WHERE mock_only=0 AND plc_model IN ('AM521','') "
        "ORDER BY created_at DESC,id"
    ):
        path = (store.root / row["source_path"]).resolve()
        if path.is_relative_to(root) and path.suffix.lower() == ".project" and path.is_file():
            try:
                if sha256(path) != row["source_sha"]:
                    continue
                if row["plc_model"] == "AM521" or ProjectParser().extract_plc_model(path) == "AM521":
                    return str(path)
            except (ValueError, OSError):
                continue
    return ""


def check_cpe(ip):
    address = ipaddress.IPv4Address(ip)
    if (
        address.is_multicast
        or address.is_unspecified
        or address.is_loopback
        or str(address) == "255.255.255.255"
    ):
        raise ValueError("CPE 地址无效")


def run_gateway(root, executable, request, on_event, timeout=900):
    version_read = request.get("mode") == "read_version"
    if request.get("mode") not in ("upload", "read_version") or request.get("route") != ROUTE:
        raise ValueError("仅允许已验证网关通道的只读上载")
    check_cpe(request["ip"])
    if version_read and request.get("kind") != "version":
        raise ValueError("仅允许读取运行工程编号")
    if not version_read and request["kind"] not in ("current", "download", "online"):
        raise ValueError("网关通道不支持此读取类型")
    executable = validate_install(executable)
    template = Path(request.get("template", ""))
    if not template.is_file() or template.suffix.lower() != ".project":
        raise ValueError("本机没有可用的 AM521 连接工程，版本仓库中也未找到已校验的 AM521 归档")
    folder = Path(request["output"]).resolve()
    base = Path(root).resolve() / ("version-queries" if version_read else "program-backups")
    if not folder.is_relative_to(base):
        raise ValueError("上载目录越界")
    work = folder / "gateway"
    work.mkdir()
    source_hash = sha256(template)
    local_project = work / "connection.project"
    shutil.copyfile(template, local_project)
    if sha256(local_project) != source_hash:
        raise ValueError("连接模板副本校验失败")
    events = work / "events"
    events.mkdir()
    safe_request = {k: v for k, v in request.items() if k not in ("username", "password", "template")}
    safe_request.update(template=str(local_project), events=str(events))
    request_path = work / "request.json"
    request_path.write_text(json.dumps(safe_request, ensure_ascii=False), encoding="utf-8")
    env = os.environ.copy()
    env["PLC_MANAGER_GATEWAY_REQUEST"] = str(request_path)
    env["PLC_MANAGER_GATEWAY_EVENTS"] = str(events)
    env["PLC_MANAGER_USERNAME"] = request.get("username", "")
    env["PLC_MANAGER_PASSWORD"] = request.get("password", "")
    script = Path(__file__).parent / "vendor/gateway_bootstrap.py"
    # 厂商解析原始命令行；选项值必须保留双引号，不能依赖 list2cmdline 省略引号。
    command = f'"{executable}" --profile="InoProShop(V1.9.1.6)" --runscript="{script}"'
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    on_event({"type": "message", "message": "启动独立 InoProShop 只读进程，加载连接模板副本"})
    complete, error = False, ""
    start = time.monotonic()
    try:
        with (
            subprocess.Popen(
                command,
                env=env,
                cwd=work,
                startupinfo=startup,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as process,
        ):
            try:
                sequence = 0
                while True:
                    event_file = events / f"{sequence:06}.json"
                    if event_file.is_file():
                        data = json.loads(event_file.read_text(encoding="utf-8"))
                        sequence += 1
                        if data["type"] == "offline":
                            error = "设备未连接"
                        elif data["type"] == "complete":
                            complete = True
                        elif data["type"] == "error":
                            error = data["message"]
                        on_event(data)
                        continue
                    fatal = events / "fatal.json"
                    if fatal.is_file():
                        raise RuntimeError(json.loads(fatal.read_text(encoding="utf-8"))["message"])
                    if process.poll() is not None:
                        if event_file.is_file():
                            continue
                        break
                    if time.monotonic() - start > timeout:
                        raise TimeoutError("网关只读操作超时；请检查 CPE 连通性及本机 IDE 提示")
                    time.sleep(0.1)
                if process.returncode or error or not complete:
                    raise RuntimeError(error or "网关进程未完成读取")
            finally:
                # 仅终止本次创建的只读进程，不接触用户 IDE 或发布进程。
                if process.poll() is None:
                    process.kill()
                    process.wait()
    finally:
        for generated in work.glob("connection.project*"):
            generated.unlink(missing_ok=True)
    on_event({"type": "message", "message": "网关只读操作结束；连接模板原文件未修改"})


def build_project(root, executable, source, expected_sha, timeout=300):
    """只在新建的本地工作目录中执行离线构建，绝不复用上载或在线会话。"""
    executable = validate_install(executable)
    script = Path(__file__).parent / "vendor/offline_build.py"
    with tempfile.TemporaryDirectory(dir=root, prefix="offline-") as temp:
        work = Path(temp)
        copy = work / "build.project"
        report = work / "result.json"
        shutil.copyfile(source, copy)
        if sha256(copy) != expected_sha:
            raise ValueError("工程副本与归档 SHA256 不一致")
        env = dict(
            os.environ, PLC_OFFLINE_COPY=str(copy), PLC_OFFLINE_REPORT=str(report), PLC_OFFLINE_BUILD="1"
        )
        command = f'"{executable}" --profile="InoProShop(V1.9.1.6)" --runscript="{script}"'
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        try:
            process = subprocess.run(
                command,
                cwd=work,
                env=env,
                startupinfo=startup,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("离线构建超时，请检查厂商组件和库依赖") from exc
        if not report.is_file():
            raise RuntimeError("未收到 InoProShop 构建报告")
        result = json.loads(report.read_text("utf8"))
        check_build(result, process.returncode)
        return result


def check_build(report, code):
    counts = report.get("diagnostics", {})
    if code or report.get("error") or not report.get("opened") or "build_return" not in report:
        raise RuntimeError(report.get("error") or "厂商工程打开或构建未完成")
    if (
        not counts
        or set(counts) - {"Text", "Warning", "Information"}
        or sum(counts.values()) != sum(report.get("message_counts", []))
    ):
        raise RuntimeError(f"编译存在错误或结果无法确认：{counts}")


def query_plc_version(store, device, credentials, timeout):
    """仅接受本次已核对 AM521 身份、完整结束的网关工程编号回读。"""
    if device["model"] != "AM521":
        raise ValueError("只支持 AM521")
    parent = store.root / "version-queries"
    parent.mkdir(exist_ok=True)
    responses = []
    identified = False
    offline = False
    stage = "准备网关"

    def receive(data):
        nonlocal identified, offline, stage
        if data["type"] == "query_stage":
            stage = data["name"]
            with store.connect() as db:
                event(db, None, None, f"{device['code']} · 版本查询 · {stage}")
            return
        if data["type"] == "offline":
            offline = True
        if data["type"] == "identity":
            if (
                data.get("model") != "AM521-0808TP/TN"
                or data.get("cpe_ip") != device["ip"]
                or data.get("node") != "0000"
                or data.get("source") != "plc_GetTargetIdent"
            ):
                raise ValueError("PLC 身份或网关目标不匹配")
            identified = True
        elif data["type"] == "runtime_project":
            if not identified:
                raise ValueError("读取工程编号前未核对 PLC 身份")
            responses.append(data.get("name"))

    with tempfile.TemporaryDirectory(dir=parent) as work:
        request = {
            "mode": "read_version",
            "kind": "version",
            "route": ROUTE,
            "ip": device["ip"],
            "template": connection_project(store),
            "output": work,
            "username": credentials.get("username", ""),
            "password": credentials.get("password", ""),
        }
        try:
            run_gateway(
                store.root, store.setting("inopro_ide_path", DEFAULT_IDE), request, receive, timeout=timeout
            )
        except (RuntimeError, TimeoutError, ValueError, OSError) as exc:
            if offline:
                raise ConnectionError("网关连接：设备未连接") from exc
            if isinstance(exc, TimeoutError):
                raise TimeoutError(f"{stage}：{exc}") from exc
            raise RuntimeError(f"{stage}：{exc}") from exc
    if len(responses) != 1 or not isinstance(responses[0], str):
        raise ValueError("未收到唯一的运行工程名")
    return project_number(responses[0])


def project_number(name):
    # 中文说明可能被厂商错误解码，仅保留截至日期右括号的编号。
    match = re.match(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}\[\d{8}\]", name.strip(), re.ASCII)
    if not match:
        raise ValueError("运行工程名缺少可识别的工程编号（应包含 [年月日] 八位日期）")
    return match.group()


class VersionHost:
    """复用厂商消息循环，每次查询新建设备连接，不缓存版本。"""

    def __init__(self):
        self.process = self.folder = self.executable = None

    def close(self):
        process, self.process = self.process, None
        try:
            if process is not None:
                try:
                    process.stdin.close()
                except OSError:
                    pass
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    # 仅限本对象启动的只读子进程。
                    process.kill()
                    process.wait()
        finally:
            if self.folder:
                self.folder.cleanup()
                self.folder = None

    def _start(self, executable):
        self.close()
        exe = validate_install(executable)
        self.executable = executable
        self.folder = tempfile.TemporaryDirectory(prefix="PLCManager-version-", ignore_cleanup_errors=True)
        script = Path(__file__).parent / "vendor/version_host.py"
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        self.process = subprocess.Popen(
            f'"{exe}" --profile="InoProShop(V1.9.1.6)" --runscript="{script}"',
            cwd=self.folder.name,
            env=dict(os.environ, PLC_MANAGER_RESULTS=self.folder.name),
            startupinfo=startup,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def read(self, store, device, credentials, timeout):
        if credentials.get("username") or credentials.get("password"):
            # 带凭据的连接保持单次隔离，常驻进程不接收密码。
            self.close()
            return query_plc_version(store, device, credentials, timeout)
        ip = device["ip"]
        if device["model"] != "AM521":
            raise ValueError("只支持 AM521")
        check_cpe(ip)
        executable = store.setting("inopro_ide_path", DEFAULT_IDE)
        deadline = time.monotonic() + timeout
        key = uuid.uuid4().hex
        try:
            if not self.process or self.process.poll() is not None or self.executable != executable:
                self._start(executable)
            folder = Path(self.folder.name)
            response = folder / (key + ".json")
            self.process.stdin.write(f"{key} {ip}\n".encode("ascii"))
            self.process.stdin.flush()
            while not response.is_file():
                if time.monotonic() >= deadline:
                    raise TimeoutError("读取运行工程编号超时")
                if self.process.poll() is not None:
                    fatal = folder / "fatal.txt"
                    if fatal.is_file():
                        raise RuntimeError(fatal.read_text("utf-8-sig"))
                    raise RuntimeError("版本读取进程提前结束")
                time.sleep(0.05)
            result = json.loads(response.read_text("utf-8-sig"))
            response.unlink()
            if result.get("key") != key or result.get("ip") != ip:
                raise ValueError("版本响应与本次查询目标不符")
            if "error" in result:
                raise RuntimeError(result["error"])
            name = result["name"]
        except Exception:
            self.close()
            raise
        return project_number(name)
