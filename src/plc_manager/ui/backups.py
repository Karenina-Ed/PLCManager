"""上载前确认目标，并查看持久化备份记录。"""

import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..backups import KINDS, export_backup
from ..gateway import DEFAULT_IDE


class UploadDialog(QDialog):
    def __init__(self, store, device, on_start, parent=None):
        super().__init__(parent)
        self.store, self.device, self.on_start = store, device, on_start
        self.started = False
        self.setWindowTitle("读取 PLC 当前程序 / 历史备份")
        self.resize(650, 550)
        layout = QVBoxLayout(self)
        target = QLabel(f"目标设备：{device['code']}  ·  CPE {device['ip']}  ·  {device['model']}")
        target.setObjectName("sectionTitle")
        layout.addWidget(target)
        self.note = QLabel()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        connection_note = QLabel(
            "连接通道：CPE IP → TCP 1217 网关 → PLC 节点 0000。"
            "请确认设备台账填写的是 CPE IP，旧记录需要自行核对；无需填写 PLC 内部 IP。"
        )
        connection_note.setWordWrap(True)
        layout.addWidget(connection_note)
        form = QFormLayout()
        self.environment = QComboBox()
        self.environment.addItem("模拟上载（不连接网络）", "mock")
        self.environment.addItem("真实 PLC 只读上载（CPE 网关）", "production_readonly")
        form.addRow("上载环境", self.environment)
        self.kind = QComboBox()
        for value, text in KINDS.items():
            if value != "manual":
                self.kind.addItem(text, value)
        form.addRow("读取内容", self.kind)
        self.kind.currentIndexChanged.connect(self.update_note)
        self.update_note()
        self.operator = QLineEdit(store.setting("operator"))
        form.addRow("操作人", self.operator)
        self.tool = QLineEdit(store.setting("inopro_ide_path", DEFAULT_IDE))
        tool_row = QHBoxLayout()
        tool_row.addWidget(self.tool)
        browse = QPushButton("选择程序")
        browse.clicked.connect(self.choose_tool)
        tool_row.addWidget(browse)
        form.addRow("本机 InoProShop", tool_row)
        self.template = QLineEdit(store.setting("inopro_gateway_template"))
        template_row = QHBoxLayout()
        template_row.addWidget(self.template)
        template_browse = QPushButton("选择工程")
        template_browse.clicked.connect(self.choose_template)
        template_row.addWidget(template_browse)
        form.addRow("AM521 连接模板", template_row)
        self.template.setPlaceholderText("仅用于建立连接，不作为版本依据")
        self.username, self.password = QLineEdit(), QLineEdit()
        self.username.setPlaceholderText("可选；留空时不发起登录")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("仅本次使用，不保存到配置或日志")
        form.addRow("PLC 用户名", self.username)
        form.addRow("PLC 密码", self.password)
        layout.addLayout(form)
        self.confirm = QCheckBox(f"已核对 CPE {device['ip']}:1217 / 节点 0000，允许只读采集程序")
        layout.addWidget(self.confirm)
        self.destination = QLabel("备份保存位置：" + str(store.root / "program-backups"))
        self.destination.setWordWrap(True)
        layout.addWidget(self.destination)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText("开始上载")
        box.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self.environment.currentIndexChanged.connect(self.update_environment)
        self.update_environment()

    def update_note(self):
        self.note.setText(
            "读取当前应用标识和程序文件，核对一致后归档程序镜像。"
            "连接模板仅用于通信；上载不会读取 PLC版本 变量。程序镜像不是可编辑工程。"
            if self.kind.currentData() == "current"
            else "读取 PLC 中已有历史备份到本地；历史备份不会更新车辆当前版本，也不代表当前运行程序。"
        )

    def choose_tool(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 InoProShop.exe", self.tool.text(), "InoProShop (InoProShop.exe)"
        )
        if path:
            self.tool.setText(path)

    def choose_template(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 AM521 连接模板", self.template.text(), "工程 (*.project)"
        )
        if path:
            self.template.setText(path)

    def update_environment(self):
        real = self.environment.currentData() == "production_readonly"
        for widget in (self.tool, self.template, self.username, self.password, self.confirm):
            widget.setEnabled(real)
        self.confirm.setChecked(False)

    def accept(self):
        if self.started:
            return
        try:
            real = self.environment.currentData() == "production_readonly"
            if self.device["model"] != "AM521":
                raise ValueError("仅支持 AM521")
            if not self.operator.text().strip():
                raise ValueError("请填写操作人")
            if len(self.username.text()) > 128 or len(self.password.text()) > 256:
                raise ValueError("用户名或密码超过允许长度")
            if real:
                if not self.confirm.isChecked():
                    raise ValueError("请先核对 CPE IP 和节点并确认允许只读上载")
                if self.password.text() and not self.username.text().strip():
                    raise ValueError("使用密码时请填写 PLC 用户名")
                # 文件指纹校验在后台进程执行；界面只检查目录是否填写。
                if not self.tool.text().strip():
                    raise ValueError("请选择本机 InoProShop.exe")
                if not self.template.text().strip():
                    raise ValueError("请选择 AM521 连接模板工程")
                self.store.set_setting("inopro_ide_path", self.tool.text().strip())
                self.store.set_setting("inopro_gateway_template", self.template.text().strip())
            self.on_start(
                self.environment.currentData(),
                self.kind.currentData(),
                self.operator.text(),
                {
                    "username": self.username.text() if real else "",
                    "password": self.password.text() if real else "",
                },
            )
        except Exception as exc:
            QMessageBox.warning(self, "上载未开始", str(exc))
            return
        self.started = True
        self.password.clear()
        super().accept()


class BackupHistoryDialog(QDialog):
    def __init__(self, store, parent=None, selected=None):
        super().__init__(parent)
        self.store, self.selected = store, selected
        self.setWindowTitle("PLC 镜像标识与历史备份")
        self.resize(1100, 680)
        layout = QVBoxLayout(self)
        note = QLabel(
            "镜像标识来自 PLC 实机标识与程序文件校验；历史备份单独标记。只有已完成校验的归档才允许导出。"
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["设备 / IP", "环境", "读取内容", "状态", "创建时间（UTC）", "操作人", "镜像标识"]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setColumnWidth(0, 230)
        self.table.setColumnWidth(4, 210)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self.show_details)
        layout.addWidget(self.table, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        actions = QHBoxLayout()
        self.export_button = QPushButton("校验并导出备份")
        self.export_button.clicked.connect(self.export)
        actions.addWidget(self.export_button)
        actions.addStretch()
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def refresh(self):
        self.rows = self.store.rows("SELECT * FROM program_backups ORDER BY created_at DESC")
        states = {
            "queued": "等待",
            "running": "上载中",
            "succeeded": "已完成",
            "failed": "失败",
            "interrupted": "未完成 / 进程退出",
        }
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for index, row in enumerate(self.rows):
            current = json.loads(row["metadata"]).get("current_program") or {}
            values = [
                f"{row['device_code']} / {row['ip']}",
                "真实只读" if row["environment"] == "production_readonly" else "模拟",
                KINDS.get(row["kind"], row["kind"]),
                states.get(row["status"], row["status"]),
                row["created_at"][:19].replace("T", " "),
                row["operator"],
                current.get("backup_label", current.get("version_name", "")),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, row["id"])
                self.table.setItem(index, col, item)
            if row["id"] == self.selected:
                self.table.selectRow(index)
        if self.selected is None and self.rows:
            self.table.selectRow(0)
        self.table.blockSignals(False)
        self.show_details()

    def show_details(self):
        index = self.table.currentRow()
        self.export_button.setEnabled(False)
        if not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        self.selected = row["id"]
        self.export_button.setEnabled(row["status"] == "succeeded")
        text = f"SHA256：{row['sha256'] or '尚未生成'}\n保存位置：{row['path'] or '尚未生成'}\n"
        current = json.loads(row["metadata"]).get("current_program")
        if current:
            runtime = current["runtime"]["after"]
            text = (
                f"镜像标识：{current.get('backup_label', current.get('version_name', ''))}\n镜像指纹：{current['fingerprint']}\n"
                f"应用：{runtime['application']} / 状态：{runtime['state']}\n"
                f"代码标识：{runtime['code_guid']}\n数据标识：{runtime['data_guid']}\n"
                "采集时程序文件头与运行标识一致；不是可编辑工程或已验证可发布包。\n\n"
            ) + text
        if row["error"]:
            text += "失败原因：" + row["error"] + "\n"
        text += "\n" + row["log"]
        if self.details.toPlainText() != text:
            self.details.setPlainText(text)
            self.details.verticalScrollBar().setValue(self.details.verticalScrollBar().maximum())

    def export(self):
        if not self.selected:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出已校验备份", "program.plcbackup.zip", "PLC 备份 (*.zip)"
        )
        if path:
            # 主窗口已有通用后台任务设施，大文件校验和复制不占用界面线程。
            identity = self.selected
            self.parent().background("导出程序备份", lambda: export_backup(self.store, identity, path))
