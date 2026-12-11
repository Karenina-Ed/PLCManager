"""上载前确认目标，并查看持久化备份记录。"""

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

from ..backups import DEFAULT_TOOL, KINDS, export_backup


class UploadDialog(QDialog):
    def __init__(self, store, device, on_start, parent=None):
        super().__init__(parent)
        self.store, self.device, self.on_start = store, device, on_start
        self.started = False
        self.setWindowTitle("上载 PLC 程序备份")
        self.resize(650, 550)
        layout = QVBoxLayout(self)
        target = QLabel(f"目标设备：{device['code']}  ·  {device['ip']}  ·  {device['model']}")
        target.setObjectName("sectionTitle")
        layout.addWidget(target)
        note = QLabel(
            "读取 PLC 中已有的程序备份到本地。备份不一定等于当前运行程序，"
            "也不等于可编辑工程源代码；如 PLC 未保存所选备份，任务会明确失败。"
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        connection_note = QLabel(
            "连接方式：直接访问 PLC IP 的 TCP 10855 端口。"
            "IDE 网关地址及 1217 端口不能作为此入口的 PLC 地址；暂不支持经 IDE 网关上载。"
        )
        connection_note.setWordWrap(True)
        layout.addWidget(connection_note)
        form = QFormLayout()
        self.environment = QComboBox()
        self.environment.addItem("模拟上载（不连接网络）", "mock")
        self.environment.addItem("真实 PLC 只读上载（试验功能，待现场验证）", "production_readonly")
        form.addRow("上载环境", self.environment)
        self.kind = QComboBox()
        for value, text in KINDS.items():
            self.kind.addItem(text, value)
        form.addRow("备份类型", self.kind)
        self.operator = QLineEdit(store.setting("operator"))
        form.addRow("操作人", self.operator)
        self.tool = QLineEdit(store.setting("inopro_tool_dir", DEFAULT_TOOL))
        tool_row = QHBoxLayout()
        tool_row.addWidget(self.tool)
        browse = QPushButton("选择目录")
        browse.clicked.connect(self.choose_tool)
        tool_row.addWidget(browse)
        form.addRow("本机 InoProShopTool", tool_row)
        self.username, self.password = QLineEdit(), QLineEdit()
        self.username.setPlaceholderText("可选；留空时不发起登录")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("仅本次使用，不保存到配置或日志")
        form.addRow("PLC 用户名", self.username)
        form.addRow("PLC 密码", self.password)
        layout.addLayout(form)
        self.confirm = QCheckBox(f"已核对 {device['ip']}，允许连接并读取该 PLC 的已有备份")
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

    def choose_tool(self):
        directory = QFileDialog.getExistingDirectory(self, "选择 InoProShopTool 目录", self.tool.text())
        if directory:
            self.tool.setText(directory)

    def update_environment(self):
        real = self.environment.currentData() == "production_readonly"
        for widget in (self.tool, self.username, self.password, self.confirm):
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
                    raise ValueError("请先核对目标 IP 并确认允许只读上载")
                if self.password.text() and not self.username.text().strip():
                    raise ValueError("使用密码时请填写 PLC 用户名")
                # 文件指纹校验在后台进程执行；界面只检查目录是否填写。
                if not self.tool.text().strip():
                    raise ValueError("请选择本机 InoProShopTool 安装目录")
                self.store.set_setting("inopro_tool_dir", self.tool.text().strip())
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
        self.setWindowTitle("PLC 程序上载备份")
        self.resize(1100, 680)
        layout = QVBoxLayout(self)
        note = QLabel("备份与版本仓库分开保存；模拟备份和真实备份分别标识。只有完成校验的备份才允许导出。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["设备 / IP", "环境", "备份类型", "状态", "创建时间（UTC）", "操作人"]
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
            values = [
                f"{row['device_code']} / {row['ip']}",
                "真实只读" if row["environment"] == "production_readonly" else "模拟",
                KINDS.get(row["kind"], row["kind"]),
                states.get(row["status"], row["status"]),
                row["created_at"][:19].replace("T", " "),
                row["operator"],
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
