"""Unified Pinduoduo account management for the PyQt client.

All reads and mutations go through FastAPI so account permissions, shop scope, audit
logging and Keychain-only credential storage are identical to Web and SwiftUI.
"""
from __future__ import annotations

from typing import Any, Callable, Dict

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import InfoBar, InfoBarPosition, PrimaryPushButton, PushButton, SubtitleLabel

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api


_STATUS_NAMES = {0: "离线", 1: "在线", 2: "休息", 3: "未验证"}


class _WorkerSignals(QObject):
    finished = pyqtSignal(dict)
    failed = pyqtSignal(str)


class _Worker(QRunnable):
    def __init__(self, fn: Callable[[], Dict[str, Any]]):
        super().__init__()
        self.fn = fn
        self.signals = _WorkerSignals()

    def run(self):
        try:
            self.signals.finished.emit(dict(self.fn() or {}))
        except Exception as exc:
            self.signals.failed.emit(str(exc)[:500])


class AddAccountDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("添加拼多多账号")
        self.setMinimumWidth(480)
        root = QVBoxLayout(self)
        notice = QLabel(
            "账号登录由本机运营服务完成。密码和登录态只写入当前 macOS 用户的 Keychain，"
            "不会写入 SQLite、配置文件或日志。遇到验证码/滑块时请在弹出的浏览器中人工完成。"
        )
        notice.setWordWrap(True)
        notice.setStyleSheet("background:#eef6ff;color:#1e4f8a;border-radius:8px;padding:10px")
        root.addWidget(notice)
        form = QFormLayout()
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("拼多多商家账号")
        form.addRow("账号", self.username_edit)
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("密码", self.password_edit)
        self.headless = QCheckBox("无头模式（不推荐，验证码出现时无法人工处理）")
        self.headless.setChecked(False)
        form.addRow("登录方式", self.headless)
        root.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("安全登录并添加")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _accept_if_valid(self):
        if not self.username_edit.text().strip() or not self.password_edit.text():
            QMessageBox.warning(self, "信息不完整", "请输入拼多多账号和密码")
            return
        self.accept()

    def payload(self) -> Dict[str, Any]:
        return {
            "username": self.username_edit.text().strip(),
            "password": self.password_edit.text(),
            "headless": self.headless.isChecked(),
        }


class UserManagerWidget(QFrame):
    """Account page retained under its historical class name for compatibility."""

    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("店铺与账号")
        self.api_client = api_client or operations_api
        self._workers: set[_Worker] = set()
        self._setup_ui()
        self.reloadAccounts()

    def _setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(14)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        title = SubtitleLabel("店铺与账号")
        title.setFont(QFont("PingFang SC", 20, QFont.Weight.DemiBold))
        titles.addWidget(title)
        subtitle = QLabel("统一管理拼多多店铺登录、Keychain 凭据状态和运行就绪条件")
        subtitle.setStyleSheet("color:#64748b")
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch()
        self.refresh_btn = PushButton("刷新")
        self.refresh_btn.clicked.connect(self.reloadAccounts)
        head.addWidget(self.refresh_btn)
        self.add_btn = PrimaryPushButton("添加账号")
        self.add_btn.clicked.connect(self.onAddAccount)
        head.addWidget(self.add_btn)
        root.addLayout(head)

        self.scope_label = QLabel("")
        self.scope_label.setStyleSheet("background:#f8fafc;border:1px solid #e5e7eb;border-radius:8px;padding:9px;color:#475569")
        root.addWidget(self.scope_label)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["店铺", "账号", "状态", "凭据", "运行就绪", "阻塞原因", "运行态", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setStyleSheet("QTableWidget{background:white;border:1px solid #e5e7eb;border-radius:9px;gridline-color:#eef0f3} QHeaderView::section{background:#f8fafc;padding:8px;border:0;border-bottom:1px solid #e5e7eb}")
        root.addWidget(self.table, 1)

        allowed = self.api_client.has_permission("account.manage")
        self.add_btn.setVisible(allowed)
        if not allowed:
            self.scope_label.setText("当前角色只有店铺只读权限；账号添加、验证和删除已按统一 RBAC 禁用。")

    def _runtime_by_key(self, payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        return {str(x.get("key") or f"{x.get('shop_id')}:{x.get('user_id')}"): x for x in payload.get("runtime") or []}

    def reloadAccounts(self):
        try:
            payload = self.api_client.get("/api/shops", timeout=15)
            rows = payload.get("items") or []
            runtime = self._runtime_by_key(payload)
            user = self.api_client.user
            scope = "全部店铺" if self.api_client.allowed_shop_ids is None else "、".join(user.shop_ids if user else ()) or "未分配店铺"
            self.scope_label.setText(f"当前用户：{user.display_name if user else '—'} · 角色 {user.role if user else '—'} · 店铺范围：{scope}")
            self._populate(rows, runtime)
        except OperationsAPIError as exc:
            self.table.setRowCount(0)
            InfoBar.error(title="账号列表加载失败", content=str(exc), parent=self.window(), duration=5000)

    def _populate(self, rows, runtime):
        self.table.setRowCount(len(rows))
        can_manage = self.api_client.has_permission("account.manage")
        for r, account in enumerate(rows):
            shop_id = str(account.get("shop_id") or "")
            user_id = str(account.get("user_id") or "")
            key = f"{shop_id}:{user_id}"
            runtime_item = runtime.get(key) or {}
            creds = "macOS Keychain" if account.get("credentials_available") else "凭据不可用"
            blockers = "；".join(str(x) for x in account.get("runtime_blockers") or []) or "—"
            vals = [
                f"{account.get('shop_name') or shop_id}\n{shop_id}",
                f"{account.get('username') or '—'}\n{user_id}",
                _STATUS_NAMES.get(account.get("status"), str(account.get("status") or "未知")),
                creds,
                "可启动" if account.get("runtime_ready") else "未就绪",
                blockers,
                str(runtime_item.get("state") or "stopped"),
            ]
            for c, value in enumerate(vals):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self.table.setItem(r, c, item)
            actions = QWidget()
            row_layout = QHBoxLayout(actions)
            row_layout.setContentsMargins(2, 2, 2, 2)
            verify = QPushButton("重新验证")
            verify.setEnabled(can_manage)
            verify.clicked.connect(lambda _checked=False, a=account: self.onVerifyAccount(a))
            delete = QPushButton("删除")
            delete.setEnabled(can_manage)
            delete.clicked.connect(lambda _checked=False, a=account: self.onDeleteAccount(a))
            row_layout.addWidget(verify)
            row_layout.addWidget(delete)
            self.table.setCellWidget(r, 7, actions)
            self.table.setRowHeight(r, 56)
        self.table.resizeColumnsToContents()

    def _run(self, fn: Callable[[], Dict[str, Any]], *, busy_text: str, success_text: str):
        worker = _Worker(fn)
        self._workers.add(worker)
        self.add_btn.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        self.scope_label.setText(busy_text)

        def done(_result):
            self._workers.discard(worker)
            self.add_btn.setEnabled(self.api_client.has_permission("account.manage"))
            self.refresh_btn.setEnabled(True)
            self.reloadAccounts()
            InfoBar.success(title="操作完成", content=success_text, parent=self.window(), duration=4000)

        def failed(message):
            self._workers.discard(worker)
            self.add_btn.setEnabled(self.api_client.has_permission("account.manage"))
            self.refresh_btn.setEnabled(True)
            self.reloadAccounts()
            InfoBar.error(title="操作失败", content=message, position=InfoBarPosition.TOP, parent=self.window(), duration=6000)

        worker.signals.finished.connect(done)
        worker.signals.failed.connect(failed)
        QThreadPool.globalInstance().start(worker)

    def onAddAccount(self):
        try:
            self.api_client.require_permission("account.manage")
        except OperationsAPIError as exc:
            QMessageBox.warning(self, "没有权限", str(exc))
            return
        dialog = AddAccountDialog(self.window())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        self._run(
            lambda: self.api_client.post("/api/accounts/login", json=payload, timeout=300),
            busy_text="正在打开安全登录流程；如出现验证码，请在浏览器中人工完成…",
            success_text="账号已添加，凭据已保存到 macOS Keychain。",
        )
        dialog.password_edit.clear()

    def onVerifyAccount(self, account: Dict[str, Any]):
        shop_id = self.api_client.path_segment(account.get("shop_id"))
        user_id = self.api_client.path_segment(account.get("user_id"))
        self._run(
            lambda: self.api_client.post(f"/api/accounts/{shop_id}/{user_id}/verify", timeout=300),
            busy_text="正在重新验证账号；如出现验证码，请在浏览器中人工完成…",
            success_text="账号验证成功，Keychain 登录态已更新。",
        )

    def onDeleteAccount(self, account: Dict[str, Any]):
        name = str(account.get("shop_name") or account.get("shop_id") or "该账号")
        answer = QMessageBox.warning(
            self.window(), "确认删除账号",
            f"确定删除“{name}”的登录账号吗？运行实例会先停止，Keychain 凭据会一并删除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        shop_id = self.api_client.path_segment(account.get("shop_id"))
        user_id = self.api_client.path_segment(account.get("user_id"))
        self._run(
            lambda: self.api_client.delete(f"/api/accounts/{shop_id}/{user_id}", timeout=30),
            busy_text="正在停止运行实例并删除账号…",
            success_text="账号、运行态和 Keychain 凭据已删除。",
        )

    # Historical method aliases used by older signal wiring.
    loadAccountsFromDB = reloadAccounts
    refreshAccountList = reloadAccounts
