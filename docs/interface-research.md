# InoProShop 离线接口研究

日期：2026-12-11。结论：**发现官方 GUI 用户程序管理能力与本机脚本组件；尚未验证自动下载接口，生产适配器保持禁用。**

## 本机证据

只读探测报告：[installation-probe.json](evidence/installation-probe.json)。报告保存文件大小、SHA256、静态文件版本和未验证的字符串线索。

| 项目 | 本机观察 | 能说明什么 |
| --- | --- | --- |
| InoProShop.exe | 1.9.1.6 | 安装的软件版本与需求一致 |
| InoProShopTool.exe | 1.3.130.5 | Tool 有独立版本号，不能将 IDE 版本号代入 |
| ScriptEngine.dll | 3.5.11.1 | 存在脚本引擎组件，未证明下载 API 可用 |
| ScriptDriverOnline.plugin.dll | 同时存在 3.5.11.0 和汇川 1.9.1.6 路径 | 不能根据标准组件名称推断实际加载版本与厂商行为 |
| InoProShop(V1.9.1.6).profile | 已发现 | 存在对应配置文件；未启动 IDE 加载验证 |
| Application.userprg | 用户未提供实际包 | 仅支持文件归档与 SHA256，不解析未验证的包格式 |

没有运行厂商 EXE，没有调用 `--help` 等未经验证的命令参数，没有加载厂商 DLL、扫描网络、登录 PLC 或写入程序。

## 方案一：官方 InoProShop Tool

一手来源：本机 `C:\Inovance Control\InoProShop\InoProShopTool\zh-CHS\Tool Manual.pdf`，共 13 页；第 6～7 页的“2.3 用户程序管理”。

手册描述 GUI 可选择用户程序包、显示包的 PLC 类型 / Runtime / 工程 / 应用信息，并执行用户程序下载。还描述了 PLC 备份信息查询、备份上载、本地备份下载和备份还原。

须区分：

- **包元数据**与**实际运行版本**不同。选择文件后显示的工程信息不能作为 PLC 正在运行该程序的证据。
- **用户程序备份**与**每车参数备份**不同。当前证据没有给出独立参数区、Retain / Persistent、校准文件的完整保留契约。
- **GUI 功能存在**不代表有公开 CLI。对该手册的全文文本检索未找到命令行用法；静态 EXE 线索也不能证明没有其他厂商 API。

下一步需要厂商提供适配当前 Tool 版本的正式 CLI / SDK 文档、返回码、超时语义、下载完成判据、认证方式和 AM521 / AM522 兼容说明。不能拼接猜测的参数执行升级。

## 方案二：InoProShop 内置 IronPython

参考：[LIMIT-LMT/InoProShop_LIMIT_MCP](https://github.com/LIMIT-LMT/InoProShop_LIMIT_MCP)。该第三方项目声明针对 V1.9.1.6 / SP11，提供工程编辑、编译和 API 探查工具；它的 README 没有建立本项目所需的 AM521 / AM522 批量在线发布与独立参数保护验证链。

本项目没有安装或执行第三方 MCP 服务。只准备了 `scripts/probe_ironpython.py`，兼容 IronPython 2 风格语法，枚举已注入 `projects/system/online` 等对象的名称和成员名，不调用其方法。
普通 CPython 下的单元测试仅验证“不会调用 login/download”，**不代表已经在 InoProShop IronPython 中通过测试**。

在经确认不会连接现场网络的离线 IDE 环境中，工程师可设置 `PLC_MANAGER_PROBE_OUTPUT` 为明确的报告路径，再通过实际版本支持的脚本入口运行。当前没有编造命令行启动方式。

## 可重复的离线安装探测

```powershell
.\.venv\Scripts\python.exe scripts\probe_installation.py `
  --install-root 'C:\Inovance Control\InoProShop' `
  --output .\docs\evidence\installation-probe.json
```

可以添加 `--package <Application.userprg路径>`，只读取大小与 SHA256，不解包或调用升级程序。`pefile` 为可选静态 PE 版本解析依赖，当前开发环境由 PyInstaller 依赖提供。

## 真实适配器实现前的验证门槛

必须有明确授权的隔离测试 PLC，并逐型号记录以下结果：

1. 身份：IP、型号、固件、序列号和工程期望匹配，防止错车发布。
2. 运行版本：确认真实设备的程序身份字段、读取方法及可与归档产物建立的对应关系。
3. 参数：确定每车独立参数的位置、类型、版本和读写协议；备份、重启、下载、回滚后逐项比对。
4. 下载：确认开始 / 进行中 / 完成 / 失败的确切返回；网络断开、超时和进程崩溃后能够查明是否仍在下载。
5. 恢复：未知状态保持隔离，人工核实后再继续；不自动重试写入，不强杀下载进程。
6. 回滚：验证包兼容、备份恢复、参数迁移与实际运行版本回读，而不只是界面显示成功。

在这些证据齐备前，`ProductionAdapter` 在构造时抛出异常，UI 无生产切换开关。当前应用可以管理真实文件和台账，但发布仅修改本地模拟数据库。
