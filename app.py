"""
应用程序入口点（macOS 适配版）

全局单例初始化顺序（重要）：
1. config           → 必须在最前面，其他模块都依赖配置
2. DI 容器           → 通过 configure_standard_services() 统一注册所有服务
3. db_manager       → 通过 DI 容器获取
4. logger           → 日志系统，依赖 config
5. queue_manager    → 通过 DI 容器获取
6. message_consumer_manager → 通过 DI 容器获取
7. status_manager   → 通过 DI 容器获取（ConnectionStatusManager 单例）
8. cache_manager    → 通过 DI 容器获取

关键原则：
- config 必须最先初始化
- DI 容器通过 configure_standard_services() 统一管理所有服务的生命周期
- UI 模块在 main() 中通过延迟加载初始化
- 业务模块间通过延迟导入（lazy import）避免循环依赖
- PDDChannel 每个 AutoReplyThread 独立实例，共享 ConnectionStatusManager
"""
import sys
import os
import platform
import time
from pathlib import Path

# macOS: 让 Qt 更早拿到正确的插件/显示环境
if platform.system() == "Darwin":
    os.environ.setdefault("QT_MAC_WANTS_LAYER", "1")

from PyQt6.QtWidgets import QApplication, QDialog

# ============================================================================
# 全局单例预初始化（确保正确的初始化顺序）
# ============================================================================
# 1. 配置必须最先加载
from config import config as _app_config

# 2. 数据库管理器（通过 DI 代理，懒加载）
from database import db_manager as _app_db_manager

# 3. 日志系统（依赖配置）
from utils.logger_loguru import get_logger as _get_logger

# 4. 配置标准服务到 DI 容器（必须在其他业务模块导入前执行）
from core.di_container import configure_standard_services
configure_standard_services(_app_config)

# ============================================================================

from utils.playwright_env import resolve_playwright_browsers_path


def get_project_root() -> Path:
    """获取项目根目录（支持 PyInstaller 打包）"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


def setup_playwright_browsers_path() -> Path:
    """跨平台设置 Playwright 浏览器安装路径"""
    return resolve_playwright_browsers_path(get_project_root())


def main():
    """应用程序主函数"""
    browsers_path = setup_playwright_browsers_path()

    app = QApplication(sys.argv)
    app.setApplicationName("PDD Mac Customer Agent")
    app.setOrganizationName("pdd-mac-customer-agent")

    logger = _get_logger("App")
    logger.info("应用程序启动...")
    logger.info(f"平台: {platform.system()} {platform.machine()}")
    logger.info(f"Playwright 浏览器路径: {browsers_path}")

    # PyQt uses the same FastAPI session/RBAC boundary as Web and SwiftUI.
    # Never silently fall back to a privileged local-owner mode.
    from core.operations_api import operations_api
    from ui.auth_ui import OperationsLoginDialog

    try:
        operations_api.health()
        operations_api.restore_session()
    except Exception as exc:
        logger.warning(f"运营服务连接或会话恢复失败: {exc}")

    if not operations_api.authenticated:
        login_dialog = OperationsLoginDialog(operations_api)
        if login_dialog.exec() != QDialog.DialogCode.Accepted:
            logger.info("用户取消登录，应用退出")
            return

    t0 = time.perf_counter()
    t_import = time.perf_counter()
    from ui.main_ui import MainWindow  # noqa: F401
    logger.info(f"  MainWindow 模块导入耗时: {time.perf_counter() - t_import:.2f}s")
    t_window = time.perf_counter()
    window = MainWindow(api_client=operations_api)
    window.show()
    logger.info(f"  MainWindow 实例化耗时: {time.perf_counter() - t_window:.2f}s")
    logger.info(f"窗口创建与显示总耗时: {time.perf_counter() - t0:.2f}s")

    # 将窗口设为应用级别的变量，防止被垃圾回收
    app.main_window = window

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
