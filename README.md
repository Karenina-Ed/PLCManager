# PLC Manager

面向 AM521 的独立 Windows 桌面应用。

已实现可运行的六页桌面 UI、设备台账、Excel 导入、Git 工程归档、分型号产物、SQLite 持久化与独立进程模拟发布。
**发布和版本回读仍使用模拟环境；程序备份增加独立的真实只读上载入口。真实下载、恢复、启停与参数写入保持禁用。**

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
3. 归档工程及 AM521 构建产物。软件不会编译工程。已删除 AM522 新增、导入、构建产物和发布支持；旧数据库中的历史记录保留，不自动转换型号。
4. 选择车辆和目标版本，预览计划，核对型号、SHA256、操作人，再明确确认模拟发布。
5. 模拟版本回读访问独立的 `mock_runtime`，不会把目标版本或台账值冒充回读结果。新设备初始状态为“未查询”。
6. 故障通过设备编辑中的“模拟连接 / 故障注入”设置。失败后该车保持维护隔离，后续任务自动暂停。排查后继续其他等待任务，或取消等待任务，再对所选失败任务发起带原因的人工重试。
7. 回滚只允许到该设备曾成功发布过的归档版本，必须填写操作人和原因。失败重试 / 回滚均创建新批次，保留旧记录。
8. 参数故障演练后，在设备管理选择车辆，到系统设置执行“模拟参数恢复”，再“核实隔离”。真实参数读写尚未实现。

添加 / 编辑设备仅在校验与数据库保存均成功后关闭窗口。必填项缺失、IP / JSON 格式错误、重复编号 / IP 或数据库保存失败时，只显示错误提示，保留全部已填内容，直接修改后再次确认即可；取消仍放弃本次输入。

### 按 IP 批量添加设备

在 **设备管理 → 按 IP 批量添加** 打开专用界面：

- **连续 IP 范围**：输入起始和结束地址（包含两端），例如 `192.168.1.101` 到 `192.168.1.220`，生成 120 台设备。
- **粘贴 IP 列表**：支持换行、空格、中英文逗号或分号分隔，保留输入顺序，不自动扫描网络。
- 仅支持 AM521，可统一选择项目和车间；编号可设前缀、起始数字、最小位数，也可按 IP 最后一段生成。
- 点击“生成预览 / 检查冲突”，逐行查看编号、IP、分组及冲突原因。重复 IP、重复编号或已存在设备均阻止整批提交，不覆盖已有数据。
- 修改输入后必须重新预览；保存时再次核对冲突。设备台账和模拟运行记录在一个事务中创建，任一步失败整批回滚。

单次最多 1000 台。新增设备状态为“未查询”，独立参数初始为 `{}`，需要后续逐车配置；按 IP 末段编号时，跨网段相同末段会提示编号冲突，可切换为递增编号。

### 上载 PLC 程序备份

1. 在 **设备管理** 选择一台 AM521，点击 **上载程序备份**。
2. 默认使用模拟上载；真实操作需选择 **真实 PLC 只读上载**，核对目标 IP 并勾选确认。输入操作人，选择下载时备份、在线修改备份或已有手动备份。
3. 真实上载需要本机安装匹配的 InoProShopTool 1.3.130.5 及 .NET Framework。安装目录可在上载对话框中选择；组件 SHA256 不匹配则拒绝连接。
4. PLC 需要认证时填写用户名及密码；密码仅通过标准输入传递给本次工作进程，不存入 SQLite、命令行或日志。留空时不会尝试默认账号。
5. 在 **版本仓库 → 程序上载备份** 查看状态和持久化日志，完成后可 **校验并导出备份**。

上载任务在独立工作进程执行，文件接收后核对 PLC 返回的 CRC32，再生成 SHA256 清单和本地 ZIP。原始文件以编号保存，PLC 返回的文件名仅作为清单元数据，避免路径越界。归档位于 `program-backups/<UUID>/program.plcbackup.zip`，与可发布版本仓库分开；模拟备份显式标记，不能用于 PLC。

**已有备份不保证等于当前运行程序，也不保证包含可编辑源代码或最新保持参数。** `.plcbackup.zip` 是 PLC Manager 保存格式，不是 `Application.userprg`，也不是已验证可供厂商工具恢复的包。没有已有备份、校验失败或连接中断均记录失败，不生成可导出的成功记录；不自动重试，不创建 PLC 侧新备份，不改变车辆维护状态。

当前分发包的 Tool 通道需要直达 PLC 的 TCP **10855**。现场截图中的 `10.10.70.144` 为 CPE 地址，IDE 配置通过该地址的 `1217` 端口访问 `192.168.1.88 / AM521-0808TP/TN`。初始 10855 检查均超时。随后按截图使用 **正常 IDE 进程 + 网关 814 + 节点 0000**，已成功建立真实设备连接并读取目录，看到 `Application_bak_download`、`Application_bak_online` 和 `PlcLogic`。此脚本网关通道尚未接入已生成的 Windows 分发包，程序文件上载尚未验收；不能将之前的连接失败全部归因于 CPE 网络不通。详见 `docs/evidence/screenshot-directory-final-result.json`。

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
- `backups.py` / `vendor/ReadOnlyBridge.cs`：只读上载、CRC32/SHA256 校验、归档及导出。
- `scripts/`：只读探测、界面截图、Windows 打包。
- `tests/`：数据、业务、状态机、进程与 Qt 测试。

## 验证

本次上载功能及 AM521 收敛：**89 项测试全部通过**（51.38 秒），`ruff check` 和 `git diff --check` 通过。涵盖独立进程模拟上载、CRC32/长度校验、归档 SHA256、导出篡改检测、认证信息不落日志、异常恢复、界面确认、旧数据库迁移与原有发布回归。真实 PLC 上载仍未通过，不能用模拟测试替代现场验收。
随后增加导出过程中源文件被改变的防护，并保证旧型号查询不改变历史状态；上载和工作进程 **36 项回归测试通过**（46.98 秒）。
最终冻结 EXE 验收通过：六页 GUI、AM521 单型号选择、表单输入保留、三台模拟发布，以及模拟上载/归档校验。验收报告为 `docs/evidence/distribution-check.json`，该验收未连接 PLC。

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.\.venv\Scripts\pytest.exe -q
.\.venv\Scripts\ruff.exe check src tests scripts
.\.venv\Scripts\python.exe scripts\capture_ui.py
```

2026-12-11 增加按 IP 批量添加后：**61 项测试通过**（84.23 秒，本次新增 23 项）。包含批量录入 120 台、IP 列表解析、编号与地址冲突、提交前再次校验、数据库失败整批回滚，以及原有发布、参数保护和 Qt 交互回归。
随后修复设备表单报错丢失输入：新增 9 项测试，与现有 UI / 批量添加测试合计 **38 项通过**（8.73 秒），覆盖真实错误弹窗、输入保留、修改重试、重复提交保护和编辑保存。
此前冻结 EXE 已通过六页 Windows GUI 启动与三台模拟发布验收。机器可读结果位于 `docs/evidence/`。
已验证的开发及打包依赖版本记录在 `requirements-dev.lock`；可用 `pip install -r requirements-dev.lock` 后再 `pip install -e . --no-deps` 重建环境。
截图输出到 `docs/screenshots/`。离线探测结果与后续验证条件见 `docs/interface-research.md`。

## Windows 分发

```powershell
.\scripts\build.ps1
```

旧版正在运行时，可使用 `.\scripts\build.ps1 -OutputDir dist\upload-am521` 生成独立分发目录。上载功能版输出到 `dist/upload-am521/PLCManager/PLCManager.exe`，保留批量 IP 添加、现代下拉框和表单错误后保留输入；关闭旧窗口后再打开新版，可继续使用相同的默认数据目录。

新版本将数据库结构升级到版本 2，并保留历史数据。旧程序不支持升级后的数据库；需要保留回退能力时，应在首次打开新版前备份数据目录。

输出 `dist/PLCManager/PLCManager.exe` 和 `dist/PLCManager-0.1.0-windows-x64.zip`。
完整解压 ZIP 后可直接启动 EXE，也可运行 `Install.ps1` 安装到当前用户目录并创建桌面快捷方式。
不要求目标机器安装 Python；版本归档依赖 Git for Windows，真实上载还依赖匹配的本机 InoProShopTool 和 .NET Framework。当前包未签名，不含自动升级或 MSI 安装器。
安装脚本不覆盖既有安装；程序数据与安装目录分离。备份时先结束发布并关闭程序，完整复制数据目录（含 SQLite 和版本仓库）。

## 阶段记录

1. 环境初始化完成：Git 2.53.0；隔离 Python 3.12.16；PySide6、pytest、PyInstaller 已安装。
2. 六页桌面 UI 已实现，页面导航、搜索筛选、选择保持及计划确认测试通过；中文截图与原生 Windows 窗口检查完成。
3. SQLite 持久化已完成，重开数据库、唯一约束、外键与事务导入测试通过。
4. 设备及版本仓库已实现，工程 / 分型号产物归档、Git 提交、SHA256 篡改检测测试通过。
5. 模拟发布状态机已完成，逐阶段故障、参数变化、暂停继续、重试、回滚及失联恢复测试通过。
6. 只读安装探测已执行并保存证据；本机 Tool 手册已离线读取。IronPython 名称枚举脚本已在本机 InoProShop 无界面进程执行成功，报告见 `docs/evidence/ironpython-runtime.json`。
7. 真实发布适配器未实现，保持禁用。新增独立只读上载适配器，已核对本机 Tool 调用链；现场成功验证受当前 CPE 连接方式限制，不能声称已读到程序。
8. Windows 构建支持独立输出目录；最终 EXE 的界面、模拟发布和模拟上载验收通过。ZIP 封装改用 Python，避免 PowerShell 压缩器的独占读取冲突。未实施干净虚拟机安装或代码签名，现场程序上载尚未成功。

## 界面预览

下拉框采用统一圆角边框、细线箭头和浅蓝选中态，支持悬停、焦点、展开与禁用状态。SVG 箭头随 Python 包及 Windows 分发包一起安装。此次样式更新通过 29 项现有 UI / 批量添加回归测试。

![按 IP 批量添加设备](docs/screenshots/batch-add-devices.png)

![设备管理](docs/screenshots/devices.png)

![模拟批量发布](docs/screenshots/publish.png)

![上载程序备份](docs/screenshots/upload-dialog.png)

![上载记录与导出](docs/screenshots/upload-history.png)
