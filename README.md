# PLC Manager

面向 AM521 / AM522 的独立 Windows 桌面应用。与 FLS3 无依赖。

已实现可运行的六页桌面 UI、设备台账、Excel 导入、Git 工程归档、分型号产物、SQLite 持久化与独立进程模拟发布。
**当前只支持模拟环境。生产适配器拒绝所有操作；模拟在线与版本回读不代表真实 PLC 状态。**

## 快速启动

使用 Python 3.12 和已加入 PATH 的 Git for Windows：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m plc_manager
```

本机已在 `.venv` 创建 Python 3.12.16 环境，直接执行最后一条命令即可。
默认数据目录为 `%LOCALAPPDATA%\PLCManager\mock`。测试、演示与日常数据可分别指定：

```powershell
.\.venv\Scripts\python.exe -m plc_manager --data-dir .\data\demo --demo
```

`--demo` 仅用于空库，创建 120 台模拟车辆和 2 个示例版本。示例 `.userprg` 是明确标记的模拟文本，不能用于实际 PLC。

## 使用流程

1. 在设备管理添加设备，或下载 Excel 模板后导入。支持搜索、项目 / 车间 / 型号 / 状态筛选、多选和列排序。
2. Excel 表头必须为：`设备编号、IP地址、PLC型号、项目、车间、独立参数JSON`。仅支持 `.xlsx`；重复编号 / IP 或任一行错误均整批回滚，不覆盖已有设备。
3. 归档工程及各型号独立构建产物。AM521 / AM522 可只提供一种，混合发布时必须覆盖所有选中型号。软件不会编译工程，也不会将一个型号的产物自动用于另一型号。
4. 选择车辆和目标版本，预览计划，核对型号、SHA256、操作人，再明确确认模拟发布。
5. 模拟版本回读访问独立的 `mock_runtime`，不会把目标版本或台账值冒充回读结果。新设备初始状态为“未查询”。
6. 故障通过设备编辑中的“模拟连接 / 故障注入”设置。失败后该车保持维护隔离，后续任务自动暂停。排查后继续其他等待任务，或取消等待任务，再对所选失败任务发起带原因的人工重试。
7. 回滚只允许到该设备曾成功发布过的归档版本，必须填写操作人和原因。失败重试 / 回滚均创建新批次，保留旧记录。
8. 参数故障演练后，在设备管理选择车辆，到系统设置执行“模拟参数恢复”，再“核实隔离”。真实参数读写尚未实现。

## 状态与安全边界

任务状态：`waiting → preflight → backing_up → downloading → verifying → succeeded`。
任一执行步骤异常进入 `failed`，设备隔离不解除。暂停只阻止领取后续任务，不终止当前下载。
独立进程失联后，未结束任务标记 `unknown`，保留隔离且禁止直接重试、发布和回滚，必须先核实。
工作进程使用操作系统文件锁互斥；同一数据目录只允许一个桌面窗口。工作期间关闭窗口会被阻止。

每车独立参数在计划时冻结，下载前验证基线并保存备份及 SHA256，下载后再次核对；只有版本和参数都匹配才原子更新成功状态与解除隔离。
这是模拟保护链路，不能证明真实 PLC 的 Retain / Persistent / 文件参数在下载后会保留。
维护隔离是本软件的持久化管理状态，**不联动 FLS3、不等同于实际车辆安全停机或物理隔离**。

工程与产物存入 `versions/<UUID>/`，每个版本一个独立 Git 仓库，数据库保留提交 ID 与哈希。
归档名称唯一、界面不提供修改与删除；SHA256 可发现内容变化，但不是数字签名或防管理员篡改机制。
兼容型号来自人工归档声明，未解析厂商包格式、签名或硬件兼容字段。

## 项目结构

- `src/plc_manager/ui/`：PySide6 页面、对话框、浅色主题。
- `service.py`：设备、Excel、版本、计划、重试与回滚业务约束。
- `storage.py`：SQLite WAL、事务、外键、参数备份与审计日志。
- `worker.py`：独立工作进程、状态机、暂停、重启恢复。
- `adapters.py`：MockAdapter 与硬禁用的 ProductionAdapter。
- `scripts/`：只读探测、界面截图、Windows 打包。
- `tests/`：数据、业务、状态机、进程与 Qt 测试。

## 验证

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.\.venv\Scripts\pytest.exe -q
.\.venv\Scripts\ruff.exe check src tests scripts
.\.venv\Scripts\python.exe scripts\capture_ui.py
```

2026-12-11 最终回归：**38 项测试通过**（79.59 秒）。包含 120 台混合型号批次、独立参数逐车一致性、下载中暂停、进程退出竞态、启动失败恢复、离线探测和 Qt 响应性。
冻结 EXE 已通过六页 Windows GUI 启动与三台混合型号模拟发布验收。机器可读结果位于 `docs/evidence/`。
已验证的开发及打包依赖版本记录在 `requirements-dev.lock`；可用 `pip install -r requirements-dev.lock` 后再 `pip install -e . --no-deps` 重建环境。
截图输出到 `docs/screenshots/`。离线探测结果与后续验证条件见 `docs/interface-research.md`。

## Windows 分发

```powershell
.\scripts\build.ps1
```

输出 `dist/PLCManager/PLCManager.exe` 和 `dist/PLCManager-0.1.0-windows-x64.zip`。
完整解压 ZIP 后可直接启动 EXE，也可运行 `Install.ps1` 安装到当前用户目录并创建桌面快捷方式。
不要求目标机器安装 Python；版本归档仍依赖 Git for Windows。当前包未签名，不含自动升级或 MSI 安装器。
安装脚本不覆盖既有安装；程序数据与安装目录分离。备份时先结束发布并关闭程序，完整复制数据目录（含 SQLite 和版本仓库）。

## 阶段记录

1. 环境初始化完成：Git 2.53.0；隔离 Python 3.12.16；PySide6、pytest、PyInstaller 已安装。
2. 六页桌面 UI 已实现，页面导航、搜索筛选、选择保持及计划确认测试通过；中文截图与原生 Windows 窗口检查完成。
3. SQLite 持久化已完成，重开数据库、唯一约束、外键与事务导入测试通过。
4. 设备及版本仓库已实现，工程 / 分型号产物归档、Git 提交、SHA256 篡改检测测试通过。
5. 模拟发布状态机已完成，逐阶段故障、参数变化、暂停继续、重试、回滚及失联恢复测试通过。
6. 只读安装探测已执行并保存证据；本机 Tool 手册已离线读取。IronPython 名称枚举脚本已编写并通过无副作用测试，尚未在 IDE 内执行。
7. 真实适配器未实现：缺少经过验证的官方自动化接口、独立参数协议与授权测试 PLC；当前硬性拒绝生产操作。
8. 最终 38 项测试通过；Windows EXE、ZIP 及当前用户安装脚本已生成，冻结 GUI 与模拟工作进程验收通过。未实施真实 PLC 测试、干净虚拟机安装或代码签名。

## 界面预览

![设备管理](docs/screenshots/devices.png)

![模拟批量发布](docs/screenshots/publish.png)
