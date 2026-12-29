"""订单中心与售后中心（PyQt）。

SQLite 继续承担结构化运营数据；Obsidian 只负责知识正文。这里展示并同步
脱敏后的订单、售后、工单、申诉/复议投影，不提供未经确认的生产写操作。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import InfoBar, InfoBarPosition, PrimaryPushButton, PushButton, SubtitleLabel

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api


def _money(cents: Any) -> str:
    return "—" if cents is None else f"¥{int(cents) / 100:.2f}"


def _time(value: Any) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(str(value)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value)


def _deadline(value: Any) -> str:
    if not value:
        return "—"
    try:
        deadline = datetime.fromisoformat(str(value))
        seconds = int((deadline - datetime.now()).total_seconds())
        hours, minutes = divmod(abs(seconds) // 60, 60)
        return ("已超时 " if seconds < 0 else "剩余 ") + f"{hours}小时{minutes}分"
    except (TypeError, ValueError):
        return str(value)


def _display_with_code(
    item: Dict[str, Any], display_keys: tuple[str, ...], code_keys: tuple[str, ...]
) -> str:
    display = next((item.get(key) for key in display_keys if item.get(key) not in (None, "")), None)
    code = next((item.get(key) for key in code_keys if item.get(key) not in (None, "")), None)
    text = str(display if display not in (None, "") else code if code not in (None, "") else "未知")
    if code not in (None, "") and str(code) != text and f"代码 {code}" not in text:
        return f"{text}\n原始码：{code}"
    return text




_WORKBENCH_STAGE_NAMES = {
    "new": "待处理",
    "collecting_evidence": "收集举证",
    "draft_ready": "草稿待复核",
    "awaiting_official": "待官方处理",
    "official_submitted": "已在官方提交",
    "closed": "已关闭",
    "ignored": "已忽略",
}
_WORKBENCH_PRIORITY_NAMES = {
    "urgent": "紧急", "high": "高", "medium": "中", "normal": "普通", "low": "低",
}
_WORKBENCH_TYPE_NAMES = {
    "after_sales": "售后单", "ticket": "工单", "appeal": "申诉", "reconsideration": "复议",
}
_WORKBENCH_MANAGE_PERMISSIONS = {
    "after_sales": "aftersales.manage",
    "ticket": "ticket.manage",
    "appeal": "appeal.manage",
    "reconsideration": "appeal.manage",
}


class _WorkItemDialog(QDialog):
    """编辑内部处理草稿；不会调用任何拼多多生产写接口。"""

    def __init__(self, item: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.item = item
        self.setWindowTitle(f"编辑{_WORKBENCH_TYPE_NAMES.get(item.get('resource_type'), '售后')}处理草稿")
        self.setMinimumSize(720, 680)

        root = QVBoxLayout(self)
        notice = QLabel(
            f"{item.get('external_id')} · 以下内容只保存在本系统。退款、举证、工单回复、申诉和复议不会自动提交拼多多。"
        )
        notice.setWordWrap(True)
        notice.setStyleSheet("background:#fff8e8;color:#7a4d00;border:1px solid #efd49b;border-radius:8px;padding:10px")
        root.addWidget(notice)

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.stage_combo = QComboBox()
        for value, label in _WORKBENCH_STAGE_NAMES.items():
            self.stage_combo.addItem(label, value)
        self.stage_combo.setCurrentIndex(max(0, self.stage_combo.findData(item.get("workflow_status") or "new")))
        form.addRow("处理阶段", self.stage_combo)

        self.priority_combo = QComboBox()
        self.priority_combo.addItem("自动计算", None)
        for value, label in _WORKBENCH_PRIORITY_NAMES.items():
            self.priority_combo.addItem(label, value)
        priority_index = self.priority_combo.findData(item.get("priority_override"))
        self.priority_combo.setCurrentIndex(max(0, priority_index))
        form.addRow("人工优先级", self.priority_combo)

        self.assignee_edit = QLineEdit(str(item.get("assignee") or ""))
        self.assignee_edit.setMaxLength(120)
        form.addRow("负责人", self.assignee_edit)

        self.next_action_edit = QLineEdit(str(item.get("next_action") or item.get("suggested_action") or ""))
        self.next_action_edit.setMaxLength(500)
        form.addRow("下一步动作", self.next_action_edit)

        self.draft_edit = QPlainTextEdit(str(item.get("draft_text") or ""))
        self.draft_edit.setPlaceholderText("填写处理说明、工单回复、申诉或复议草稿；仅供内部复核。")
        self.draft_edit.setMaximumBlockCount(300)
        form.addRow("处理草稿", self.draft_edit)

        self.note_edit = QPlainTextEdit(str(item.get("internal_note") or ""))
        self.note_edit.setPlaceholderText("内部协作备注，不会展示给买家或平台。")
        self.note_edit.setMaximumHeight(100)
        form.addRow("内部备注", self.note_edit)

        evidence_box = QWidget()
        evidence_layout = QVBoxLayout(evidence_box)
        evidence_layout.setContentsMargins(0, 0, 0, 0)
        self.evidence_list = QListWidget()
        self.evidence_list.setMinimumHeight(150)
        for entry in item.get("evidence_checklist") or []:
            self._append_evidence(str(entry.get("label") or ""), bool(entry.get("checked")))
        evidence_layout.addWidget(self.evidence_list)
        add_row = QHBoxLayout()
        self.evidence_edit = QLineEdit()
        self.evidence_edit.setPlaceholderText("补充举证项")
        add_button = QPushButton("添加")
        add_button.clicked.connect(self._add_evidence)
        self.evidence_edit.returnPressed.connect(self._add_evidence)
        add_row.addWidget(self.evidence_edit, 1)
        add_row.addWidget(add_button)
        evidence_layout.addLayout(add_row)
        form.addRow("举证清单", evidence_box)
        root.addLayout(form, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存内部处理记录")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _append_evidence(self, label: str, checked: bool = False):
        label = label.strip()[:200]
        if not label or self.evidence_list.count() >= 20:
            return
        entry = QListWidgetItem(label)
        entry.setFlags(entry.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        entry.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.evidence_list.addItem(entry)

    def _add_evidence(self):
        label = self.evidence_edit.text().strip()
        if label:
            existing = {self.evidence_list.item(i).text() for i in range(self.evidence_list.count())}
            if label not in existing:
                self._append_evidence(label)
            self.evidence_edit.clear()

    def payload(self) -> Dict[str, Any]:
        evidence = [
            {
                "label": self.evidence_list.item(i).text(),
                "checked": self.evidence_list.item(i).checkState() == Qt.CheckState.Checked,
            }
            for i in range(self.evidence_list.count())
        ]
        return {
            "workflow_status": self.stage_combo.currentData(),
            "priority_override": self.priority_combo.currentData(),
            "assignee": self.assignee_edit.text().strip() or None,
            "next_action": self.next_action_edit.text().strip() or None,
            "draft_text": self.draft_edit.toPlainText().strip()[:12000] or None,
            "internal_note": self.note_edit.toPlainText().strip()[:12000] or None,
            "evidence_checklist": evidence,
        }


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
            self.signals.finished.emit(self.fn())
        except Exception as exc:  # UI boundary: convert to a short operator-facing error
            self.signals.failed.emit(str(exc)[:500])


class _CommercePage(QFrame):
    merchant_base = "https://mms.pinduoduo.com"

    def __init__(self, object_name: str, title: str, subtitle: str, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.api_client = api_client or operations_api
        self.setObjectName(object_name)
        self.title_text = title
        self.subtitle_text = subtitle
        self._workers: set[_Worker] = set()
        self._all_rows: List[Dict[str, Any]] = []
        self._setup_shell()

    def _setup_shell(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(14)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        title = SubtitleLabel(self.title_text)
        title.setFont(QFont("PingFang SC", 20, QFont.Weight.DemiBold))
        titles.addWidget(title)
        subtitle = QLabel(self.subtitle_text)
        subtitle.setStyleSheet("color:#64748b;font-size:12px")
        subtitle.setWordWrap(True)
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch()
        self.official_btn = PushButton("打开拼多多官方后台")
        self.official_btn.clicked.connect(self.open_official)
        head.addWidget(self.official_btn)
        self.sync_btn = PrimaryPushButton("安全同步")
        self.sync_btn.clicked.connect(self.sync_current)
        head.addWidget(self.sync_btn)
        root.addLayout(head)

        safety = QLabel("生产操作保护：当前仅同步脱敏只读数据。退款同意/拒绝、举证、申诉、复议提交必须在官方后台二次确认。")
        safety.setWordWrap(True)
        safety.setStyleSheet("background:#fff8e8;color:#7a4d00;border:1px solid #efd49b;border-radius:8px;padding:10px 12px")
        root.addWidget(safety)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("店铺"))
        self.shop_combo = QComboBox()
        self.shop_combo.setMinimumWidth(220)
        self.shop_combo.currentIndexChanged.connect(self.refresh)
        controls.addWidget(self.shop_combo)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索单号、商品、原因或状态")
        self.search.textChanged.connect(self.apply_filter)
        controls.addWidget(self.search, 1)
        self.count_label = QLabel("0 条")
        self.count_label.setStyleSheet("color:#64748b")
        controls.addWidget(self.count_label)
        root.addLayout(controls)

        self.content_layout = QVBoxLayout()
        root.addLayout(self.content_layout, 1)
        self._load_shops()

    def _load_shops(self):
        current = self.shop_combo.currentData()
        self.shop_combo.blockSignals(True)
        self.shop_combo.clear()
        self.shop_combo.addItem("全部店铺", "")
        seen = set()
        try:
            payload = self.api_client.get("/api/shops", timeout=15)
            rows = payload.get("items") or []
        except OperationsAPIError as exc:
            rows = []
            self.count_label.setText(str(exc)) if hasattr(self, "count_label") else None
        for row in rows:
            shop_id = str(row.get("shop_id") or "")
            if not shop_id or shop_id in seen:
                continue
            seen.add(shop_id)
            self.shop_combo.addItem(str(row.get("shop_name") or shop_id), shop_id)
        if current:
            idx = self.shop_combo.findData(current)
            if idx >= 0:
                self.shop_combo.setCurrentIndex(idx)
        elif self.shop_combo.count() > 1:
            self.shop_combo.setCurrentIndex(1)
        self.shop_combo.blockSignals(False)

    def selected_shop(self) -> str:
        return str(self.shop_combo.currentData() or "")

    def _list(self, path: str, **params) -> List[Dict[str, Any]]:
        params = {key: value for key, value in params.items() if value not in (None, "")}
        try:
            payload = self.api_client.get(path, params=params, timeout=30)
            return list(payload.get("items") or [])
        except OperationsAPIError as exc:
            InfoBar.error(title="数据加载失败", content=str(exc), parent=self.window(), duration=5000)
            return []

    def _start_worker(self, fn: Callable[[], Dict[str, Any]]):
        worker = _Worker(fn)
        self._workers.add(worker)
        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("正在安全同步…")

        def done(result: Dict[str, Any]):
            self._workers.discard(worker)
            self.sync_btn.setEnabled(True)
            self.sync_btn.setText("安全同步")
            self.refresh()
            InfoBar.success(
                title="同步完成",
                content=f"获取 {result.get('fetched', 0)} 条，保存 {result.get('stored', 0)} 条",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3500,
                parent=self.window(),
            )

        def failed(message: str):
            self._workers.discard(worker)
            self.sync_btn.setEnabled(True)
            self.sync_btn.setText("重试同步")
            InfoBar.error(
                title="同步失败",
                content=message,
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=5500,
                parent=self.window(),
            )

        worker.signals.finished.connect(done)
        worker.signals.failed.connect(failed)
        QThreadPool.globalInstance().start(worker)

    def apply_filter(self):
        query = self.search.text().strip().lower()
        rows = self._all_rows if not query else [row for row in self._all_rows if query in self.searchable(row).lower()]
        self.populate(rows)
        self.count_label.setText(f"{len(rows)} 条")

    @staticmethod
    def searchable(row: Dict[str, Any]) -> str:
        return " ".join(str(value or "") for value in row.values())

    def make_table(self, headers: List[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        table.setStyleSheet("QTableWidget{background:white;border:1px solid #e5e7eb;border-radius:9px;gridline-color:#eef0f3} QHeaderView::section{background:#f8fafc;padding:8px;border:0;border-bottom:1px solid #e5e7eb}")
        return table

    @staticmethod
    def fill_table(table: QTableWidget, rows: List[List[Any]]):
        table.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, value in enumerate(values):
                item = QTableWidgetItem(str(value if value not in (None, "") else "—"))
                item.setToolTip(item.text())
                table.setItem(r, c, item)
            table.setRowHeight(r, 40)
        table.resizeColumnsToContents()

    def open_official(self):
        QDesktopServices.openUrl(QUrl(self.merchant_base + self.official_route()))

    # implemented by concrete pages
    def official_route(self) -> str: raise NotImplementedError
    def refresh(self): raise NotImplementedError
    def populate(self, rows: List[Dict[str, Any]]): raise NotImplementedError
    def sync_current(self): raise NotImplementedError


class OrdersUI(_CommercePage):
    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__("订单中心", "订单中心", "订单、履约、物流和售后关联的统一只读运营视图。", parent, api_client)
        self.table = self.make_table(["订单号 / 买家", "商品", "金额", "状态", "物流", "下单时间", "同步时间"])
        self.content_layout.addWidget(self.table)
        self.sync_btn.setVisible(self.api_client.has_permission("order.sync"))
        self.refresh()

    def official_route(self) -> str:
        return "/orders/list"

    def list_orders(self) -> List[Dict[str, Any]]:
        return self._list("/api/orders", shop_id=self.selected_shop(), limit=1000)

    def refresh(self):
        self._all_rows = self.list_orders()
        self.apply_filter()

    def populate(self, rows):
        self.fill_table(self.table, [[
            f"{x['external_id']}\n{x.get('buyer_alias') or '买家已脱敏'}",
            f"{x.get('goods_name') or '—'}\n{x.get('goods_spec') or ''}",
            f"{_money(x.get('goods_amount'))}\n运费 {_money(x.get('shipping_amount'))}",
            _display_with_code(
                x,
                ('status_display', 'fulfillment_status_display'),
                ('status', 'fulfillment_status'),
            ),
            f"{_display_with_code(x, ('shipping_status_display', 'delivery_status_display'), ('shipping_status', 'delivery_status'))}\n{x.get('tracking_number') or ''}",
            _time(x.get('ordered_at')),
            _time(x.get('synced_at')),
        ] for x in rows])

    def sync_current(self):
        shop_id = self.selected_shop()
        if not shop_id:
            InfoBar.warning(title="请选择店铺", content="真实同步必须限定到一个店铺", parent=self.window(), duration=3000)
            return

        try:
            self.api_client.require_permission("order.sync")
        except OperationsAPIError as exc:
            QMessageBox.warning(self.window(), "无权同步订单", str(exc))
            return

        def work():
            return self.api_client.post(
                "/api/orders/sync",
                json={"shop_id": shop_id, "page_size": 50, "pages": 1}, timeout=180,
            )

        self._start_worker(work)


class AfterSalesCenterUI(_CommercePage):
    tab_specs = (
        ("cases", "售后单", "aftersales.read"),
        ("tickets", "工单", "ticket.read"),
        ("appeals", "申诉", "appeal.read"),
        ("reconsideration", "复议", "appeal.read"),
        ("workbench", "处理台", ("aftersales.read", "ticket.read", "appeal.read")),
    )

    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__("售后中心", "售后中心", "售后单、平台工单、申诉与复议队列；突出处理时限、举证和处罚风险。", parent, api_client)
        self.tabs = QTabWidget()
        self.tables: Dict[str, QTableWidget] = {
            "cases": self.make_table(["售后单 / 订单", "商品与原因", "退款金额", "状态", "处理时限", "可用动作"]),
            "tickets": self.make_table(["工单 / 订单", "问题", "业务域", "状态", "处罚风险", "处理时限"]),
            "appeals": self.make_table(["申诉 / 订单", "原因", "可申诉金额", "预检", "举证", "截止时间"]),
            "reconsideration": self.make_table(["复议 / 订单", "原因", "可申诉金额", "预检", "举证", "截止时间"]),
            "workbench": self.make_table(["优先级", "类型 / 单号", "事项", "状态 / 时限", "举证进度", "处理阶段", "负责人", "下一步", "操作"]),
        }
        self.visible_tab_keys: List[str] = []
        for key, title, permission in self.tab_specs:
            permissions = (permission,) if isinstance(permission, str) else permission
            if not any(self.api_client.has_permission(item) for item in permissions):
                continue
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(0, 8, 0, 0)
            layout.addWidget(self.tables[key])
            self.tabs.addTab(page, title)
            self.visible_tab_keys.append(key)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.content_layout.addWidget(self.tabs)
        self._update_toolbar()
        if self.visible_tab_keys:
            self.refresh()

    def current_key(self) -> str:
        if not self.visible_tab_keys:
            return ""
        index = self.tabs.currentIndex()
        return self.visible_tab_keys[index] if 0 <= index < len(self.visible_tab_keys) else self.visible_tab_keys[0]

    def _tab_changed(self, _index=None):
        self.search.clear()
        self._update_toolbar()
        self.refresh()

    def _update_toolbar(self):
        key = self.current_key()
        if not key:
            self.sync_btn.setVisible(False)
            self.official_btn.setVisible(False)
            return
        permission = {
            "cases": "aftersales.manage", "tickets": "ticket.manage",
            "appeals": "appeal.manage", "reconsideration": "appeal.manage",
        }.get(key)
        self.sync_btn.setVisible(key != "workbench" and bool(permission and self.api_client.has_permission(permission)))
        self.official_btn.setVisible(key != "workbench")

    def official_route(self) -> str:
        return {
            "cases": "/aftersales/aftersale_list",
            "tickets": "/aftersales/work_order/list",
            "appeals": "/orders/appeals/aftersale/order",
            "reconsideration": "/orders/appeals/aftersale/order",
            "workbench": "/aftersales/aftersale_list",
        }[self.current_key()]

    def refresh(self):
        key, shop_id = self.current_key(), self.selected_shop()
        if key == "cases":
            self._all_rows = self.list_after_sales(shop_id)
        elif key == "tickets":
            self._all_rows = self.list_work_orders(shop_id)
        elif key == "workbench":
            self._all_rows = self.list_workbench(shop_id)
        else:
            self._all_rows = self.list_appeals(
                shop_id, "reconsideration" if key == "reconsideration" else "aftersales"
            )
        self.apply_filter()

    def list_after_sales(self, shop_id: str = "") -> List[Dict[str, Any]]:
        return self._list("/api/aftersales", shop_id=shop_id, limit=1000)

    def list_work_orders(self, shop_id: str = "") -> List[Dict[str, Any]]:
        return self._list("/api/work-orders", shop_id=shop_id, limit=1000)

    def list_appeals(self, shop_id: str = "", kind: str = "aftersales") -> List[Dict[str, Any]]:
        return self._list("/api/appeals", shop_id=shop_id, kind=kind, limit=1000)

    def list_workbench(self, shop_id: str = "") -> List[Dict[str, Any]]:
        return self._list("/api/commerce/workbench", shop_id=shop_id, limit=1000)

    @staticmethod
    def work_item_manage_permission(item: Dict[str, Any]) -> str:
        return _WORKBENCH_MANAGE_PERMISSIONS.get(str(item.get("resource_type") or ""), "aftersales.manage")

    def populate(self, rows):
        key, table = self.current_key(), self.tables[self.current_key()]
        if key == "cases":
            values = [[
                f"{x['external_id']}\n订单 {x.get('order_id') or '—'}",
                f"{x.get('goods_name') or x.get('title') or '—'}\n{x.get('type_name') or ''} · {x.get('reason') or '未提供原因'}",
                f"{_money(x.get('refund_amount'))}\n订单 {_money(x.get('order_amount'))}",
                _display_with_code(x, ('status_display',), ('status',)),
                _deadline(x.get('deadline_at')),
                "、".join(x.get('available_actions') or []) or "—",
            ] for x in rows]
        elif key == "tickets":
            values = [[
                f"{x['external_id']}\n订单 {x.get('order_id') or '—'}",
                f"{x.get('title') or x.get('problem_type') or '—'}\n{x.get('problem_type') or ''}",
                _display_with_code(
                    x,
                    ('service_domain_display', 'business_type_display'),
                    ('service_domain', 'business_type'),
                ),
                _display_with_code(x, ('status_display', 'display_status'), ('status',)),
                "存在处罚" if x.get('punished') else "未标记处罚",
                _deadline(x.get('deadline_at')),
            ] for x in rows]
        elif key == "workbench":
            values = [[
                f"{_WORKBENCH_PRIORITY_NAMES.get(x.get('priority'), x.get('priority') or '普通')}\n风险分 {int(x.get('priority_score') or 0)}",
                f"{_WORKBENCH_TYPE_NAMES.get(x.get('resource_type'), x.get('resource_type'))}\n{x.get('external_id')}\n订单 {x.get('order_id') or '—'}",
                f"{x.get('title') or '—'}\n{x.get('reason') or '未提供原因'}",
                f"{x.get('source_status') or '未知'}\n{_deadline(x.get('deadline_at'))}",
                f"{int(x.get('evidence_completed') or 0)} / {int(x.get('evidence_total') or 0)}",
                _WORKBENCH_STAGE_NAMES.get(x.get('workflow_status'), x.get('workflow_status') or '待处理'),
                x.get('assignee') or "未分配",
                x.get('next_action') or x.get('suggested_action') or "—",
                "",
            ] for x in rows]
        else:
            values = [[
                f"{x['external_id']}\n订单 {x.get('order_id') or '—'}",
                x.get('reason') or x.get('after_sales_type'),
                f"货款 {_money(x.get('cargo_appeal_amount'))}\n运费 {_money(x.get('freight_appeal_amount'))}",
                _display_with_code(
                    x,
                    ('status_display', 'after_sales_status_display', 'precheck_result'),
                    ('after_sales_status',),
                ),
                "需要举证" if x.get('evidence_required') else "未标记举证",
                _deadline(x.get('deadline_at')),
            ] for x in rows]
        self.fill_table(table, values)
        if key == "workbench":
            for row_index, item in enumerate(rows):
                can_manage = self.api_client.has_permission(self.work_item_manage_permission(item))
                if not can_manage:
                    table.setItem(row_index, 8, QTableWidgetItem("只读"))
                    continue
                actions = QWidget()
                layout = QHBoxLayout(actions)
                layout.setContentsMargins(2, 2, 2, 2)
                edit_button = QPushButton("编辑草稿")
                edit_button.clicked.connect(lambda _checked=False, current=item: self.edit_work_item(current))
                preview_button = QPushButton("安全预览")
                preview_button.clicked.connect(lambda _checked=False, current=item: self.preview_work_item(current))
                layout.addWidget(edit_button)
                layout.addWidget(preview_button)
                table.setCellWidget(row_index, 8, actions)
                table.setRowHeight(row_index, 68)

    def edit_work_item(self, item: Dict[str, Any]):
        try:
            self.api_client.require_permission(self.work_item_manage_permission(item))
        except OperationsAPIError as exc:
            QMessageBox.warning(self.window(), "无权编辑处理草稿", str(exc))
            return
        dialog = _WorkItemDialog(item, self.window())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            payload = {
                "shop_id": str(item.get("shop_id")),
                "resource_type": str(item.get("resource_type")),
                "external_id": str(item.get("external_id")),
                **dialog.payload(),
            }
            self.api_client.put("/api/commerce/workbench", json=payload, timeout=30)
            self.refresh()
            InfoBar.success(
                title="已保存内部处理记录",
                content="草稿、负责人和举证状态已保存；未向拼多多提交任何操作。",
                parent=self.window(), duration=3500,
            )
        except Exception as exc:
            QMessageBox.critical(self.window(), "保存失败", str(exc)[:500])

    def preview_work_item(self, item: Dict[str, Any]):
        try:
            self.api_client.require_permission(self.work_item_manage_permission(item))
            result = self.api_client.post(
                "/api/commerce/workbench/preview",
                json={
                    "shop_id": str(item.get("shop_id")),
                    "resource_type": str(item.get("resource_type")),
                    "external_id": str(item.get("external_id")),
                    "action_type": "official_review",
                }, timeout=30,
            )
        except Exception as exc:
            answer = QMessageBox.warning(
                self.window(), "无法生成安全预览", f"{str(exc)[:500]}\n\n是否返回编辑内部草稿？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.edit_work_item(item)
            return

        blockers = result.get("blocking_reasons") or []
        if blockers:
            answer = QMessageBox.warning(
                self.window(), "安全预览未通过",
                "当前不能转官方后台处理：\n• " + "\n• ".join(str(x) for x in blockers)
                + "\n\n生产写操作始终保持关闭。是否返回编辑？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.edit_work_item(item)
            return

        preview_key = str(result.get("preview_key") or "")[:12]
        answer = QMessageBox.question(
            self.window(), "安全预览已生成",
            f"草稿与举证清单已通过内部预检。\n预览键：{preview_key}…\n\n"
            "系统不会自动提交。是否打开拼多多官方后台，由人工核对并二次确认？",
            QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Open:
            QDesktopServices.openUrl(QUrl(str(result.get("official_url") or "")))
        self.refresh()

    def sync_current(self):
        shop_id, key = self.selected_shop(), self.current_key()
        if key == "workbench":
            return
        if not shop_id:
            InfoBar.warning(title="请选择店铺", content="真实同步必须限定到一个店铺", parent=self.window(), duration=3000)
            return

        endpoint, permission = {
            "cases": ("/api/aftersales/sync", "aftersales.manage"),
            "tickets": ("/api/work-orders/sync", "ticket.manage"),
            "appeals": ("/api/appeals/sync", "appeal.manage"),
            "reconsideration": ("/api/appeals/sync", "appeal.manage"),
        }[key]
        try:
            self.api_client.require_permission(permission)
        except OperationsAPIError as exc:
            QMessageBox.warning(self.window(), "无权同步当前队列", str(exc))
            return
        payload = {"shop_id": shop_id, "page_size": 50, "pages": 1}
        if key in {"appeals", "reconsideration"}:
            payload["appeal_kind"] = "reconsideration" if key == "reconsideration" else "aftersales"

        def work():
            return self.api_client.post(endpoint, json=payload, timeout=180)

        self._start_worker(work)
