"""Meta Business Suite 风格的多店客服运营总览。所有数字来自真实本地运营记录。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    ComboBox,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
    SubtitleLabel,
)

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api
from utils.logger_loguru import get_logger

logger = get_logger("DashboardUI")

BG = "#f5f6f8"
CARD = "#ffffff"
TEXT = "#1c1e21"
MUTED = "#65676b"
LINE = "#e4e6eb"
BLUE = "#0866ff"
BLUE_SOFT = "#e7f3ff"
GREEN = "#31a24c"
ORANGE = "#f59e0b"
RED = "#e41e3f"
PURPLE = "#7c3aed"


def font(size=12, bold=False):
    f = QFont()
    f.setFamilies(["PingFang SC", "SF Pro SC", "Helvetica Neue", "Sans Serif"])
    f.setPointSize(size)
    if bold:
        f.setWeight(QFont.Weight.DemiBold)
    return f


def shadow(widget, blur=24, y=4, alpha=16):
    e = QGraphicsDropShadowEffect(widget)
    e.setBlurRadius(blur)
    e.setOffset(0, y)
    e.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(e)


def format_duration(ms: Optional[int]) -> str:
    if ms is None:
        return "—"
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f}秒"
    return f"{seconds / 60:.1f}分钟"


def format_pct(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:.1f}%"


class Panel(CardWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            f"Panel, CardWidget {{background:{CARD}; border:1px solid {LINE}; border-radius:12px;}}"
        )
        shadow(self)


class KpiCard(Panel):
    clicked = pyqtSignal()

    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent)
        self.color = color
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(112)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(4)

        row = QHBoxLayout()
        self.title_label = CaptionLabel(title)
        self.title_label.setFont(font(11, True))
        self.title_label.setStyleSheet(f"color:{MUTED};")
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color:{color}; font-size:11px;")
        row.addWidget(self.title_label)
        row.addStretch()
        row.addWidget(self.dot)
        lay.addLayout(row)

        self.value_label = StrongBodyLabel("—")
        self.value_label.setFont(font(24, True))
        self.value_label.setStyleSheet(f"color:{TEXT};")
        lay.addWidget(self.value_label)

        self.sub_label = CaptionLabel("暂无真实数据")
        self.sub_label.setStyleSheet(f"color:{MUTED};")
        lay.addWidget(self.sub_label)

    def set_data(self, value: str, sub: str, alert=False):
        self.value_label.setText(value)
        self.sub_label.setText(sub)
        self.value_label.setStyleSheet(f"color:{RED if alert else TEXT};")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class TrendChart(QWidget):
    """无外部依赖的真实消息趋势图。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data: List[Dict[str, Any]] = []
        self.setMinimumHeight(240)

    def set_data(self, data: List[Dict[str, Any]]):
        self.data = data or []
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(44, 20, -18, -34)
        p.fillRect(self.rect(), QColor(CARD))

        max_data = max([max(d.get("inbound", 0), d.get("replied", 0)) for d in self.data] + [0])
        max_val = max(4, max_data)
        # grid + labels；空态也保持 0-4 正常刻度，避免多个重复 0
        p.setFont(font(9))
        for i in range(5):
            y = rect.top() + rect.height() * i / 4
            value = int(max_val * (4 - i) / 4)
            p.setPen(QPen(QColor("#eef0f3"), 1))
            p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y - 8, 38, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(value))

        if not self.data or sum(d.get("inbound", 0) for d in self.data) == 0:
            p.setPen(QColor(MUTED))
            p.setFont(font(12))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "消息运行后，这里展示真实 7 天趋势")
            p.end()
            return

        def points(key):
            result = []
            n = max(1, len(self.data) - 1)
            for idx, d in enumerate(self.data):
                x = rect.left() + rect.width() * idx / n
                y = rect.bottom() - rect.height() * d.get(key, 0) / max_val
                result.append(QPointF(x, y))
            return result

        for key, color in (("inbound", BLUE), ("replied", GREEN)):
            pts = points(key)
            path = QPainterPath(pts[0])
            for point in pts[1:]:
                path.lineTo(point)
            p.setPen(QPen(QColor(color), 2.5))
            p.drawPath(path)
            p.setBrush(QColor(color))
            p.setPen(Qt.PenStyle.NoPen)
            for point in pts:
                p.drawEllipse(point, 3.5, 3.5)

        p.setPen(QColor(MUTED))
        p.setFont(font(9))
        n = max(1, len(self.data) - 1)
        for idx, d in enumerate(self.data):
            x = rect.left() + rect.width() * idx / n
            label = str(d.get("date", ""))[5:]
            p.drawText(QRectF(x - 24, rect.bottom() + 7, 48, 18), Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class DashboardUI(QFrame):
    start_all_requested = pyqtSignal()
    stop_all_requested = pyqtSignal()
    open_accounts = pyqtSignal()
    open_knowledge = pyqtSignal()
    open_settings = pyqtSignal()
    open_auto_reply = pyqtSignal()
    open_keywords = pyqtSignal()
    open_conversations = pyqtSignal()
    open_quality = pyqtSignal()
    open_reports = pyqtSignal()

    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("概览")
        self.api_client = api_client or operations_api
        self.accounts: List[Dict[str, Any]] = []
        self.system_status: Dict[str, Any] = {}
        self.runtime_rows: List[Dict[str, Any]] = []
        self.setup_ui()
        self.reload_shop_filter()
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(5000)

    def setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = ScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"ScrollArea {{border:none; background:{BG};}}")
        body = QWidget()
        body.setObjectName("operationsDashboard")
        body.setStyleSheet(f"#operationsDashboard {{background:{BG};}}")
        root = QVBoxLayout(body)
        root.setContentsMargins(24, 20, 24, 28)
        root.setSpacing(14)

        # Meta-style top line: title + global filters + primary action
        top = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(1)
        title = SubtitleLabel("业务概览")
        title.setFont(font(22, True))
        title.setStyleSheet(f"color:{TEXT};")
        subtitle = CaptionLabel("多店客服、自动化与运营质量")
        subtitle.setStyleSheet(f"color:{MUTED};")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        top.addLayout(titles)
        top.addStretch()

        self.shop_filter = ComboBox()
        self.shop_filter.setMinimumWidth(190)
        self.shop_filter.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.shop_filter)

        self.range_filter = ComboBox()
        self.range_filter.addItems(["今天", "近7天", "近30天"])
        self.range_filter.setCurrentIndex(1)
        self.range_filter.currentIndexChanged.connect(self.refresh)
        top.addWidget(self.range_filter)

        self.refresh_btn = PushButton("刷新")
        self.refresh_btn.setIcon(FIF.SYNC)
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.refresh_btn)

        self.start_btn = PrimaryPushButton("启动全部店铺")
        self.start_btn.setIcon(FIF.PLAY_SOLID)
        self.start_btn.clicked.connect(self.start_all_requested.emit)
        top.addWidget(self.start_btn)
        root.addLayout(top)

        # compact setup warning — no giant onboarding card
        self.setup_banner = QFrame()
        self.setup_banner.setObjectName("setupBanner")
        banner = QHBoxLayout(self.setup_banner)
        banner.setContentsMargins(14, 10, 14, 10)
        self.setup_icon = QLabel("⚠")
        self.setup_icon.setStyleSheet(f"color:{ORANGE}; font-size:16px;")
        self.setup_text = CaptionLabel("")
        self.setup_text.setStyleSheet(f"color:{TEXT};")
        self.setup_go = PushButton("去完成")
        self.setup_go.clicked.connect(self._go_missing_setup)
        banner.addWidget(self.setup_icon)
        banner.addWidget(self.setup_text, 1)
        banner.addWidget(self.setup_go)
        self.setup_banner.setStyleSheet(
            f"#setupBanner {{background:#fff7ed; border:1px solid #fed7aa; border-radius:10px;}}"
        )
        root.addWidget(self.setup_banner)

        # KPI cards — actual operations, not configuration counts
        kpis = QGridLayout()
        kpis.setHorizontalSpacing(12)
        kpis.setVerticalSpacing(12)
        self.kpi_messages = KpiCard("买家消息", BLUE)
        self.kpi_reply = KpiCard("自动回复率", GREEN)
        self.kpi_three = KpiCard("3分钟回复率", PURPLE)
        self.kpi_response = KpiCard("平均响应时间", ORANGE)
        self.kpi_transfer = KpiCard("转人工率", "#0891b2")
        self.kpi_alert = KpiCard("待处理告警", RED)
        cards = [self.kpi_messages, self.kpi_reply, self.kpi_three, self.kpi_response, self.kpi_transfer, self.kpi_alert]
        for i, card in enumerate(cards):
            kpis.addWidget(card, i // 3, i % 3)
        self.kpi_messages.clicked.connect(self.open_conversations.emit)
        self.kpi_reply.clicked.connect(self.open_quality.emit)
        self.kpi_three.clicked.connect(self.open_quality.emit)
        self.kpi_response.clicked.connect(self.open_quality.emit)
        self.kpi_transfer.clicked.connect(self.open_quality.emit)
        root.addLayout(kpis)

        # main two-column operational canvas (70/30), both meaningful
        main = QHBoxLayout()
        main.setSpacing(12)
        trend_panel = Panel()
        tl = QVBoxLayout(trend_panel)
        tl.setContentsMargins(16, 14, 16, 12)
        trend_header = QHBoxLayout()
        trend_title = StrongBodyLabel("消息与自动回复趋势")
        trend_title.setFont(font(14, True))
        trend_header.addWidget(trend_title)
        trend_header.addStretch()
        legend_in = QLabel("● 收到消息")
        legend_in.setStyleSheet(f"color:{BLUE};")
        legend_out = QLabel("● 成功回复")
        legend_out.setStyleSheet(f"color:{GREEN};")
        trend_header.addWidget(legend_in)
        trend_header.addWidget(legend_out)
        tl.addLayout(trend_header)
        self.trend_chart = TrendChart()
        tl.addWidget(self.trend_chart)
        main.addWidget(trend_panel, 7)

        alert_panel = Panel()
        al = QVBoxLayout(alert_panel)
        al.setContentsMargins(16, 14, 16, 14)
        ah = QHBoxLayout()
        at = StrongBodyLabel("需要关注")
        at.setFont(font(14, True))
        ah.addWidget(at)
        ah.addStretch()
        self.alert_count = CaptionLabel("0 项")
        self.alert_count.setStyleSheet(f"color:{MUTED};")
        ah.addWidget(self.alert_count)
        al.addLayout(ah)
        self.alert_list = QVBoxLayout()
        self.alert_list.setSpacing(8)
        al.addLayout(self.alert_list)
        self.alert_empty = CaptionLabel("当前没有未解决告警")
        self.alert_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.alert_empty.setStyleSheet(f"color:{MUTED}; padding:26px 4px;")
        al.addWidget(self.alert_empty)
        al.addStretch()
        self.report_btn = PushButton("生成今日运营报告")
        self.report_btn.setIcon(FIF.DOCUMENT)
        self.report_btn.clicked.connect(self.open_reports.emit)
        al.addWidget(self.report_btn)
        main.addWidget(alert_panel, 3)
        root.addLayout(main)

        # store performance table
        stores = Panel()
        sl = QVBoxLayout(stores)
        sl.setContentsMargins(16, 14, 16, 14)
        sh = QHBoxLayout()
        st = StrongBodyLabel("店铺运营表现")
        st.setFont(font(14, True))
        sh.addWidget(st)
        sh.addStretch()
        self.dsr_note = CaptionLabel("平台质量快照无真实数据时显示“待接入”")
        self.dsr_note.setStyleSheet(f"color:{MUTED};")
        sh.addWidget(self.dsr_note)
        self.dsr_sync_btn = PushButton("同步店铺评分")
        self.dsr_sync_btn.setIcon(FIF.SYNC)
        self.dsr_sync_btn.setToolTip("从商家后台只读采集经典 DSR 与扩展官方评分（成长层级/体检分/询单转化/官方3分钟等）。API 常驻时也会按间隔自动同步")
        self.dsr_sync_btn.clicked.connect(self.sync_dsr)
        sh.addWidget(self.dsr_sync_btn)
        sl.addLayout(sh)

        self.store_table = QTableWidget(0, 9)
        self.store_table.setHorizontalHeaderLabels([
            "店铺", "连接", "消息", "回复率", "3分钟(本地)", "平均响应", "转人工", "描述/物流/服务", "平台质量"
        ])
        self.store_table.verticalHeader().setVisible(False)
        self.store_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, 9):
            self.store_table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.store_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.store_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.store_table.setAlternatingRowColors(True)
        self.store_table.setMinimumHeight(210)
        self.store_table.setStyleSheet(
            f"""
            QTableWidget {{border:none; gridline-color:{LINE}; background:{CARD}; alternate-background-color:#f9fafb;}}
            QHeaderView::section {{background:#f7f8fa; color:{MUTED}; border:none; border-bottom:1px solid {LINE}; padding:8px; font-weight:600;}}
            QTableWidget::item {{padding:7px; border-bottom:1px solid #f0f2f5;}}
            """
        )
        sl.addWidget(self.store_table)
        root.addWidget(stores)

        scroll.setWidget(body)
        outer.addWidget(scroll)

    def _days(self):
        return [1, 7, 30][self.range_filter.currentIndex()]

    def _selected_shop(self):
        data = self.shop_filter.currentData()
        return None if not data or data == "all" else str(data)

    def reload_shop_filter(self):
        current = self._selected_shop() if self.shop_filter.count() else None
        self.shop_filter.blockSignals(True)
        self.shop_filter.clear()
        self.shop_filter.addItem("全部店铺", userData="all")
        payload = self.api_client.get("/api/shops", timeout=12)
        self.accounts = list(payload.get("items") or [])
        self.runtime_rows = list(payload.get("runtime") or [])
        seen = set()
        for account in self.accounts:
            sid = str(account.get("shop_id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            self.shop_filter.addItem(str(account.get("shop_name") or sid), userData=sid)
        if current:
            idx = self.shop_filter.findData(current)
            if idx >= 0:
                self.shop_filter.setCurrentIndex(idx)
        self.shop_filter.blockSignals(False)

    def _connection_map(self):
        priority = {"error": 4, "running": 3, "starting": 2, "stopping": 1, "stopped": 0}
        states: Dict[str, str] = {}
        for row in self.runtime_rows:
            sid = str(row.get("shop_id") or "")
            state = str(row.get("state") or "stopped")
            if not sid:
                continue
            if priority.get(state, 0) >= priority.get(states.get(sid, "stopped"), 0):
                states[sid] = state
        labels = {
            "running": "connected", "starting": "connecting", "stopping": "reconnecting",
            "error": "error", "stopped": "disconnected",
        }
        return {sid: labels.get(state, "disconnected") for sid, state in states.items()}

    def _llm_ok(self):
        return bool(self.system_status.get("llm_configured"))

    def _refresh_setup_banner(self):
        if not self._llm_ok():
            self.missing_setup = "settings"
            self.setup_text.setText("LLM 尚未配置。先配置模型，才能进行智能回复。")
            self.setup_banner.setVisible(True)
        elif not self.accounts:
            self.missing_setup = "accounts"
            self.setup_text.setText("还没有登录店铺账号。添加账号后才能接收拼多多消息。")
            self.setup_banner.setVisible(True)
        else:
            self.missing_setup = None
            self.setup_banner.setVisible(False)

    def _go_missing_setup(self):
        action = getattr(self, "missing_setup", None)
        if action == "settings":
            self.open_settings.emit()
        elif action == "accounts":
            self.open_accounts.emit()
        elif action == "keywords":
            self.open_keywords.emit()

    def _clear_layout(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _refresh_alerts(self, alerts):
        alerts = list(alerts or [])[:5]
        self._clear_layout(self.alert_list)
        self.alert_count.setText(f"{len(alerts)} 项")
        self.alert_empty.setVisible(not alerts)
        for alert in alerts:
            row = QFrame()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(10, 8, 10, 8)
            color = RED if alert["severity"] == "error" else ORANGE
            icon = QLabel("●")
            icon.setStyleSheet(f"color:{color};")
            text = QVBoxLayout()
            title = StrongBodyLabel(alert["title"])
            title.setFont(font(11, True))
            detail = CaptionLabel(alert["detail"][:80])
            detail.setWordWrap(True)
            detail.setStyleSheet(f"color:{MUTED};")
            text.addWidget(title)
            text.addWidget(detail)
            lay.addWidget(icon)
            lay.addLayout(text, 1)
            row.setStyleSheet(f"background:#fff8f1; border:1px solid #ffedd5; border-radius:9px;")
            self.alert_list.addWidget(row)

    def _refresh_store_table(self, per_shop, dsr):
        connection = self._connection_map()
        dsr_map = {d["shop_id"]: d for d in dsr}
        if not per_shop:
            self.store_table.setRowCount(1)
            empty = QTableWidgetItem("暂无店铺运营数据。请先在“店铺与账号”添加店铺并启动自动化。")
            empty.setForeground(QColor(MUTED))
            self.store_table.setItem(0, 0, empty)
            self.store_table.setSpan(0, 0, 1, 9)
            self.store_table.setRowHeight(0, 64)
            return
        self.store_table.setRowCount(len(per_shop))
        for row_idx, shop in enumerate(per_shop):
            sid = shop["shop_id"]
            state = connection.get(sid, "disconnected")
            state_text = {"connected": "● 在线", "connecting": "● 连接中", "reconnecting": "● 重连", "error": "● 异常"}.get(state, "○ 离线")
            d = dsr_map.get(sid)
            dsr_text = "待接入" if not d else (
                f"描{d.get('description') if d.get('description') is not None else '-'} / "
                f"物{d.get('logistics') if d.get('logistics') is not None else '-'} / "
                f"服{d.get('service') if d.get('service') is not None else '-'}"
            )
            if not d:
                quality = "待接入"
                tip = "尚未采到真实平台质量快照"
            else:
                star = d.get("overall_star")
                growth = d.get("growth_level") or "—"
                health = d.get("goods_health_score")
                official = d.get("official_three_min_rate")
                quality = (
                    f"星{star if star is not None else '—'} · {growth} · "
                    f"体检{health if health is not None else '—'} · "
                    f"官3分{official if official is not None else '—'}{'%' if official is not None else ''}"
                )
                tip = " · ".join([
                    f"描述/物流/服务 {dsr_text}",
                    f"综合星级 {star if star is not None else '—'}",
                    f"成长层级 {growth}",
                    f"评价排名 {d.get('evaluation_rank') or '—'}",
                    f"商品体检 {health if health is not None else '—'}",
                    f"服务体验 {d.get('service_experience_score') if d.get('service_experience_score') is not None else '—'}",
                    f"询单转化 {d.get('inquiry_conversion_rate') if d.get('inquiry_conversion_rate') is not None else '—'}{'%' if d.get('inquiry_conversion_rate') is not None else ''}",
                    f"官方3分钟 {official if official is not None else '—'}{'%' if official is not None else ''}",
                    f"来源 {d.get('source') or '—'}",
                ])
            values = [
                shop["shop_name"], state_text, str(shop["messages"]), format_pct(shop["reply_rate"]),
                format_pct(shop["three_min_rate"]), format_duration(shop["avg_response_ms"]),
                str(shop["transferred"]), dsr_text, quality,
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 1:
                    item.setForeground(QColor(GREEN if state == "connected" else (RED if state == "error" else MUTED)))
                if col in (7, 8) and not d:
                    item.setForeground(QColor(ORANGE))
                if col in (7, 8):
                    item.setToolTip(tip)
                self.store_table.setItem(row_idx, col, item)
            self.store_table.setRowHeight(row_idx, 42)

    def sync_dsr(self):
        try:
            self.api_client.require_permission("report.generate")
        except OperationsAPIError as e:
            InfoBar.error(
                title="无权同步店铺评分", content=str(e), orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=4000, parent=self.window()
            )
            return
        self.dsr_sync_btn.setEnabled(False)
        self.dsr_sync_btn.setText("正在同步评分…")
        try:
            result = self.api_client.post("/api/dsr/sync", json={"shop_id": "all"}, timeout=300)
            ok = int(result.get("ok") or 0)
            failed = int(result.get("failed") or 0)
            if failed and not ok:
                InfoBar.error(
                    title="店铺评分同步失败", content=f"{failed} 店失败，详情见告警",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=5000, parent=self.window()
                )
            elif failed:
                InfoBar.warning(
                    title="店铺评分部分成功", content=f"成功 {ok}，失败 {failed}",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=4500, parent=self.window()
                )
            else:
                InfoBar.success(
                    title="店铺评分同步完成", content=f"{ok} 店" if ok else "没有可同步的店铺",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=3500, parent=self.window()
                )
            self.refresh()
        except OperationsAPIError as e:
            InfoBar.error(
                title="店铺评分同步失败", content=str(e), orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self.window()
            )
        finally:
            can_sync = self.api_client.has_permission("report.generate")
            self.dsr_sync_btn.setVisible(can_sync)
            self.dsr_sync_btn.setEnabled(can_sync)
            self.dsr_sync_btn.setText("同步店铺评分")

    def refresh(self):
        try:
            self.reload_shop_filter()
            self.system_status = dict(self.api_client.get("/api/system/status", timeout=12) or {})
            days = self._days()
            shop_id = self._selected_shop() or "all"
            dashboard = self.api_client.get(
                "/api/dashboard", params={"days": days, "shop_id": shop_id}, timeout=20
            )
            summary = dashboard.get("summary") or {}
            trend = dashboard.get("trend") or []
            per_shop = dashboard.get("shops") or []
            dsr = dashboard.get("dsr") or []
            interval = self.system_status.get("dsr_sync_interval_hours") or 6
            last = self.system_status.get("dsr_last_captured_at")
            if dsr:
                last_txt = str(last) if last else "—"
                self.dsr_note.setText(
                    f"平台质量快照已接入 · 最近 {last_txt} · 约每 {interval} 小时自动同步（本地3分钟≠官方3分钟）"
                )
            else:
                self.dsr_note.setText(
                    f"平台质量快照无真实数据时显示“待接入”；可点同步，API 在线时约每 {interval} 小时自动同步"
                )
            can_sync = self.api_client.has_permission("report.generate")
            self.dsr_sync_btn.setVisible(can_sync)
            self.dsr_sync_btn.setEnabled(can_sync)

            self.kpi_messages.set_data(str(summary.get("inbound", 0)), f"{days}天内收到的真实消息")
            self.kpi_reply.set_data(format_pct(summary.get("reply_rate")), f"成功回复 {summary.get('replied', 0)} 条")
            self.kpi_three.set_data(format_pct(summary.get("three_min_rate")), "本地实际响应口径，非官方3分钟")
            self.kpi_response.set_data(format_duration(summary.get("avg_response_ms")), "从收到到发送成功")
            self.kpi_transfer.set_data(format_pct(summary.get("transfer_rate")), f"转人工 {summary.get('transferred', 0)} 条")
            open_alerts = int(summary.get("open_alerts") or 0)
            self.kpi_alert.set_data(str(open_alerts), "连接、Cookie、LLM与回复异常", open_alerts > 0)
            self.trend_chart.set_data(trend)
            self._refresh_alerts(dashboard.get("alerts") or [])
            self._refresh_store_table(per_shop, dsr)
            self._refresh_setup_banner()
            can_start = self.api_client.has_permission("runtime.control")
            self.start_btn.setVisible(can_start)
            self.start_btn.setEnabled(can_start and bool(self.accounts) and bool(self.system_status.get("runtime_ready")))
            self.report_btn.setVisible(self.api_client.has_permission("report.read"))
            can_sync_dsr = self.api_client.has_permission("report.generate")
            self.dsr_sync_btn.setVisible(can_sync_dsr)
            self.dsr_sync_btn.setEnabled(can_sync_dsr)
            if dsr:
                self.dsr_note.setText("平台质量快照为商家后台真实采集值（与本地 3 分钟口径分开）")
            else:
                self.dsr_note.setText("平台质量快照无真实数据时显示“待接入”")
        except OperationsAPIError as e:
            logger.warning(f"刷新运营概览失败: {e}")
            InfoBar.error(
                title="运营数据刷新失败", content=str(e), orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=4000, parent=self.window()
            )
