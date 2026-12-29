"""运营报告页：通过统一 API 生成日报、查看历史并打开 Obsidian 文件。"""

from pathlib import Path

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QFont
from PyQt6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QTextBrowser, QVBoxLayout
from qfluentwidgets import CaptionLabel, InfoBar, InfoBarPosition, PrimaryPushButton, PushButton, SubtitleLabel

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api


class ReportsUI(QFrame):
    def __init__(self, parent=None, api_client: OperationsAPIClient | None = None):
        super().__init__(parent)
        self.setObjectName("运营报告")
        self.api_client = api_client or operations_api
        self.current_path = None
        self.setup_ui()
        self.load_context()
        self.refresh_history()

    def setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 26)
        root.setSpacing(14)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        title = SubtitleLabel("运营报告")
        title.setFont(QFont("PingFang SC", 20, QFont.Weight.DemiBold))
        titles.addWidget(title)
        self.schedule_label = CaptionLabel("")
        titles.addWidget(self.schedule_label)
        head.addLayout(titles)
        head.addStretch()
        self.shop_combo = QComboBox()
        self.shop_combo.setMinimumWidth(180)
        head.addWidget(self.shop_combo)
        self.open_btn = PushButton("在 Obsidian 打开")
        self.open_btn.clicked.connect(self.open_report)
        head.addWidget(self.open_btn)
        self.generate_btn = PrimaryPushButton("立即生成今日报告")
        self.generate_btn.clicked.connect(self.generate_now)
        self.generate_btn.setVisible(self.api_client.has_permission("report.generate"))
        head.addWidget(self.generate_btn)
        root.addLayout(head)

        content = QHBoxLayout()
        self.history = QListWidget()
        self.history.setFixedWidth(270)
        self.history.currentItemChanged.connect(self.show_selected)
        self.preview = QTextBrowser()
        self.preview.setOpenExternalLinks(True)
        self.preview.setStyleSheet(
            "QTextBrowser {background:#fff; border:1px solid #e4e6eb; border-radius:10px; padding:14px;}"
        )
        content.addWidget(self.history)
        content.addWidget(self.preview, 1)
        root.addLayout(content, 1)

    def load_context(self):
        self.shop_combo.clear()
        user = self.api_client.user
        if user and user.role in {"owner", "admin"}:
            self.shop_combo.addItem("全部店铺", "all")
        try:
            shops = self.api_client.get("/api/shops", timeout=12).get("items") or []
            seen = set()
            for shop in shops:
                shop_id = str(shop.get("shop_id") or "")
                if not shop_id or shop_id in seen:
                    continue
                seen.add(shop_id)
                self.shop_combo.addItem(str(shop.get("shop_name") or shop_id), shop_id)
            status = self.api_client.get("/api/system/status", timeout=12)
            enabled = bool(status.get("daily_report_enabled"))
            at = str(status.get("daily_report_time") or "09:00")
            self.schedule_label.setText(f"每日 {at} 自动生成并写入 Obsidian" if enabled else "自动日报已关闭")
        except OperationsAPIError as exc:
            self.schedule_label.setText(str(exc))

    def generate_now(self):
        try:
            self.api_client.require_permission("report.generate")
            shop_id = str(self.shop_combo.currentData() or "")
            if not shop_id:
                raise OperationsAPIError("请选择要生成报告的店铺")
            result = self.api_client.post(
                "/api/reports/generate", params={"shop_id": shop_id}, timeout=120
            )
            self.preview.setMarkdown(str(result.get("content") or ""))
            self.current_path = result.get("output_path")
            self.refresh_history()
            InfoBar.success(
                title="报告已生成", content=self.current_path or "报告已保存",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3500, parent=self.window(),
            )
        except OperationsAPIError as exc:
            InfoBar.error(
                title="生成失败", content=str(exc), orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=4500, parent=self.window(),
            )

    def refresh_history(self):
        self.history.clear()
        try:
            rows = self.api_client.get("/api/reports", params={"limit": 90}, timeout=20).get("items") or []
        except OperationsAPIError as exc:
            self.preview.setPlainText(str(exc))
            return
        for row in rows:
            shop_id = str(row.get("shop_id") or "")
            item = QListWidgetItem(f"{row.get('report_date') or '—'}\n{'全部店铺' if shop_id == 'all' else shop_id}")
            item.setData(
                Qt.ItemDataRole.UserRole,
                {"content": row.get("content") or "", "path": row.get("output_path")},
            )
            self.history.addItem(item)
        if self.history.count() and self.history.currentRow() < 0:
            self.history.setCurrentRow(0)

    def show_selected(self, current, previous):
        if not current:
            return
        data = current.data(Qt.ItemDataRole.UserRole) or {}
        self.preview.setMarkdown(str(data.get("content") or ""))
        self.current_path = data.get("path")

    def open_report(self):
        if self.current_path and Path(self.current_path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.current_path))))
