"""按 CPE IP 范围或列表生成设备，先预览冲突再整批保存。"""

import sqlite3

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..service import MAX_IP_BATCH, MODELS, generate_ip_devices


class BatchDeviceDialog(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.pending = []
        self.added_ids = []
        self.setWindowTitle("按 CPE IP 批量添加设备")
        self.resize(1000, 760)
        self.setMinimumSize(860, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        title = QLabel("按 CPE IP 批量添加设备")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        note = QLabel(
            f"支持连续范围或粘贴列表，每批最多 {MAX_IP_BATCH} 台。仅创建设备台账，不扫描或连接 PLC。"
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.address_tabs = QTabWidget()
        range_page = QWidget()
        range_layout = QHBoxLayout(range_page)
        self.start_ip, self.end_ip = QLineEdit(), QLineEdit()
        self.start_ip.setPlaceholderText("例如 192.168.1.101")
        self.end_ip.setPlaceholderText("例如 192.168.1.220")
        for text, widget in (("起始 CPE IP", self.start_ip), ("结束 CPE IP（含）", self.end_ip)):
            range_layout.addWidget(QLabel(text))
            range_layout.addWidget(widget)
        self.address_tabs.addTab(range_page, "连续 CPE IP 范围")
        self.ip_list = QPlainTextEdit()
        self.ip_list.setPlaceholderText(
            "192.168.1.101\n192.168.1.103\n192.168.1.108\n支持换行、空格、逗号或分号分隔"
        )
        self.address_tabs.addTab(self.ip_list, "粘贴 CPE IP 列表")
        self.address_tabs.setFixedHeight(145)
        layout.addWidget(self.address_tabs)
        fields = QHBoxLayout()
        self.model = QComboBox()
        self.model.addItems(MODELS)
        self.project, self.workshop = QComboBox(), QComboBox()
        for key, combo in (("project", self.project), ("workshop", self.workshop)):
            combo.setEditable(True)
            combo.addItems(
                [row[key] for row in service.store.rows(f"SELECT DISTINCT {key} FROM devices ORDER BY {key}")]
            )
            if not combo.count():
                combo.setEditText("")
        for text, widget in (("PLC 型号", self.model), ("项目", self.project), ("车间", self.workshop)):
            form = QFormLayout()
            form.addRow(text, widget)
            fields.addLayout(form, 1)
        layout.addLayout(fields)
        codes = QHBoxLayout()
        self.prefix = QLineEdit("OHT-")
        self.prefix.setMaximumWidth(125)
        self.numbering = QComboBox()
        self.numbering.addItem("递增编号", "sequence")
        self.numbering.addItem("按 CPE IP 末段编号", "last_octet")
        self.start_number = QSpinBox()
        self.start_number.setRange(0, 99999999)
        self.start_number.setValue(1)
        self.digits = QSpinBox()
        self.digits.setRange(1, 8)
        self.digits.setValue(3)
        for text, widget in (
            ("编号前缀", self.prefix),
            ("规则", self.numbering),
            ("起始编号", self.start_number),
            ("最小位数", self.digits),
        ):
            codes.addWidget(QLabel(text))
            codes.addWidget(widget)
        layout.addLayout(codes)
        description = QLabel("递增编号按 CPE IP 输入顺序生成。每台车的独立参数初始为空，请添加后逐车维护。")
        description.setObjectName("muted")
        description.setWordWrap(True)
        layout.addWidget(description)
        self.preview_button = QPushButton("生成预览 / 检查冲突")
        self.preview_button.clicked.connect(self.preview)
        layout.addWidget(self.preview_button)
        self.status = QLabel("填写 CPE IP 与分组后生成预览。")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["设备编号", "CPE IP 地址", "型号", "项目", "车间", "校验结果"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)
        self.box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.save_button = self.box.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText("确认添加")
        self.save_button.setObjectName("primary")
        self.save_button.setEnabled(False)
        self.box.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.box.accepted.connect(self.accept)
        self.box.rejected.connect(self.reject)
        layout.addWidget(self.box)
        for field in (self.start_ip, self.end_ip, self.prefix):
            field.textChanged.connect(self.invalidate)
        self.ip_list.textChanged.connect(self.invalidate)
        self.address_tabs.currentChanged.connect(self.invalidate)
        for combo in (self.model, self.project, self.workshop, self.numbering):
            combo.currentTextChanged.connect(self.invalidate)
        self.start_number.valueChanged.connect(self.invalidate)
        self.digits.valueChanged.connect(self.invalidate)

    def invalidate(self, *_):
        self.pending = []
        self.table.setRowCount(0)
        self.save_button.setEnabled(False)
        self.save_button.setText("确认添加")
        self.status.setStyleSheet("")
        self.status.setText("输入已变化，请重新生成预览。")
        self.start_number.setEnabled(self.numbering.currentData() == "sequence")

    def preview(self):
        self.pending = []
        self.save_button.setEnabled(False)
        try:
            values = generate_ip_devices(
                model=self.model.currentText(),
                project=self.project.currentText(),
                workshop=self.workshop.currentText(),
                prefix=self.prefix.text(),
                numbering=self.numbering.currentData(),
                start_number=self.start_number.value(),
                digits=self.digits.value(),
                start_ip=self.start_ip.text(),
                end_ip=self.end_ip.text(),
                ip_list=self.ip_list.toPlainText() if self.address_tabs.currentIndex() == 1 else None,
            )
            rows = self.service.preview_device_additions(values)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.table.setRowCount(0)
            self.status.setText(str(exc))
            self.status.setStyleSheet("color: #b84242;")
            return
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, value in enumerate(
                [row[key] for key in ("code", "ip", "model", "project", "workshop")]
                + ["；".join(row["conflicts"]) or "可添加"]
            ):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if column == 5:
                    item.setForeground(QColor("#b84242" if row["conflicts"] else "#13825f"))
                self.table.setItem(index, column, item)
        conflicts = sum(bool(row["conflicts"]) for row in rows)
        self.status.setStyleSheet("color: #b84242;" if conflicts else "color: #13825f;")
        self.status.setText(
            f"共 {len(rows)} 台 · 可添加 {len(rows) - conflicts} 台 · 冲突 {conflicts} 台"
            + (
                "。请修正冲突后重新预览；不会覆盖已有设备。"
                if conflicts
                else "。确认后整批保存，初始状态为未查询。"
            )
        )
        if not conflicts:
            self.pending = values
            self.save_button.setText(f"确认添加 {len(values)} 台")
            self.save_button.setEnabled(True)

    def accept(self):
        if not self.pending:
            return
        try:
            self.added_ids = self.service.add_devices(self.pending)
        except Exception as exc:
            self.preview()
            self.status.setText(str(exc))
            self.status.setStyleSheet("color: #b84242;")
            return
        super().accept()
