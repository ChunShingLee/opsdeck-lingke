#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Unified operations audit page for PyQt.

The audit trail is owned by the FastAPI service and shared with Web and SwiftUI.
This view intentionally does not attach to Loguru and never offers a destructive
"clear log" action.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)
from qfluentwidgets import InfoBar, LineEdit, PushButton, SubtitleLabel

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api


_SENSITIVE_KEYS = {
    "authorization", "password", "passwd", "token", "access_token", "refresh_token",
    "cookie", "cookies", "api_key", "apikey", "secret", "credential", "credential_ref",
}
_SECRET_TEXT = re.compile(
    r"(?i)(authorization|password|passwd|access[_-]?token|refresh[_-]?token|api[_-]?key|cookie|secret)"
    r"\s*[:=]\s*[^,;\s}\]]+"
)
_BEARER_TEXT = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+")


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            normalized = str(key).strip().lower()
            if normalized in _SENSITIVE_KEYS or any(part in normalized for part in ("password", "token", "cookie", "secret", "credential")):
                result[str(key)] = "[已隐藏]"
            else:
                result[str(key)] = _sanitize(item)
        return result
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    if isinstance(value, str):
        return _SECRET_TEXT.sub(r"\1=[已隐藏]", _BEARER_TEXT.sub("Bearer-[已隐藏]", value))
    return value


def _safe_detail(value: Any) -> str:
    if value in (None, ""):
        return "—"
    parsed = value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed = value
    sanitized = _sanitize(parsed)
    if isinstance(sanitized, (dict, list)):
        return json.dumps(sanitized, ensure_ascii=False, separators=(", ", ": "))
    return str(sanitized)


def _display_time(value: Any) -> str:
    raw = str(value or "")
    if not raw:
        return "—"
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return raw[:19].replace("T", " ")


class LogUI(QFrame):
    """Read-only view of ``GET /api/audit`` shared by every client."""

    headers = ["时间", "操作者", "动作", "资源类型", "资源 ID", "店铺", "结果 / 详情", "IP"]

    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("操作审计")
        self.api_client = api_client or operations_api
        self._all_rows: List[Dict[str, Any]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(14)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        title = SubtitleLabel("操作审计")
        title.setFont(QFont("PingFang SC", 20, QFont.Weight.DemiBold))
        titles.addWidget(title)
        subtitle = QLabel("统一展示登录、账号、订单、售后、工单、申诉、复议、知识库与 Agent 治理操作；审计记录不可在客户端清空。")
        subtitle.setStyleSheet("color:#64748b")
        subtitle.setWordWrap(True)
        titles.addWidget(subtitle)
        header.addLayout(titles, 1)
        refresh = PushButton("刷新")
        refresh.clicked.connect(self.refresh)
        header.addWidget(refresh, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        filters = QHBoxLayout()
        self.search = LineEdit()
        self.search.setPlaceholderText("搜索操作者、动作、资源、店铺、详情或 IP")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filters)
        filters.addWidget(self.search, 1)

        self.action_filter = QComboBox()
        self.action_filter.addItem("全部动作", "")
        self.action_filter.currentIndexChanged.connect(self.apply_filters)
        filters.addWidget(self.action_filter)

        self.resource_filter = QComboBox()
        self.resource_filter.addItem("全部资源", "")
        self.resource_filter.currentIndexChanged.connect(self.apply_filters)
        filters.addWidget(self.resource_filter)

        self.count_label = QLabel("0 条")
        self.count_label.setStyleSheet("color:#64748b; min-width:70px")
        filters.addWidget(self.count_label)
        root.addLayout(filters)

        self.table = QTableWidget(0, len(self.headers))
        self.table.setHorizontalHeaderLabels(self.headers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.refresh()

    def refresh(self):
        try:
            self.api_client.require_permission("audit.read")
            payload = self.api_client.get("/api/audit", params={"limit": 500}, timeout=20) or {}
            self._all_rows = list(payload.get("items") or [])
            self._replace_filter_options(self.action_filter, "全部动作", self._values("action"))
            self._replace_filter_options(self.resource_filter, "全部资源", self._values("resource_type"))
            self.apply_filters()
        except OperationsAPIError as exc:
            self._all_rows = []
            self.table.setRowCount(0)
            self.count_label.setText("0 条")
            InfoBar.error(title="审计记录加载失败", content=str(exc), parent=self.window(), duration=5000)

    def _values(self, key: str) -> Iterable[str]:
        return sorted({str(row.get(key) or "").strip() for row in self._all_rows if str(row.get(key) or "").strip()})

    @staticmethod
    def _replace_filter_options(combo: QComboBox, default_label: str, values: Iterable[str]):
        current = str(combo.currentData() or "")
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(default_label, "")
        for value in values:
            combo.addItem(value, value)
        index = combo.findData(current)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def apply_filters(self, *_args):
        keyword = self.search.text().strip().lower()
        action = str(self.action_filter.currentData() or "")
        resource_type = str(self.resource_filter.currentData() or "")
        rows = []
        for row in self._all_rows:
            if action and str(row.get("action") or "") != action:
                continue
            if resource_type and str(row.get("resource_type") or "") != resource_type:
                continue
            safe_detail = _safe_detail(row.get("detail"))
            haystack = " ".join(str(row.get(key) or "") for key in (
                "username", "action", "resource_type", "resource_id", "shop_id", "ip_address",
            )) + " " + safe_detail
            if keyword and keyword not in haystack.lower():
                continue
            current = dict(row)
            current["_safe_detail"] = safe_detail
            rows.append(current)
        self._populate(rows)

    def _populate(self, rows: List[Dict[str, Any]]):
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            action = str(row.get("action") or "—")
            detail = str(row.get("_safe_detail") or _safe_detail(row.get("detail")))
            if "fail" in action.lower() or "error" in action.lower():
                detail = f"失败 · {detail}"
            values = [
                _display_time(row.get("created_at")),
                row.get("username") or "系统",
                action,
                row.get("resource_type") or "—",
                row.get("resource_id") or "—",
                row.get("shop_id") or "—",
                detail,
                row.get("ip_address") or "—",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                item.setTextAlignment(
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                    if column == 6 else int(Qt.AlignmentFlag.AlignCenter)
                )
                self.table.setItem(row_index, column, item)
            self.table.setRowHeight(row_index, 48)
        self.count_label.setText(f"{len(rows)} 条")
