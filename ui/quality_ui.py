"""运营质量页：真实响应指标、DSR状态与店铺对比。"""

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CardWidget, ComboBox, InfoBar, InfoBarPosition, PrimaryPushButton, PushButton, ScrollArea, StrongBodyLabel, SubtitleLabel

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api


def _font(size=12, bold=False):
    f = QFont("PingFang SC", size)
    if bold:
        f.setWeight(QFont.Weight.DemiBold)
    return f


class QualityUI(QFrame):
    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("运营质量")
        self.api_client = api_client or operations_api
        self._syncing = False
        self.setup_ui()
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(10000)

    def setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(16)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        title = SubtitleLabel("运营质量")
        title.setFont(_font(20, True))
        titles.addWidget(title)
        titles.addWidget(CaptionLabel("多店回复效率、转人工与平台官方质量快照（经典 DSR + 扩展评分）"))
        head.addLayout(titles)
        head.addStretch()
        self.range = ComboBox()
        self.range.addItems(["近7天", "近30天"])
        self.range.currentIndexChanged.connect(self.refresh)
        head.addWidget(self.range)
        self.sync_btn = PrimaryPushButton("同步店铺评分")
        self.sync_btn.setToolTip("从商家后台只读采集经典 DSR 与扩展官方评分（成长层级/体检分/询单转化/官方3分钟等）。API 常驻时也会按间隔自动同步，不会写假分")
        self.sync_btn.clicked.connect(self.sync_dsr)
        head.addWidget(self.sync_btn)
        btn = PushButton("刷新")
        btn.clicked.connect(self.refresh)
        head.addWidget(btn)
        root.addLayout(head)

        notice = CardWidget()
        nl = QVBoxLayout(notice)
        dsr_title = StrongBodyLabel("平台质量快照状态")
        dsr_title.setFont(_font(14, True))
        nl.addWidget(dsr_title)
        self.dsr_notice = CaptionLabel("正在检查…")
        self.dsr_notice.setWordWrap(True)
        nl.addWidget(self.dsr_notice)
        notice.setStyleSheet("CardWidget {background:#fff; border:1px solid #e4e6eb; border-radius:12px;}")
        root.addWidget(notice)

        table_card = CardWidget()
        tl = QVBoxLayout(table_card)
        tl.addWidget(StrongBodyLabel("店铺质量对比"))
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels([
            "店铺", "消息", "回复率", "3分钟(本地)", "平均响应", "转人工",
            "描述/物流/服务", "平台质量", "来源",
        ])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in range(1, 9):
            self.table.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet("QTableWidget {border:none; alternate-background-color:#f7f8fa;} QHeaderView::section {background:#f7f8fa; padding:8px; border:none; border-bottom:1px solid #e4e6eb;}")
        tl.addWidget(self.table)
        table_card.setStyleSheet("CardWidget {background:#fff; border:1px solid #e4e6eb; border-radius:12px;}")
        root.addWidget(table_card, 1)

        self.sync_btn.setVisible(self.api_client.has_permission("report.generate"))

    def refresh(self):
        days = 7 if self.range.currentIndex() == 0 else 30
        try:
            payload = self.api_client.get(
                "/api/dashboard", params={"days": days, "shop_id": "all"}, timeout=20
            )
            shops = list(payload.get("shops") or [])
            dsr = {str(x.get("shop_id")): x for x in payload.get("dsr") or []}
            can_sync = self.api_client.has_permission("report.generate")
            self.sync_btn.setVisible(can_sync)
            if not self._syncing:
                self.sync_btn.setEnabled(can_sync)
        except OperationsAPIError as exc:
            self.table.setRowCount(0)
            self.dsr_notice.setText(str(exc))
            self.dsr_notice.setStyleSheet("color:#e41e3f;")
            return
        try:
            status = self.api_client.get("/api/system/status", timeout=8) or {}
        except OperationsAPIError:
            status = {}
        interval = status.get("dsr_sync_interval_hours") or 6
        last = status.get("dsr_last_captured_at") or "—"
        if dsr:
            self.dsr_notice.setText(
                f"已接入平台官方质量快照（经典 DSR + 扩展评分）。最近采集 {last}；API 在线时约每 {interval} 小时自动同步。"
                "本地 3 分钟回复率与官方 3 分钟率分开展示。"
            )
        else:
            self.dsr_notice.setText(
                f"尚未采到可信的平台质量快照，显示“待接入”，不写模拟分。"
                f"可点「同步店铺评分」；API 在线时约每 {interval} 小时自动只读同步。"
            )
        self.dsr_notice.setStyleSheet("color:#31a24c;" if dsr else "color:#f59e0b;")
        self.table.setRowCount(len(shops))
        for r, shop in enumerate(shops):
            d = dsr.get(str(shop.get("shop_id")))
            dsr_score = "待接入" if not d else (
                f"{d.get('description') if d.get('description') is not None else '-'} / "
                f"{d.get('logistics') if d.get('logistics') is not None else '-'} / "
                f"{d.get('service') if d.get('service') is not None else '-'}"
            )
            if not d:
                quality = "待接入"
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
            source = "—" if not d else str(d.get("source") or "—")
            tip_parts = []
            if d:
                tip_parts = [
                    f"描述/物流/服务 {dsr_score}",
                    f"综合星级 {d.get('overall_star') if d.get('overall_star') is not None else '—'}",
                    f"成长层级 {d.get('growth_level') or '—'}",
                    f"评价排名 {d.get('evaluation_rank') or '—'}",
                    f"商品体检 {d.get('goods_health_score') if d.get('goods_health_score') is not None else '—'}",
                    f"服务体验 {d.get('service_experience_score') if d.get('service_experience_score') is not None else '—'}",
                    f"询单转化 {d.get('inquiry_conversion_rate') if d.get('inquiry_conversion_rate') is not None else '—'}{'%' if d.get('inquiry_conversion_rate') is not None else ''}",
                    f"官方3分钟 {d.get('official_three_min_rate') if d.get('official_three_min_rate') is not None else '—'}{'%' if d.get('official_three_min_rate') is not None else ''}",
                ]
            tip = " · ".join(tip_parts) if tip_parts else "尚未采到真实平台质量快照"
            vals = [
                str(shop.get("shop_name") or shop.get("shop_id") or "—"),
                str(shop.get("messages") or 0),
                self._pct(shop.get("reply_rate")),
                self._pct(shop.get("three_min_rate")),
                self._dur(shop.get("avg_response_ms")),
                str(shop.get("transferred") or 0),
                dsr_score,
                quality,
                source,
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c in (6, 7) and not d:
                    item.setForeground(QColor("#f59e0b"))
                if c in (6, 7):
                    item.setToolTip(tip)
                self.table.setItem(r, c, item)

    def sync_dsr(self):
        if self._syncing:
            return
        try:
            self.api_client.require_permission("report.generate")
        except OperationsAPIError as exc:
            InfoBar.error(
                title="无权同步店铺评分", content=str(exc), orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=4000, parent=self.window(),
            )
            return
        self._syncing = True
        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("正在同步…")
        try:
            result = self.api_client.post(
                "/api/dsr/sync",
                json={"shop_id": "all"},
                timeout=300,
            )
            ok = int(result.get("ok") or 0)
            failed = int(result.get("failed") or 0)
            total = int(result.get("total") or 0)
            if failed and not ok:
                InfoBar.error(
                    title="店铺评分同步失败",
                    content=f"{failed}/{total or 1} 店失败，详情见告警",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self.window(),
                )
            elif failed:
                InfoBar.warning(
                    title="店铺评分部分成功",
                    content=f"成功 {ok}，失败 {failed}",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True, position=InfoBarPosition.TOP, duration=4500, parent=self.window(),
                )
            else:
                InfoBar.success(
                    title="店铺评分同步完成",
                    content=f"{ok} 店" if ok else "没有可同步的店铺",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True, position=InfoBarPosition.TOP, duration=3500, parent=self.window(),
                )
        except OperationsAPIError as exc:
            InfoBar.error(
                title="店铺评分同步失败", content=str(exc), orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self.window(),
            )
        finally:
            self._syncing = False
            self.sync_btn.setText("同步店铺评分")
            self.sync_btn.setEnabled(self.api_client.has_permission("report.generate"))
            self.refresh()

    @staticmethod
    def _pct(value):
        return "—" if value is None else f"{float(value):.1f}%"

    @staticmethod
    def _dur(ms):
        if ms is None:
            return "—"
        sec = float(ms) / 1000
        return f"{sec:.1f}秒" if sec < 60 else f"{sec/60:.1f}分钟"
