# InoProShop 离线接口研究

## 2026-12-16 网关接口复用

普通刷新使用本机已校验的 ScriptDriverOnline.plugin 和 InoOnlineManager.plugin，在后台运行环境中按网关名和节点地址调用 CreateOnlineDevice。通过 GetTargetIdent 校验 AM521，再读取工程名并复核状态。查询完成即断开设备，复用进程，不保留 PLC 连接。进程只从父进程标准输入接收本次请求编号与 IPv4 地址，不监听网络端口。按请求编号和 IP 核对响应。账号认证仍走原有单次进程。

本机 --noUI 调用在 OnlineDevice.Connect 的 WaitOne 中访问消息循环时出现空引用，当前依赖完整的厂商后台运行环境。窗口查询任务在 OHT813 单机实测，同一进程的两次查询耗时 11.47 秒和 0.97 秒，成功时间分别为北京时间 09:50:22 和 09:50:23。两次均保存 FTOHT-C-V1.00-MLCR-[20261209]。未进行跨设备现场验证。

## 2026-12-16 生效规则：以实机工程编号为当前版本

09:33:35（北京时间）对 OHT813 只读刷新成功。忽略原桌面工程配置，自动使用版本仓库 AM521 工程副本，通过 CPE 网关确认设备身份，连续两次读取 ReadApplicationList2 的 Application.ProjectName 并复核运行标识与状态。当前版本和工程编号均已登记为 FTOHT-C-V1.00-MLCR-[20261209]，查询错误已清除。此流程不编译本地工程，不调用应用登录或变量监控。后文涉及在线变量的内容为早期方案记录。

## 2026-12-16 OHT813 实机读取与自动选择连接工程（历史）

刷新和上载不再要求从界面选工程。已有设置指向有效文件时沿用，否则按时间从新到旧核对版本仓库非模拟工程，检查路径、归档 SHA256 和 AM521 型号。旧归档型号缺失时由 ProjectParser 重新识别。未内置用户工程。空白工程调用设备树 add 被本机 IDE 拒绝，提示须通过硬件组态添加设备，因而纯空仓库且无旧配置时仍无法直连。

实机单台只读验证时，忽略已有桌面路径，仓库自动选中的工程副本可连接并完成身份核对。ReadApplicationList2 返回的应用工程编号为 FTOHT-C-V1.00-MLCR-[20261209]，版本字段为空。应用运行标识前后稳定。工程编号仅供排查，单独保存在 runtime_project，变更设备身份时清除，不进入版本判定。当前程序镜像内存在多个候选字符串，不可直接登记。

实机监控 GVL_系统.PLC版本 在 1630 ms 首次返回 Bad，直到 10 秒仍未就绪，应用状态 run。另行使用本机 OPC DA 查证符号存在，但服务对读取请求返回 C0040007，未取得有效质量的值。诊断后已恢复并校验 OPC 原配置。未将临时改变 OPC 配置的诊断逻辑加入应用。未操作程序下载、变量写入或 PLC 启停。

## 2026-12-16 版本变量监控返回 Bad

登录和本地表达式解析通过后，仍可能无法取得在线值。首次遇到 Bad 时继续处理同一监控引用的消息，沿用原有 10 秒总时限，不重新登录或重复订阅。只有 Good 可以进入回读。超时提示包括变量名、首次出现 Bad 的时间、最终状态、应用状态和厂商消息。若持续失败，请核对工程是否与运行程序对应、同一变量在 InoProShop 中能否正常监控。离线测试覆盖状态恢复与持续失败，尚未验证现场原因。

## 2026-12-16 修正版本监控初始化时序

现场反馈中的“未登录”与本机厂商资源 OnlineVarRef_StateNotLoggedIn 一致。旧版本在应用登录之前就调用 GetOnlineVarRef，厂商脚本会按表达式缓存该引用。当时没有分阶段日志，无法仅凭错误文本确认唯一根因。

新版仅在本地工程副本上准备编译信息。连接网关并核对设备后建立应用会话，确认登录及应用状态后才首次创建 GVL_系统.PLC版本 引用。启用监控后处理厂商消息循环，只有状态为 Good 才调用 read_value。应用就绪和监控就绪各最多等待 10 秒。NotLoggedIn 在应用仍登录时允许短暂等待，应用断开、无效引用、拒绝访问或超时均停止读取，不发起自动重登。读取后释放监控并退出本次会话。

阶段写入 SQLite events，设备 query_error 保留失败阶段和错误详情。查看设备页失败提示可区分网关连接、设备身份、应用登录、等待应用就绪、变量解析、等待监控、回读和复核。失败保留此前的实机历史值，不能据“未登录”断定密码错误。

已在本机 V1.9.1.6 工程副本验证登录前的保护，未连接 PLC。修复后实机读取及对照 IDE 的验收仍待完成。

## 2026-12-15 刷新版本接入

设备页“刷新版本”及工作进程 --query 均进入 refresh_versions，使用已确认的设备编号、CPE IP 和型号快照，读取前后核对身份。只读网关校验本机组件、根设备、网关路由、远端型号及读取前后的应用状态。模拟查询函数只用于开发测试。上载模式与刷新版本相互独立。

**离线已验证**。普通 build 后厂商 GetVarReference 在样本上报告“未发现应用程序”。调用工程对象的本地文件重载 create_boot_application(本机临时路径, True, False) 后，生成的 XML 明确列出 GVL_系统 下的 PLC版本，类型 T_STRING。当时的 prepare_version_reader 已在同一份工程副本解析到 String，找到 Boolean Login(Boolean)，此时 is_logged_in 为 False。临时文件只用于本机编译上下文。没有把编译结果或字符串表中的值当作在线版本。

**在线部分待验收**。本机 ScriptDriverOnline 的 login 会调用批量下载命令，禁用在线更改也无法据此保证只读。实现避开该入口及无参 Login，仅在已校验版本中绑定厂商 OnlineApplication 的布尔重载，读取固定表达式后退出会话。该路径使用厂商私有接口，升级后须重新核对。尚未实测设备登录、凭据、现场符号匹配、实际 IEC 字面量编码、退出及不同工程版本行为。当前仅接受单引号包围的简单 STRING，不支持 IEC 转义。先在获授权的隔离 PLC 上对照 IDE，不可据本地测试认定现场验收通过。

## 2026-12-15 早期离线研究记录

本次仅做本地工程副本测试。既有 CPE 文件上载证据不代表已读到版本变量。设备版本禁止从镜像指纹、文件名、计划或发布记录生成。v4 起镜像标识仅用于备份校验和展示。

### 工程解析

样本 SHA256 为 `c5ab41a3183b4894e86212e4236ed4bede46f9b56e07d4ba0ac35fcca97a03d0`，大小 2,554,313 字节。共享字符串表以变长整数记录数量，随后按编号读取 UTF-8 字节长度与内容。样本有效记录 13,851 条，后面仍有尾部字节，不对尾部做全文正则匹配。架构表仅检查存在且非空。解析器可列出包内 XML 的变量名和按条目哈希比较差异，不修改私有对象。

样本文件名含 `FTOHT-C-V1.00-MLCR-[20261208]`，工程字符串表有 `PLC版本 : STRING;` 和唯一赋值 `FTOHT-CA-V1.00-JRDZ-[20261119]`，型号静态标识为 AM521。已验证触发差异提示。字符串表不提供完整控制流，无从仅靠它证明赋值在目标设备上生效。多值、动态赋值、型号不明确或不兼容禁止直接发布。

### 离线构建与接口证据

本机 V1.9.1.6 使用 --noUI 打开样本时出现空引用错误。沿用网关的隐藏独立进程方式，使用带引号的 profile 和 runscript 参数，在临时目录打开工程副本并调用 active_application.build()。返回 None，不能作为成功判据。按 get_message_objects 的 severity 统计，56 条消息中 Text 3 条、Warning 53 条，无 Error。再次通过 gateway.build_project 复测计数一致。[离线报告](evidence/offline-build.json) 保留方法签名和诊断数量。未验证生成下载包，也未核实警告内容。

本机组件的 IScriptOnlineApplication 包含 read_value(String)、read_values、login、get_application_state、get_operation_state 等签名。未创建在线应用，未登录，未向设备发起读写。尚不清楚无下载登录方式、在线表达式完整路径、STRING 引号和编码、在线权限及版本不同情况下的行为。source_download 这一名称不足以证明它可执行应用程序下载。禁止以方法存在或 build 返回作为下载完成依据。

下一次验证应使用获得授权的隔离 AM521 及明确的工程副本，先确认只读登录无程序变更，逐项对照 IDE 的在线值、运行状态及设备身份。真实下载还需核实维护状态、厂商完成判据、重连、版本回读、网络配置、驱动、机械标定和持久化数据。禁止将未知结果自动重试或强杀下载进程。

## 2026-12-11 历史研究记录

以下为当时的探测与上载试验，旧版“登记版本”指登记镜像标识，已由 v4 取消。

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

初始离线探测未运行厂商 EXE 或连接网络。后续上载开发增加了本机组件加载、无界面脚本执行和用户授权目标的只读连接检查；范围及结果见下文。未登录 PLC、下载、启停、恢复或写入参数。

## 方案一：官方 InoProShop Tool

一手来源：本机 `C:\Inovance Control\InoProShop\InoProShopTool\zh-CHS\Tool Manual.pdf`，共 13 页；第 6～7 页的“2.3 用户程序管理”。

手册描述 GUI 可选择用户程序包、显示包的 PLC 类型 / Runtime / 工程 / 应用信息，并执行用户程序下载。还描述了 PLC 备份信息查询、备份上载、本地备份下载和备份还原。

须区分：

- **包元数据**与**实际运行版本**不同。选择文件后显示的工程信息不能作为 PLC 正在运行该程序的证据。
- **用户程序备份**与**每车参数备份**不同。当前证据没有给出独立参数区、Retain / Persistent、校准文件的完整保留契约。
- **GUI 功能存在**不代表有公开 CLI。对该手册的全文文本检索未找到命令行用法；静态 EXE 线索也不能证明没有其他厂商 API。

真实下载仍需要厂商提供当前 Tool 版本的正式 CLI / SDK 文档、返回码、超时语义、下载完成判据、认证方式和 AM521 兼容说明。不能拼接猜测的参数执行升级。

## 方案二：InoProShop 内置 IronPython

参考：[LIMIT-LMT/InoProShop_LIMIT_MCP](https://github.com/LIMIT-LMT/InoProShop_LIMIT_MCP)。该第三方项目声明针对 V1.9.1.6 / SP11，提供工程编辑、编译和 API 探查工具；它的 README 没有建立本项目所需的 AM521 批量在线发布与独立参数保护验证链。

本项目没有安装或执行第三方 MCP 服务。只准备了 `scripts/probe_ironpython.py`，兼容 IronPython 2 风格语法，枚举已注入 `projects/system/online` 等对象的名称和成员名，不调用其方法。
普通 CPython 下的单元测试只验证“不会调用 login/download”。本次已进一步在本机 InoProShop 无界面进程执行该名称枚举脚本，报告见 [ironpython-runtime.json](evidence/ironpython-runtime.json)；这仍不代表在线上载或下载通过。

本机已验证的离线入口为 `InoProShop.exe --noUI --profile="InoProShop(V1.9.1.6)" --runscript="脚本绝对路径"`。先设置 `PLC_MANAGER_PROBE_OUTPUT` 为报告完整路径，再执行项目中的 `scripts/probe_ironpython.py`；该脚本不打开工程、不登录设备、不调用在线方法。

## 本次上载实现与现场验证

### Tool 直连通道

对本机已安装的 Tool 1.3.130.5 和 Communication.dll 1.2.80.0 进行静态调用链核对，发现厂商 GUI 的备份上载依次使用：

- `SetCommConfig(TCPCommConfig)`：单目标 TCP 10855；不广播扫描。
- `GetDeviceInfo`：读取型号与协议版本，拒绝非 AM521/AM521-*。
- `ReadRestoreInformation`：读取已有备份信息。
- `GetDLbackupFileList` / `GetOMbackupFileList` / `GetMAbackupList`：读取所选类型已有备份的文件目录。
- `UploadFile`：异步文件读取；结束回调带 CRC32，算法与标准 CRC32 一致。

`src/plc_manager/vendor/ReadOnlyBridge.cs` 只包装以上读取方法和用户主动提供凭据时的 `UserLoggin`。不包含 `DownloadFile`、备份创建、恢复、网络设置、启停或重启入口。文件 CRC32 核对后再在 Python 工作进程校验长度/CRC32、计算 SHA256、原子生成本地归档。

仅接受以下已核对组件 SHA256：

- Communication.dll：`94953979fd6cb87a5108b5c41231ead6f62f9092d5163d2a8084479c3135c988`
- InoProShopTool.exe：`af6c2abe6ba956fa09ab8093be5536b152d23f8101864c61ceb17f8b48537d24`

这是已安装内部组件的版本固定集成，不代表厂商承诺的公开 SDK。未将厂商 DLL 或反编译源码加入分发包。厂商 GUI 的自身归档封装与本程序 ZIP 不同，本程序的备份不能直接用于恢复或发布。

### 现场地址及实测边界

用户最初提供 `10.10.70.144 / AM521`，后续截图及说明确认：`10.10.70.144` 是 **CPE 地址**；IDE 的网关 `814` 使用该地址及端口 **1217**，目标 PLC 是 `192.168.1.88 / AM521-0808TP/TN`，节点地址显示为 `0000`。用户分别授权了两个地址的连接和只读检查。

1. CPE 能响应 ICMP；对 CPE 的 TCP 10855 连接超时，Tool 设备身份读取返回 `ToolUsed/OpenCommInterfaceFailed`。
2. 对实际 PLC `192.168.1.88:10855` 连接超时；本机路由选择 WLAN 默认路由，不证明 CPE 的具体转发规则。
3. 静态核对了汇川定制 `ScriptDriverOnline.plugin.dll` 1.9.1.6，确认存在 `create_online_device`、`get_file_list_of_directory`、`upload_file` 和 `upload_source`；没有假定标准组件可替代它。
4. 静态确认 `InoProShop.exe` 的 `--noUI` / `--profile` 及 ScriptEngine 的 `--runscript` 参数后，实际运行独立无界面进程成功。环境报告为 IronPython 2.7.7、ScriptEngine.plugin 3.5.11.10，并读到本机保存的 `814 → 10.10.70.144:1217` 配置。
5. 在独立副本上调用 `projects.open` 失败，返回空引用异常；原工程和副本 SHA256 一致，未保存或改动原工程。
6. `online.gateways['814'].find_address_by_ip('192.168.1.88')` 实际返回超时：`No device responded to the scan request in time.` 此调用仅请求解析指定 IP，未调用全网 `perform_network_scan`。

此时尚未取得 PLC 的实时身份、备份目录或程序内容；这是初始探测结果。后续已完成下文记录的网关连接与文件读取，软件入口也已切换到网关适配器；不自动修改 CPE 配置。

### 按截图方式复测：连接与目录读取成功

上述结论记录的是初始探测。2026-12-11 12:49～13:00（北京时间），按用户要求复测截图中的原有连接方式：

- `10.10.70.144:1217` TCP 建连成功，耗时 47 毫秒；本机端点为 `10.10.38.205`。
- 在正常 IDE 独立进程中打开工程副本，确认网关 `814`、节点 `0000`、缓存 PLC IP `192.168.1.88` 与截图一致，工程设备标识为 `4102 / 10f4 0051 / 3.5.11.50`，模拟模式关闭。不使用 IP 地址解析，也不执行全网扫描。
- `online.create_online_device(device).connect()` 成功，多次返回 `connected=True`。未调用应用登录、下载、启停或参数写入。
- 厂商脚本 `get_file_list_of_directory` 在 `EndGetDirectoryInfo` 前释放等待句柄，实测报 `ObjectDisposedException: 已关闭 Safe handle`。探测脚本改为调用同一设备的底层只读目录服务，保留等待句柄至 End 完成，并按原组件方式处理 WinForms 消息回调；未修改厂商 DLL。
- 最终成功读取根目录，返回 `Log`、`cert`、`Application_bak_online`、`Collab`、`AppPersisData`、`Tmpfile`、`Application_bak_download`、`PlcLogic`、`ModbusIOConfig`。这是实际目录响应，尚未读取这些目录内的程序文件。
- 原工程与副本 SHA256 均保持 `c5ab41a3183b4894e86212e4236ed4bede46f9b56e07d4ba0ac35fcca97a03d0`；本次创建的独立探测进程均已退出。

证据：[TCP 检查](evidence/gateway-connection-check.json)、[设备连接与厂商封装错误](evidence/screenshot-connection-result.json)、[最终目录查询成功](evidence/screenshot-directory-final-result.json)。

**该阶段确认截图的 CPE/IDE 网关路径可用。** 不能用 10855 直连失败或 IP 解析超时来判定 PLC 无法连接。随后的软件集成和文件传输结果如下。

### CPE 网关接入软件及文件上载

2026-12-11 已将真实上载入口切换到 `gateway.py` 和自有 IronPython 脚本，设备新增、批量添加及 Excel 模板均使用 CPE IP。默认端口 1217、节点 0000，不扫描全网、不解析 PLC 内部 IP。每次使用用户选择的 AM521 工程的临时副本，原工程不保存；匹配已有本机网关，或创建本次专用本机网关条目后清理。临时条目创建/删除已离线验证，见 `evidence/gateway-local-config.json`。

- 独立正常 IDE 进程可打开副本并设置网关；`--noUI` 不支持该工程操作。空工程添加设备会停滞，因此没有把未经验证的自动建工程能力用于软件。
- `GetTargetIdent` 只读实机返回：类型 `4102`、ID `10F4 0051`、版本 `3.5.11.50`、平台名 `Inovance-ARM-Linux`、节点名 `AM521-0808TP/TN`。型号校验依据实际类型/设备 ID，不把平台名当成型号，也不使用模板缓存冒充实机返回。
- 目录与文件传输直接调用本机定制组件的同一只读服务，处理 WinForms 消息，等待句柄在 End 完成后释放。文件接收流按厂商实现使用可读写的本地 FileStream；未调用任何 PLC 下载/恢复方法。
- IronPython 与 CPython 同时打开日志文件存在共享冲突，已改为每条事件写临时文件后原子改名，后台按序消费。加载异常有单独捕获；只读超时仅终止自己的新进程。
- `Application_bak_download` 的 8 个文件已成功读回，包含 `Application.app`、`Application.cc.file`、`Application.crc`、`Application.ret`、`PersistentGVLXmlDefineNew.xml`、`app_package.dfop`、`bakdownload.txt`、`memory.mem`。每个文件读取两次比较 SHA256/长度，并在结束时复核目录；不声称拿到了远端 SHA256，也不声称这是一致性原子快照。
- 完整任务验证记录在 `evidence/cpe-gateway-upload.json`。备份仅在本地保存，未执行 PLC 写入，也未验证恢复、源工程可编辑性或当前运行程序等同性。在线修改备份类型、认证场景、其他 CPE/节点/固件仍待各自验证。

真实上载依赖本机 InoProShop V1.9.1.6，校验主程序、定制 ScriptDriverOnline 和 InoOnlineManager 三个文件指纹。分发包只包含自有脚本，不包含厂商 DLL、反编译源码或现场工程/程序备份。

### 当前运行程序与现场版本登记

用户澄清目标是读取本车当前程序并作为当前版本。历史下载备份与当前程序实测不同：历史 `Application.app` 为 2,851,392 字节，当前 `PlcLogic/Application/Application.app` 为 2,853,284 字节，不能相互替代。

已静态核对并实测 `ReadApplicationList(out names,out states)`、`ReadApplicationCheckSum` 和 `ReadApplicationList2`。当前单个应用 `Application` 状态为 `run`，文本版本为空；代码标识为 `f24b50d3-0000-0000-0000-000000000000`，数据标识为 `6d70690a-0000-0000-0000-000000000000`。厂商项目名称字段存在字符解码问题，因此不用于版本身份。

当前 `.app` 文件头中，已验证的 `Application` 名称标签之后是代码/数据两个 little-endian GUID，与实机值完全一致。读取前后再次查询运行标识，结果稳定。软件仅接受已实测的 AM521/Application 头部布局，不把这一解析器声明为通用 CODESYS 文件解析器；格式变化或与实时标识不符时拒绝登记。文件完整性另以双重读取和 SHA256 校验，不把 GUID 当作密码学文件哈希。

软件新入口默认“读取当前程序并登记版本”，只取 `Application.app` / `Application.crc`，不读取当前 Retain、memory.mem 或车辆参数。文件归档与车辆当前版本更新在同一数据库事务中提交；失配、变化、缺失、磁盘失败均不能覆盖旧当前版本。界面直接展示现场采集版本，历史备份继续单独保存。现场版本不自动成为可下载 userprg；程序镜像恢复及可编辑工程上载仍未验证。

实测程序 SHA256：`43baee87ddd3a5b63f1fc74bd867f144b0cefa1892d769e61608cd3da32beb63`，生成现场版本 `现场-ffe84daf95bd`。原始查询见 `evidence/current-runtime-probe.json`，完整软件流程见 `evidence/current-program-upload.json`。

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
