"""智能会话：三栏会话工作台（会话列表 / 聊天记录 / 客户上下文）。

左栏按买家聚合的会话线程（历史咨询归并），中栏完整聊天记录与人工回复，
右栏为客户信息、最近订单、推荐回答(FAQ)、会话小结与 SLA 服务状态。
数据全部来自本机运营 API，不在 UI 层拼造任何数据。
"""

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    InfoBar,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
)

from core.operations_api import OperationsAPIClient, operations_api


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


def _fmt_time(value: Any, fmt: str = "%m-%d %H:%M") -> str:
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(str(value)).strftime(fmt)
    except ValueError:
        return str(value)


def _fmt_ms(ms: Any) -> str:
    if ms is None:
        return "—"
    try:
        ms = float(ms)
    except (TypeError, ValueError):
        return "—"
    return f"{ms / 1000:.1f}秒" if ms < 60000 else f"{ms / 60000:.1f}分"


def _fmt_cents(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"¥{int(value) / 100:.2f}"
    except (TypeError, ValueError):
        return "—"


_STATUS_TEXT = {
    "received": "待处理",
    "processing": "处理中",
    "replied": "已回复",
    "transferred": "已转人工",
    "failed": "AI失败",
    "ignored": "已忽略",
}
_STATUS_COLOR = {
    "received": "#d97706",
    "processing": "#2563eb",
    "replied": "#16a34a",
    "transferred": "#7c3aed",
    "failed": "#dc2626",
    "ignored": "#94a3b8",
}


class _ThreadItemWidget(QWidget):
    """左栏会话条目：昵称 + 时间 / 最后消息预览 + 待处理徽标。"""

    def __init__(self, thread: Dict[str, Any], parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(3)

        top = QHBoxLayout()
        name = QLabel(str(thread.get("buyer") or "未知买家")[:16])
        name.setStyleSheet("font-weight:600; font-size:13px; color:#0f172a; border:none;")
        top.addWidget(name)
        top.addStretch()
        when = QLabel(_fmt_time(thread.get("last_received_at"), "%m-%d %H:%M"))
        when.setStyleSheet("color:#94a3b8; font-size:11px; border:none;")
        top.addWidget(when)
        layout.addLayout(top)

        bottom = QHBoxLayout()
        preview_source = thread.get("last_content") or thread.get("last_reply") or ""
        preview = QLabel(str(preview_source).replace("\n", " ")[:26] or "（无文本）")
        preview.setStyleSheet("color:#64748b; font-size:12px; border:none;")
        bottom.addWidget(preview, 1)
        status = str(thread.get("last_status") or "")
        attention = int(thread.get("attention_count") or 0)
        if attention:
            badge = QLabel(str(attention))
            badge.setFixedHeight(16)
            badge.setMinimumWidth(16)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setStyleSheet(
                "background:#dc2626; color:white; border-radius:8px; font-size:10px; padding:0 4px;"
            )
            bottom.addWidget(badge)
        else:
            tag = QLabel(_STATUS_TEXT.get(status, status or "—"))
            tag.setStyleSheet(f"color:{_STATUS_COLOR.get(status, '#94a3b8')}; font-size:11px; border:none;")
            bottom.addWidget(tag)
        layout.addLayout(bottom)

        shop = QLabel(f"店铺 {thread.get('shop_id')} · 共{thread.get('message_count', 0)}条")
        shop.setStyleSheet("color:#b6c0cd; font-size:10px; border:none;")
        layout.addWidget(shop)


class ConversationsUI(QFrame):
    """智能会话主界面。"""

    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("智能会话")
        self.api_client = api_client or operations_api
        self.can_reply = self.api_client.has_permission("conversation.reply")

        self._workers: set[_Worker] = set()
        self._threads: List[Dict[str, Any]] = []
        self._messages: List[Dict[str, Any]] = []
        self._current_key: Optional[tuple[str, str]] = None
        self._loading_threads = False

        self.setup_ui()
        self.refresh_threads()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._periodic_refresh)
        self.timer.start(5000)

    # ---------- UI 构建 ----------

    def setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(12)

        head = QHBoxLayout()
        title_col = QVBoxLayout()
        title = SubtitleLabel("智能会话")
        title.setFont(QFont("PingFang SC", 20, QFont.Weight.DemiBold))
        title_col.addWidget(title)
        title_col.addWidget(CaptionLabel("按买家聚合会话，历史咨询、订单、推荐回答与 SLA 一屏可见"))
        head.addLayout(title_col)
        head.addStretch()
        self.search = LineEdit()
        self.search.setPlaceholderText("搜索买家或消息内容")
        self.search.setMinimumWidth(200)
        self.search.textChanged.connect(self._rebuild_thread_list)
        head.addWidget(self.search)
        self.status_filter = ComboBox()
        self.status_filter.addItems(["全部会话", "待处理", "已回复", "已转人工", "AI失败"])
        self.status_filter.currentIndexChanged.connect(self._rebuild_thread_list)
        head.addWidget(self.status_filter)
        refresh_btn = PushButton("刷新")
        refresh_btn.clicked.connect(self.refresh_all)
        head.addWidget(refresh_btn)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._build_left_panel())
        body.addWidget(self._build_center_panel(), 1)
        body.addWidget(self._build_right_panel())
        root.addLayout(body, 1)

    def _build_left_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("threadPanel")
        panel.setFixedWidth(280)
        # QLabel 继承自 QFrame，选择器必须按 objectName 限定，否则边框会渗透到所有子标签
        panel.setStyleSheet("QFrame#threadPanel{background:#fff; border:1px solid #e4e6eb; border-radius:10px;}")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QLabel("会话列表")
        header.setStyleSheet("font-weight:600; padding:10px 12px; border:none; border-bottom:1px solid #eef0f3; color:#0f172a;")
        layout.addWidget(header)
        self.thread_list = QListWidget()
        self.thread_list.setStyleSheet(
            "QListWidget{border:none; background:transparent;}"
            "QListWidget::item{border-bottom:1px solid #f1f5f9; padding:0;}"
            "QListWidget::item:selected{background:#eff6ff; border-left:3px solid #2563eb;}"
        )
        self.thread_list.currentItemChanged.connect(self._on_thread_selected)
        layout.addWidget(self.thread_list, 1)
        self.thread_count = CaptionLabel("0 个会话")
        self.thread_count.setStyleSheet("padding:8px 12px; color:#94a3b8;")
        layout.addWidget(self.thread_count)
        return panel

    def _build_center_panel(self) -> QWidget:
        panel = QFrame()
        panel.setStyleSheet("QFrame#chatPanel{background:#f7f8fa; border:1px solid #e4e6eb; border-radius:10px;}")
        panel.setObjectName("chatPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.chat_header = QLabel("请选择左侧会话")
        self.chat_header.setStyleSheet("font-weight:600; padding:10px 14px; border-bottom:1px solid #eef0f3; background:#fff; border-top-left-radius:10px; border-top-right-radius:10px; color:#0f172a;")
        layout.addWidget(self.chat_header)

        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setStyleSheet("QScrollArea{border:none; background:transparent;}")
        self.chat_body = QWidget()
        self.chat_body.setStyleSheet("background:transparent;")
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setContentsMargins(16, 12, 16, 12)
        self.chat_layout.setSpacing(8)
        self.chat_layout.addStretch()
        self.chat_scroll.setWidget(self.chat_body)
        layout.addWidget(self.chat_scroll, 1)

        # 推荐回复 chips（来自 FAQ 推荐，点击填入输入框）
        self.chips_bar = QWidget()
        self.chips_bar.setStyleSheet("background:#fff; border-top:1px solid #eef0f3;")
        self.chips_layout = QHBoxLayout(self.chips_bar)
        self.chips_layout.setContentsMargins(12, 6, 12, 6)
        self.chips_layout.setSpacing(8)
        self.chips_layout.addStretch()
        self.chips_bar.setVisible(False)
        layout.addWidget(self.chips_bar)

        input_bar = QWidget()
        input_bar.setStyleSheet("background:#fff; border-top:1px solid #eef0f3; border-bottom-left-radius:10px; border-bottom-right-radius:10px;")
        input_layout = QHBoxLayout(input_bar)
        input_layout.setContentsMargins(12, 10, 12, 10)
        input_layout.setSpacing(10)
        self.input_edit = QPlainTextEdit()
        self.input_edit.setFixedHeight(64)
        self.input_edit.setPlaceholderText(
            "输入人工回复内容…" if self.can_reply else "当前角色没有回复权限，仅可查看会话"
        )
        self.input_edit.setEnabled(self.can_reply)
        self.input_edit.setStyleSheet("QPlainTextEdit{border:1px solid #e4e6eb; border-radius:8px; padding:6px; background:#fff;}")
        input_layout.addWidget(self.input_edit, 1)
        btn_col = QVBoxLayout()
        btn_col.setSpacing(6)
        self.transfer_btn = PushButton("转人工")
        self.transfer_btn.setEnabled(False)
        self.transfer_btn.clicked.connect(self.transfer_current)
        btn_col.addWidget(self.transfer_btn)
        self.send_btn = PrimaryPushButton("发送")
        self.send_btn.setEnabled(False)
        self.send_btn.clicked.connect(self.send_reply)
        btn_col.addWidget(self.send_btn)
        input_layout.addLayout(btn_col)
        layout.addWidget(input_bar)
        return panel

    def _build_right_panel(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setFixedWidth(320)
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea{border:none; background:transparent;}")
        container = QWidget()
        container.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.customer_card = self._make_card(layout, "客户信息")
        self.orders_card = self._make_card(layout, "最近订单")
        self.faq_card = self._make_card(layout, "推荐回答（FAQ）")
        self.summary_card = self._make_card(layout, "会话小结")
        self.sla_card = self._make_card(layout, "SLA 服务状态")
        for card in (self.customer_card, self.orders_card, self.faq_card, self.summary_card, self.sla_card):
            card.setText("请选择左侧会话")
        layout.addStretch()
        scroll.setWidget(container)
        return scroll

    @staticmethod
    def _make_card(parent_layout: QVBoxLayout, title: str) -> QLabel:
        frame = QFrame()
        frame.setObjectName("contextCard")
        frame.setStyleSheet("QFrame#contextCard{background:#fff; border:1px solid #e4e6eb; border-radius:10px;}")
        v = QVBoxLayout(frame)
        v.setContentsMargins(14, 10, 14, 12)
        v.setSpacing(6)
        head = QLabel(title)
        head.setStyleSheet("font-weight:600; color:#0f172a; border:none; font-size:13px;")
        v.addWidget(head)
        body = QLabel()
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet("color:#475569; font-size:12px; border:none; line-height:150%;")
        v.addWidget(body)
        parent_layout.addWidget(frame)
        return body

    # ---------- 数据加载 ----------

    def _spawn(self, fn: Callable[[], Dict[str, Any]], on_done: Callable[[dict], None], on_fail: Optional[Callable[[str], None]] = None):
        worker = _Worker(fn)
        self._workers.add(worker)

        def _done(payload: dict):
            self._workers.discard(worker)
            on_done(payload)

        def _fail(message: str):
            self._workers.discard(worker)
            if on_fail:
                on_fail(message)

        worker.signals.finished.connect(_done)
        worker.signals.failed.connect(_fail)
        QThreadPool.globalInstance().start(worker)

    def _periodic_refresh(self):
        self.refresh_threads()
        if self._current_key:
            self.refresh_messages(scroll_to_bottom=False)

    def refresh_all(self):
        self.refresh_threads()
        if self._current_key:
            self.refresh_messages()
            self.refresh_context()

    def refresh_threads(self):
        if self._loading_threads:
            return
        self._loading_threads = True

        def fetch():
            return self.api_client.get("/api/conversations/threads", params={"limit": 200}, timeout=15) or {}

        def done(payload: dict):
            self._loading_threads = False
            self._threads = list(payload.get("items") or [])
            self._rebuild_thread_list()

        def fail(_msg: str):
            self._loading_threads = False

        self._spawn(fetch, done, fail)

    def _filtered_threads(self) -> List[Dict[str, Any]]:
        keyword = self.search.text().strip().lower()
        mode = self.status_filter.currentIndex()
        result = []
        for t in self._threads:
            if mode == 1 and not t.get("attention_count"):
                continue
            if mode == 2 and t.get("last_status") != "replied":
                continue
            if mode == 3 and t.get("last_status") != "transferred":
                continue
            if mode == 4 and t.get("last_status") != "failed":
                continue
            if keyword:
                blob = f"{t.get('buyer') or ''} {t.get('last_content') or ''} {t.get('last_reply') or ''}".lower()
                if keyword not in blob:
                    continue
            result.append(t)
        return result

    def _rebuild_thread_list(self):
        threads = self._filtered_threads()
        selected = self._current_key
        self.thread_list.blockSignals(True)
        self.thread_list.clear()
        restored_row = -1
        for i, t in enumerate(threads):
            key = (str(t.get("shop_id")), str(t.get("buyer_uid")))
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, t)
            item.setSizeHint(_ThreadItemWidget(t).sizeHint())
            self.thread_list.addItem(item)
            self.thread_list.setItemWidget(item, _ThreadItemWidget(t))
            if key == selected:
                restored_row = i
        if restored_row >= 0:
            self.thread_list.setCurrentRow(restored_row)
        self.thread_list.blockSignals(False)
        self.thread_count.setText(f"{len(threads)} 个会话")
        if selected and restored_row < 0:
            # 当前选中的会话被筛掉，仅保留中/右栏内容，不强行切换
            pass

    def _on_thread_selected(self, current: Optional[QListWidgetItem], _previous=None):
        if current is None:
            return
        thread = current.data(Qt.ItemDataRole.UserRole) or {}
        key = (str(thread.get("shop_id")), str(thread.get("buyer_uid")))
        if key == self._current_key:
            return
        self._current_key = key
        self.chat_header.setText(
            f"{thread.get('buyer') or '未知买家'} · 店铺 {thread.get('shop_id')} · 共 {thread.get('message_count', 0)} 条消息"
        )
        self._clear_chat("加载会话历史中…")
        for card in (self.customer_card, self.orders_card, self.faq_card, self.summary_card, self.sla_card):
            card.setText("加载中…")
        self.refresh_messages()
        self.refresh_context()

    def refresh_messages(self, scroll_to_bottom: bool = True):
        key = self._current_key
        if not key:
            return
        shop_id, buyer_uid = key

        def fetch():
            return self.api_client.get(
                "/api/conversations/thread",
                params={"shop_id": shop_id, "buyer_uid": buyer_uid, "limit": 500},
                timeout=15,
            ) or {}

        def done(payload: dict):
            if self._current_key != key:
                return
            items = list(payload.get("items") or [])
            if items != self._messages:
                self._messages = items
                self._render_messages(scroll_to_bottom=True)
            elif scroll_to_bottom:
                self._render_messages(scroll_to_bottom=True)
            has_msg = bool(self._messages)
            self.send_btn.setEnabled(self.can_reply and has_msg)
            self.transfer_btn.setEnabled(self.can_reply and has_msg)

        self._spawn(fetch, done)

    def refresh_context(self):
        key = self._current_key
        if not key:
            return
        shop_id, buyer_uid = key

        def fetch():
            return self.api_client.get(
                "/api/conversations/context",
                params={"shop_id": shop_id, "buyer_uid": buyer_uid},
                timeout=20,
            ) or {}

        def done(payload: dict):
            if self._current_key != key:
                return
            self._render_context(payload)

        def fail(message: str):
            if self._current_key != key:
                return
            for card in (self.customer_card, self.orders_card, self.faq_card, self.summary_card, self.sla_card):
                card.setText(f"加载失败：{message[:80]}")

        self._spawn(fetch, done, fail)

    # ---------- 中栏渲染 ----------

    def _clear_chat(self, placeholder: str = ""):
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if placeholder:
            tip = QLabel(placeholder)
            tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tip.setStyleSheet("color:#94a3b8; padding:20px; border:none;")
            self.chat_layout.insertWidget(0, tip)

    def _bubble(self, text: str, *, mine: bool, caption: str = "") -> QWidget:
        wrap = QWidget()
        wrap.setStyleSheet("background:transparent;")
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        row = QHBoxLayout()
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setMaximumWidth(430)
        if mine:
            label.setStyleSheet(
                "background:#2563eb; color:white; border-radius:10px; padding:8px 12px; font-size:13px;"
            )
            row.addStretch()
            row.addWidget(label)
        else:
            label.setStyleSheet(
                "background:#fff; color:#0f172a; border:1px solid #e4e6eb; border-radius:10px; padding:8px 12px; font-size:13px;"
            )
            row.addWidget(label)
            row.addStretch()
        v.addLayout(row)
        if caption:
            cap = QLabel(caption)
            cap.setStyleSheet("color:#94a3b8; font-size:10px; border:none;")
            cap.setAlignment(Qt.AlignmentFlag.AlignRight if mine else Qt.AlignmentFlag.AlignLeft)
            v.addWidget(cap)
        return wrap

    def _notice(self, text: str, color: str = "#dc2626") -> QWidget:
        label = QLabel(text)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(f"color:{color}; font-size:11px; padding:2px; border:none;")
        return label

    def _render_messages(self, scroll_to_bottom: bool = True):
        self._clear_chat()
        if not self._messages:
            self._clear_chat("该会话暂无本地消息记录")
            return
        insert_at = self.chat_layout.count() - 1  # keep trailing stretch
        prev_day = None
        widgets: List[QWidget] = []
        for m in self._messages:
            day = str(m.get("received_at") or "")[:10]
            if day and day != prev_day:
                prev_day = day
                widgets.append(self._notice(f"— {day} —", color="#b6c0cd"))
            content = str(m.get("content") or "").strip()
            if content:
                widgets.append(self._bubble(content, mine=False, caption=f"{m.get('buyer')} · {_fmt_time(m.get('received_at'), '%H:%M:%S')}"))
            reply = str(m.get("reply") or "").strip()
            status = str(m.get("status") or "")
            if reply:
                handler = {"ai": "AI", "manual": "人工", "keyword": "关键词"}.get(str(m.get("handler") or ""), m.get("handler") or "")
                widgets.append(self._bubble(reply, mine=True, caption=f"{handler} · {_fmt_time(m.get('replied_at'), '%H:%M:%S')}"))
            elif status == "failed":
                error = str(m.get("error_message") or "").split(":")[0]
                widgets.append(self._notice(f"⚠ AI 未能回复（{error or '需人工处理'}）"))
            elif status == "transferred":
                widgets.append(self._notice("已转人工处理", color="#7c3aed"))
            elif status in {"received", "processing"}:
                widgets.append(self._notice("待处理", color="#d97706"))
        for w in widgets:
            self.chat_layout.insertWidget(insert_at, w)
            insert_at += 1
        if scroll_to_bottom:
            QTimer.singleShot(50, lambda: self.chat_scroll.verticalScrollBar().setValue(self.chat_scroll.verticalScrollBar().maximum()))

    # ---------- 右栏渲染 ----------

    def _render_context(self, payload: Dict[str, Any]):
        customer = payload.get("customer") or {}
        if customer:
            self.customer_card.setText(
                f"<b>{customer.get('buyer') or '未知买家'}</b>（UID {customer.get('buyer_uid')}）<br>"
                f"首次咨询：{_fmt_time(customer.get('first_contact_at'), '%Y-%m-%d %H:%M')}<br>"
                f"最近咨询：{_fmt_time(customer.get('last_contact_at'), '%Y-%m-%d %H:%M')}<br>"
                f"累计消息：{customer.get('total_messages', 0)} 条（今日 {customer.get('today_messages', 0)} 条）<br>"
                f"AI 回复 {customer.get('ai_replied', 0)} · 人工 {customer.get('manual_replied', 0)} · 转人工 {customer.get('transferred', 0)}"
                + (f"<br><span style='color:#dc2626'>待人工处理 {customer.get('pending')} 条</span>" if customer.get("pending") else "")
            )
        else:
            self.customer_card.setText("暂无该买家的本地记录")

        orders = payload.get("recent_orders") or {}
        order_items = list(orders.get("items") or [])
        if order_items:
            prefix = "" if orders.get("matched") else "<span style='color:#d97706'>未匹配到该买家的订单，以下为店铺最近订单：</span><br>"
            lines = []
            for o in order_items[:5]:
                lines.append(
                    f"<b>{str(o.get('goods_name') or '未知商品')[:22]}</b><br>"
                    f"{o.get('status_display') or o.get('status_name') or o.get('status') or '状态未知'}"
                    f" · {_fmt_cents(o.get('goods_amount'))}"
                    f" · {_fmt_time(o.get('ordered_at'), '%m-%d')}"
                )
            self.orders_card.setText(prefix + "<br><br>".join(lines))
        else:
            self.orders_card.setText("暂无订单数据；可在「订单中心」执行同步后关联展示")

        faq = payload.get("faq") or {}
        faq_items = list(faq.get("items") or [])
        self._render_chips(faq_items)
        if faq_items:
            lines = [
                f"<b>{i}. {item.get('title')}</b><br>{str(item.get('content') or '')[:90]}…"
                for i, item in enumerate(faq_items, 1)
            ]
            self.faq_card.setText("<br><br>".join(lines) + "<br><br><span style='color:#94a3b8'>点击输入框上方推荐条可直接引用</span>")
        else:
            self.faq_card.setText("知识库暂无匹配的推荐回答；可在「知识库」补充常见问题")

        summary = payload.get("summary") or {}
        self.summary_card.setText(str(summary.get("text") or "暂无小结").replace("\n", "<br>"))

        sla = payload.get("sla") or {}
        local = sla.get("local") or {}
        parts = [
            "<b>本地（今日）</b><br>"
            f"消息 {local.get('inbound', 0)} · 自动回复率 {local.get('reply_rate') if local.get('reply_rate') is not None else '—'}%"
            f" · 3分钟率 {local.get('three_min_rate') if local.get('three_min_rate') is not None else '—'}%<br>"
            f"平均响应 {_fmt_ms(local.get('avg_response_ms'))} · 转人工 {local.get('transferred', 0)} · 失败 {local.get('failed', 0)}"
        ]
        official = sla.get("official")
        if official:
            rate = official.get("manu_reply_rate_3min")
            threshold = official.get("reply_rate_3min_threshold")
            warn = rate is not None and threshold is not None and rate < threshold
            parts.append(
                "<b>官方口径</b><br>"
                f"3分钟人工回复率 <span style='color:{'#dc2626' if warn else '#16a34a'}'>{rate if rate is not None else '—'}%</span>"
                + (f"（考核线 {threshold}%）" if threshold is not None else "")
                + f"<br>平均人工响应 {_fmt_ms((official.get('artificial_response_time') or 0) * 1000) if official.get('artificial_response_time') is not None else '—'}"
                + (f" · 服务体验分 {round(official['cstmr_serv_score'], 2)}" if official.get("cstmr_serv_score") is not None else "")
                + f"<br><span style='color:#94a3b8'>快照时间 {_fmt_time(official.get('captured_at'), '%m-%d %H:%M')}</span>"
            )
        else:
            parts.append("<span style='color:#94a3b8'>官方服务数据待接入：在「数据洞察 · 服务数据」同步后展示</span>")
        self.sla_card.setText("<br><br>".join(parts))

    def _render_chips(self, faq_items: List[Dict[str, Any]]):
        while self.chips_layout.count() > 1:
            item = self.chips_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        usable = [x for x in faq_items if str(x.get("content") or "").strip()]
        if not usable or not self.can_reply:
            self.chips_bar.setVisible(False)
            return
        for entry in usable[:3]:
            content = str(entry.get("content") or "").strip()
            chip = PushButton(str(entry.get("title") or "推荐回复")[:14])
            chip.setToolTip(content[:300])
            chip.clicked.connect(lambda _=False, text=content: self.input_edit.setPlainText(text))
            self.chips_layout.insertWidget(self.chips_layout.count() - 1, chip)
        self.chips_bar.setVisible(True)

    # ---------- 操作 ----------

    def _latest_message_id(self) -> Optional[int]:
        for m in reversed(self._messages):
            if m.get("id") is not None:
                return int(m["id"])
        return None

    def send_reply(self):
        content = self.input_edit.toPlainText().strip()
        message_id = self._latest_message_id()
        if not content or message_id is None:
            return
        self.send_btn.setEnabled(False)

        def fetch():
            return self.api_client.post(
                "/api/conversations/reply",
                json={"message_id": message_id, "content": content},
                timeout=30,
            ) or {}

        def done(_payload: dict):
            self.input_edit.clear()
            self.send_btn.setEnabled(True)
            InfoBar.success(title="已发送", content="人工回复已发送给买家", parent=self, duration=2500)
            self.refresh_messages()
            self.refresh_context()
            self.refresh_threads()

        def fail(message: str):
            self.send_btn.setEnabled(True)
            InfoBar.error(title="发送失败", content=message[:120], parent=self, duration=4000)

        self._spawn(fetch, done, fail)

    def transfer_current(self):
        message_id = self._latest_message_id()
        if message_id is None:
            return
        self.transfer_btn.setEnabled(False)

        def fetch():
            return self.api_client.post(
                "/api/conversations/transfer",
                json={"message_id": message_id},
                timeout=30,
            ) or {}

        def done(payload: dict):
            self.transfer_btn.setEnabled(True)
            InfoBar.success(
                title="已转接",
                content=f"会话已转接给 {payload.get('target_cs_uid') or '其他客服'}",
                parent=self,
                duration=3000,
            )
            self.refresh_messages()
            self.refresh_threads()

        def fail(message: str):
            self.transfer_btn.setEnabled(True)
            InfoBar.error(title="转接失败", content=message[:120], parent=self, duration=4000)

        self._spawn(fetch, done, fail)
