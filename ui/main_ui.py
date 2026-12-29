import sys
import time
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QFont, QIcon
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import FluentWindow, NavigationItemPosition
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import SubtitleLabel, TeachingTip, TeachingTipTailPosition
from utils.logger_loguru import get_logger
from utils.path_utils import get_app_dir


class StatusBar(QWidget):
    """底部状态条：一眼看运行态。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("appStatusBar")
        self.setFixedHeight(36)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 0, 18, 0)
        layout.setSpacing(14)

        self.lbl_accounts = QLabel("账号 0")
        self.lbl_running = QLabel("运行中 0")
        self.lbl_llm = QLabel("LLM 未配置")
        self.lbl_obsidian = QLabel("Obsidian —")
        for lbl in (self.lbl_accounts, self.lbl_running, self.lbl_llm, self.lbl_obsidian):
            lbl.setStyleSheet("color: #64748b; font-size: 12px;")
            layout.addWidget(lbl)
        layout.addStretch()
        self.lbl_hint = QLabel("拼多多 AI 客服 · Mac")
        self.lbl_hint.setStyleSheet("color: #94a3b8; font-size: 12px;")
        layout.addWidget(self.lbl_hint)

        self.setStyleSheet(
            """
            #appStatusBar {
                background: #fbfcfe;
                border-top: 1px solid #e8edf3;
            }
            """
        )

    def update_status(self, accounts: int, running: int, llm_ok: bool, vault: str):
        self.lbl_accounts.setText(f"账号 {accounts}")
        self.lbl_running.setText(f"● 运行中 {running}" if running else f"运行中 {running}")
        self.lbl_running.setStyleSheet(
            f"color: {'#16a34a' if running else '#64748b'}; font-size: 12px; font-weight: 600;"
        )
        self.lbl_llm.setText("LLM 就绪" if llm_ok else "LLM 未配置")
        self.lbl_llm.setStyleSheet(
            f"color: {'#0f766e' if llm_ok else '#ea580c'}; font-size: 12px; font-weight: 600;"
        )
        short = vault if len(vault) < 36 else ("…" + vault[-34:])
        self.lbl_obsidian.setText(f"Obsidian {short or '未设置'}")


class MainWindow(FluentWindow):
    def __init__(self, api_client=None):
        super().__init__()
        if api_client is None:
            from core.operations_api import operations_api
            api_client = operations_api
        self.api_client = api_client
        if not self.api_client.authenticated:
            raise RuntimeError("PyQt 主窗口必须在统一运营后台登录后创建")
        t = time.perf_counter()
        user = self.api_client.user
        self.setWindowTitle(f"拼多多 AI 客服（Mac） · {user.display_name} / {user.role}")
        icon_path = get_app_dir() / "icon" / "icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.logger = get_logger("MainWindow")
        self.logger.info(f"  基础属性初始化: {time.perf_counter()-t:.2f}s")

        # 延迟加载的视图
        self.dashboard_view = None
        self.conversations_view = None
        self.orders_view = None
        self.after_sales_view = None
        self.quality_view = None
        self.reports_view = None
        self.knowledge_view = None
        self.monitor_view = None
        self.keyword_manager_view = None
        self.user_manager_view = None
        self.team_view = None
        self.log_view = None
        self.settingInterface = None
        self.status_bar = None

        t = time.perf_counter()
        self.initWindow()
        self.logger.info(f"  initWindow: {time.perf_counter()-t:.2f}s")

        # 工作区必须独占剩余宽度。全局运行状态已放入工作台，不再向 FluentWindow
        # 的横向主布局追加自定义状态栏（会把 stackedWidget 挤成左栏，产生右侧空白）。
        QTimer.singleShot(200, self.lazy_load_views)

        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self.refresh_status_bar)
        self._status_timer.start(4000)

    def _install_status_bar(self):
        try:
            # FluentWindow 主体是 verticalLayout + stackedWidget
            if self.status_bar is None:
                self.status_bar = StatusBar(self)
                # 尽量插入主布局底部
                layout = self.stackedWidget.parentWidget().layout() if self.stackedWidget.parentWidget() else None
                if layout is not None:
                    layout.addWidget(self.status_bar)
                else:
                    # fallback: overlay-ish via window layout
                    self.hBoxLayout.addWidget(self.status_bar) if hasattr(self, "hBoxLayout") else None
        except Exception as e:
            self.logger.warning(f"状态条安装失败（可忽略）: {e}")

    def lazy_load_views(self):
        """延迟加载各个视图，提高启动速度"""
        t0 = time.perf_counter()
        from ui.dashboard_ui import DashboardUI
        from ui.conversations_ui import ConversationsUI
        from ui.commerce_ui import OrdersUI, AfterSalesCenterUI
        from ui.quality_ui import QualityUI
        from ui.reports_ui import ReportsUI
        from ui.runtime_ui import RuntimeControlUI
        from ui.keyword_ui import KeywordManagerWidget
        from ui.user_ui import UserManagerWidget
        from ui.team_ui import TeamManagementUI
        from ui.log_ui import LogUI
        from ui.setting_ui import SettingUI
        from ui.Knowledge_ui import KnowledgeUI

        can = self.api_client.has_permission
        self.dashboard_view = DashboardUI(self, api_client=self.api_client) if can("dashboard.read") else None
        self.conversations_view = ConversationsUI(self, api_client=self.api_client) if can("conversation.read") else None
        self.orders_view = OrdersUI(self, api_client=self.api_client) if can("order.read") else None
        self.after_sales_view = (
            AfterSalesCenterUI(self, api_client=self.api_client)
            if any(can(x) for x in ("aftersales.read", "ticket.read", "appeal.read")) else None
        )
        self.quality_view = QualityUI(self, api_client=self.api_client) if can("dashboard.read") else None
        self.reports_view = ReportsUI(self, api_client=self.api_client) if can("report.read") else None
        self.monitor_view = RuntimeControlUI(self, api_client=self.api_client) if can("runtime.control") else None
        self.keyword_manager_view = KeywordManagerWidget(self) if can("settings.manage") else None
        self.user_manager_view = UserManagerWidget(self, api_client=self.api_client) if can("shop.read") else None
        self.team_view = TeamManagementUI(self, api_client=self.api_client) if can("user.manage") else None
        self.log_view = LogUI(self, api_client=self.api_client) if can("audit.read") else None
        self.knowledge_view = KnowledgeUI(self, api_client=self.api_client) if can("knowledge.read") else None
        self.settingInterface = SettingUI(self) if can("settings.manage") else None

        self._wire_dashboard()
        self.initNavigation()

        # 日报调度与 Runtime 进程均由 FastAPI 服务持有，避免多客户端重复启动。
        if self.api_client.has_permission("runtime.control"):
            QTimer.singleShot(1800, self._auto_start_if_ready)

        # 默认进入业务概览
        if self.dashboard_view is not None:
            try:
                self.switchTo(self.dashboard_view)
            except Exception:
                pass
        self.refresh_status_bar()
        self.logger.info(f"延迟视图初始化耗时: {time.perf_counter() - t0:.2f}s")

    def _switch_if_allowed(self, view, permission: str, label: str):
        if view is not None and self.api_client.has_permission(permission):
            self.switchTo(view)
            return True
        try:
            from qfluentwidgets import InfoBar
            InfoBar.warning(
                title="无权访问", content=f"当前角色没有访问{label}的权限",
                parent=self, duration=3000,
            )
        except Exception:
            pass
        return False

    def _wire_dashboard(self):
        d = self.dashboard_view
        if not d:
            return

        def go_accounts():
            return self._switch_if_allowed(self.user_manager_view, "shop.read", "店铺与账号")

        def go_knowledge():
            return self._switch_if_allowed(self.knowledge_view, "knowledge.read", "知识库")

        def go_settings():
            return self._switch_if_allowed(self.settingInterface, "settings.manage", "系统设置")

        def go_auto():
            return self._switch_if_allowed(self.monitor_view, "runtime.control", "自动化")

        def go_conversations():
            return self._switch_if_allowed(self.conversations_view, "conversation.read", "智能会话")

        def go_quality():
            return self._switch_if_allowed(self.quality_view, "dashboard.read", "运营质量")

        def go_reports():
            return self._switch_if_allowed(self.reports_view, "report.read", "运营报告")

        def go_keywords():
            return self._switch_if_allowed(self.keyword_manager_view, "settings.manage", "转人工规则")

        def start_all():
            try:
                self.api_client.require_permission("runtime.control")
                status = self.api_client.get("/api/system/status", timeout=12)
                shops = self.api_client.get("/api/shops", timeout=12).get("items") or []
            except Exception as exc:
                self.logger.warning(f"读取统一 Runtime 条件失败: {exc}")
                return
            if not status.get("llm_configured"):
                go_settings()
                try:
                    from qfluentwidgets import InfoBar
                    InfoBar.warning(
                        title="先配置 LLM", content="未配置模型时不能启动智能回复",
                        parent=self, duration=3500,
                    )
                except Exception:
                    pass
                return
            if not shops:
                go_accounts()
                return
            if not status.get("runtime_ready"):
                blockers = "；".join(status.get("runtime_blockers") or []) or "请检查账号、LLM 与 Obsidian 配置"
                try:
                    from qfluentwidgets import InfoBar
                    InfoBar.warning(title="自动回复尚未就绪", content=blockers, parent=self, duration=4500)
                except Exception:
                    pass
                return
            if go_auto():
                self.monitor_view.onStartAllAutoReply()
            QTimer.singleShot(800, d.refresh)
            QTimer.singleShot(800, self.refresh_status_bar)

        def stop_all():
            if not go_auto():
                return
            try:
                self.monitor_view.onStopAllAutoReply()
            except Exception as e:
                self.logger.error(f"全部停止失败: {e}")
            QTimer.singleShot(500, d.refresh)
            QTimer.singleShot(500, self.refresh_status_bar)

        d.open_accounts.connect(go_accounts)
        d.open_knowledge.connect(go_knowledge)
        d.open_settings.connect(go_settings)
        d.open_auto_reply.connect(go_auto)
        if hasattr(d, "open_keywords"):
            d.open_keywords.connect(go_keywords)
        if hasattr(d, "open_conversations"):
            d.open_conversations.connect(go_conversations)
        if hasattr(d, "open_quality"):
            d.open_quality.connect(go_quality)
        if hasattr(d, "open_reports"):
            d.open_reports.connect(go_reports)
        d.start_all_requested.connect(start_all)
        d.stop_all_requested.connect(stop_all)

    def _auto_start_if_ready(self):
        """仅在后端配置明确开启且统一运行条件就绪时恢复 Runtime。"""
        try:
            self.api_client.require_permission("runtime.control")
            status = self.api_client.get("/api/system/status", timeout=12)
            shops = self.api_client.get("/api/shops", timeout=12).get("items") or []
            if not status.get("auto_start_all") or not status.get("runtime_ready") or not shops:
                return
            if self.monitor_view and hasattr(self.monitor_view, "autoRestoreAll"):
                started = self.monitor_view.autoRestoreAll()
                self.logger.info(f"统一 Runtime 已自动恢复 {started} 个账号")
                if self.dashboard_view:
                    QTimer.singleShot(1500, self.dashboard_view.refresh)
        except Exception as e:
            self.logger.error(f"自动恢复店铺失败: {e}")

    def initNavigation(self):
        self.navigationInterface.setExpandWidth(220)
        self.navigationInterface.setMinimumWidth(220)

        def add(view, icon, text, permission, position=NavigationItemPosition.TOP):
            if view is not None and self.api_client.has_permission(permission):
                self.addSubInterface(view, icon, text, position)

        add(self.dashboard_view, FIF.HOME, "概览", "dashboard.read")
        add(self.conversations_view, FIF.MESSAGE, "智能会话", "conversation.read")
        add(self.orders_view, FIF.SHOPPING_CART, "订单中心", "order.read")
        if any(self.api_client.has_permission(x) for x in ("aftersales.read", "ticket.read", "appeal.read")):
            self.addSubInterface(self.after_sales_view, FIF.RETURN, "售后中心")
        add(self.monitor_view, FIF.ROBOT, "自动化", "runtime.control")
        add(self.quality_view, FIF.SPEED_HIGH, "运营质量", "dashboard.read")
        add(self.knowledge_view, FIF.DOCUMENT, "知识库", "knowledge.read")
        add(self.user_manager_view, FIF.PEOPLE, "店铺与账号", "shop.read")
        add(self.team_view, FIF.PEOPLE, "团队与权限", "user.manage")
        add(self.keyword_manager_view, FIF.EDIT, "转人工规则", "settings.manage")
        add(self.reports_view, FIF.PRINT, "运营报告", "report.read")
        self.navigationInterface.addItem(
            routeKey="contact_us", icon=FIF.QRCODE, text="联系我们", onClick=self.showQRCode,
            selectable=False, position=NavigationItemPosition.BOTTOM,
        )
        add(self.log_view, FIF.HISTORY, "操作审计", "audit.read", NavigationItemPosition.BOTTOM)
        add(self.settingInterface, FIF.SETTING, "设置", "settings.manage", NavigationItemPosition.BOTTOM)
        self.navigationInterface.addItem(
            routeKey="logout", icon=FIF.RETURN, text="退出登录", onClick=self.logout,
            selectable=False, position=NavigationItemPosition.BOTTOM,
        )

    def initWindow(self):
        self.setMinimumWidth(1280)
        self.setMinimumHeight(720)
        self.resize(1440, 900)
        # 默认窗口化居中，不再强制最大化（Mac 体验更好）
        try:
            screen = QApplication.primaryScreen()
            if screen:
                geo = screen.availableGeometry()
                x = geo.x() + (geo.width() - self.width()) // 2
                y = geo.y() + (geo.height() - self.height()) // 2
                self.move(max(geo.x(), x), max(geo.y(), y))
        except Exception:
            pass

    def refresh_status_bar(self):
        if not self.status_bar:
            return
        accounts = 0
        running = 0
        llm_ok = False
        vault = ""
        try:
            shops = self.api_client.get("/api/shops", timeout=5)
            accounts = len(shops.get("items") or [])
            running = sum(1 for x in shops.get("runtime") or [] if x.get("state") == "running")
            status = self.api_client.get("/api/system/status", timeout=5)
            llm_ok = bool(status.get("llm_configured"))
            vault = "已连接" if status.get("obsidian_configured") else "未设置"
        except Exception:
            pass
        self.status_bar.update_status(accounts, running, llm_ok, vault)

    def logout(self):
        try:
            self.api_client.logout()
        finally:
            QApplication.quit()

    def showQRCode(self):
        try:
            qr = get_app_dir() / "icon" / "Customer-Agent-qr.png"
            tip = TeachingTip.create(
                target=self.navigationInterface,
                image=str(qr) if qr.exists() else "icon/Customer-Agent-qr.png",
                icon=FIF.PEOPLE,
                title="联系我们",
                content="扫码关注获取更多信息和支持",
                isClosable=True,
                duration=-1,
                tailPosition=TeachingTipTailPosition.LEFT,
                parent=self,
            )
            tip.show()
        except Exception as e:
            self.logger.error(f"显示二维码失败: {e}")

    def closeEvent(self, a0):
        # 关闭管理界面不应停止由 FastAPI 服务持有的统一 Runtime。
        if hasattr(self, "_status_timer"):
            self._status_timer.stop()
        super().closeEvent(a0)
