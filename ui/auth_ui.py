"""PyQt login/bootstrap dialog backed by the unified operations API."""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from core.operations_api import OperationsAPIClient, OperationsAPIError


class OperationsLoginDialog(QDialog):
    def __init__(self, api_client: OperationsAPIClient, parent=None):
        super().__init__(parent)
        self.api_client = api_client
        self.needs_bootstrap = False
        self.setWindowTitle("登录拼多多客服运营平台")
        self.setModal(True)
        self.setMinimumWidth(480)
        self._setup_ui()
        self.check_service()

    def _setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(34, 30, 34, 30)
        root.setSpacing(16)

        title = QLabel("多店客服运营平台")
        title.setFont(QFont("PingFang SC", 24, QFont.Weight.DemiBold))
        root.addWidget(title)
        subtitle = QLabel("PyQt、Web 与 Mac 原生端共用同一登录、角色权限和店铺范围。")
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color:#64748b")
        root.addWidget(subtitle)

        self.service_label = QLabel(f"本机 API：{self.api_client.base_url}")
        self.service_label.setStyleSheet("background:#f5f7fa;border-radius:7px;padding:8px;color:#475569")
        root.addWidget(self.service_label)

        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.username = QLineEdit()
        self.username.setPlaceholderText("运营后台用户名")
        self.form.addRow("用户名", self.username)
        self.display_name = QLineEdit("系统所有者")
        self.form.addRow("显示名称", self.display_name)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("至少 8 位")
        self.password.returnPressed.connect(self.submit)
        self.form.addRow("密码", self.password)
        root.addLayout(self.form)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color:#b91c1c")
        root.addWidget(self.error_label)

        row = QHBoxLayout()
        self.retry_button = QPushButton("重试连接")
        self.retry_button.clicked.connect(self.check_service)
        row.addWidget(self.retry_button)
        row.addStretch()
        cancel = QPushButton("退出")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.submit_button = QPushButton("登录")
        self.submit_button.setDefault(True)
        self.submit_button.clicked.connect(self.submit)
        self.submit_button.setStyleSheet("padding:7px 18px;background:#2563eb;color:white;border-radius:6px")
        row.addWidget(self.submit_button)
        root.addLayout(row)

    def check_service(self):
        self._set_busy(True)
        try:
            health = self.api_client.health()
            self.needs_bootstrap = not bool(health.get("initialized"))
            self.display_name.setVisible(self.needs_bootstrap)
            label = self.form.labelForField(self.display_name)
            if label:
                label.setVisible(self.needs_bootstrap)
            self.submit_button.setText("创建所有者并进入" if self.needs_bootstrap else "登录")
            self.error_label.setText("")
            self.service_label.setText(
                f"本机 API：{self.api_client.base_url} · v{health.get('version', '—')} · 已连接"
            )
            self.service_label.setStyleSheet("background:#ecfdf5;border-radius:7px;padding:8px;color:#047857")
        except OperationsAPIError as exc:
            self.error_label.setText(str(exc))
            self.service_label.setText(f"本机 API：{self.api_client.base_url} · 未连接")
            self.service_label.setStyleSheet("background:#fff1f2;border-radius:7px;padding:8px;color:#be123c")
        finally:
            self._set_busy(False)

    def _set_busy(self, busy: bool):
        self.retry_button.setEnabled(not busy)
        self.submit_button.setEnabled(not busy)
        self.username.setEnabled(not busy)
        self.password.setEnabled(not busy)
        self.display_name.setEnabled(not busy)
        if busy:
            self.submit_button.setText("请稍候…")

    def submit(self):
        username = self.username.text().strip()
        password = self.password.text()
        if len(username) < 3 or len(password) < 8:
            self.error_label.setText("用户名至少 3 位，密码至少 8 位")
            return
        self._set_busy(True)
        try:
            if self.needs_bootstrap:
                self.api_client.bootstrap(username, self.display_name.text().strip() or "系统所有者", password)
            self.api_client.login(username, password)
            self.password.clear()
            self.accept()
        except OperationsAPIError as exc:
            self.error_label.setText(str(exc))
            QMessageBox.warning(self, "登录失败", str(exc))
        finally:
            self._set_busy(False)
