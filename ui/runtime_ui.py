"""Unified runtime control page for PyQt.

Runtime processes are owned by the FastAPI service so Web, PyQt and SwiftUI see and
control the same state instead of starting duplicate in-process bots.
"""
from __future__ import annotations

from typing import Any, Dict

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import InfoBar, PrimaryPushButton, PushButton, SubtitleLabel

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api


class RuntimeControlUI(QFrame):
    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("自动化")
        self.api_client = api_client or operations_api
        self._setup_ui()
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(5000)

    def _setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(14)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        title = SubtitleLabel("自动回复运行中心")
        title.setFont(QFont("PingFang SC", 20, QFont.Weight.DemiBold))
        titles.addWidget(title)
        subtitle = QLabel("统一控制后端 Runtime；Web、PyQt 和 Mac 原生端共享同一运行状态")
        subtitle.setStyleSheet("color:#64748b")
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch()
        refresh = PushButton("刷新")
        refresh.clicked.connect(self.refresh)
        head.addWidget(refresh)
        self.stop_all = PushButton("全部停止")
        self.stop_all.clicked.connect(self.onStopAllAutoReply)
        head.addWidget(self.stop_all)
        self.start_all = PrimaryPushButton("全部启动")
        self.start_all.clicked.connect(self.onStartAllAutoReply)
        head.addWidget(self.start_all)
        root.addLayout(head)

        self.readiness = QLabel("")
        self.readiness.setWordWrap(True)
        self.readiness.setStyleSheet("background:#f8fafc;border:1px solid #e5e7eb;border-radius:8px;padding:10px;color:#475569")
        root.addWidget(self.readiness)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["店铺", "账号", "账号就绪", "运行状态", "错误", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

    def refresh(self):
        try:
            payload = self.api_client.get("/api/shops", timeout=15)
            status = self.api_client.get("/api/system/status", timeout=15)
            items = payload.get("items") or []
            runtime_by_key = {str(x.get("key") or f"{x.get('shop_id')}:{x.get('user_id')}"): x for x in payload.get("runtime") or []}
            blockers = "；".join(status.get("runtime_blockers") or [])
            self.readiness.setText("系统运行条件已就绪" if status.get("runtime_ready") else f"系统尚未就绪：{blockers or '请检查账号、LLM 与 Obsidian 配置'}")
            self._populate(items, runtime_by_key)
        except OperationsAPIError as exc:
            self.readiness.setText(str(exc))
            self.table.setRowCount(0)

    def _populate(self, accounts, runtime_by_key):
        self.table.setRowCount(len(accounts))
        can_control = self.api_client.has_permission("runtime.control")
        self.start_all.setVisible(can_control)
        self.stop_all.setVisible(can_control)
        for r, account in enumerate(accounts):
            shop_id = str(account.get("shop_id") or "")
            user_id = str(account.get("user_id") or "")
            runtime = runtime_by_key.get(f"{shop_id}:{user_id}") or {}
            state = str(runtime.get("state") or "stopped")
            values = [
                f"{account.get('shop_name') or shop_id}\n{shop_id}",
                f"{account.get('username') or '—'}\n{user_id}",
                "已就绪" if account.get("runtime_ready") else "；".join(account.get("runtime_blockers") or []) or "未就绪",
                state,
                runtime.get("error") or "—",
            ]
            for c, value in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(str(value)))
            action = QWidget()
            layout = QHBoxLayout(action)
            layout.setContentsMargins(2, 2, 2, 2)
            button = QPushButton("停止" if state in {"running", "starting"} else "启动")
            button.setEnabled(can_control)
            button.clicked.connect(
                lambda _checked=False, a=account, running=state in {"running", "starting"}: self._control(a, start=not running)
            )
            layout.addWidget(button)
            self.table.setCellWidget(r, 5, action)
            self.table.setRowHeight(r, 52)
        self.table.resizeColumnsToContents()

    def _control(self, account: Dict[str, Any], *, start: bool):
        try:
            self.api_client.require_permission("runtime.control")
            payload = {"shop_id": str(account.get("shop_id")), "user_id": str(account.get("user_id"))}
            self.api_client.post("/api/runtime/start" if start else "/api/runtime/stop", json=payload, timeout=30)
            self.refresh()
        except OperationsAPIError as exc:
            QMessageBox.critical(self.window(), "运行控制失败", str(exc))

    def onStartAllAutoReply(self):
        try:
            self.api_client.require_permission("runtime.control")
            result = self.api_client.post("/api/runtime/start-all", timeout=60)
            failures = [x for x in result.get("items") or [] if x.get("state") == "error"]
            self.refresh()
            if failures:
                InfoBar.warning(title="部分账号未启动", content=str(failures[0].get("error") or "请检查运行条件"), parent=self.window(), duration=5000)
            else:
                InfoBar.success(title="启动请求已提交", content="所有可用账号已进入统一 Runtime", parent=self.window(), duration=3500)
        except OperationsAPIError as exc:
            QMessageBox.critical(self.window(), "全部启动失败", str(exc))

    def onStopAllAutoReply(self):
        try:
            self.api_client.require_permission("runtime.control")
            self.api_client.post("/api/runtime/stop-all", timeout=60)
            self.refresh()
            InfoBar.success(title="已停止", content="统一 Runtime 已停止全部账号", parent=self.window(), duration=3500)
        except OperationsAPIError as exc:
            QMessageBox.critical(self.window(), "全部停止失败", str(exc))

    def autoRestoreAll(self) -> int:
        # The backend owns restoration; one call keeps all clients consistent.
        try:
            result = self.api_client.post("/api/runtime/start-all", timeout=60)
            self.refresh()
            return sum(1 for x in result.get("items") or [] if x.get("state") in {"running", "starting"})
        except OperationsAPIError:
            return 0
