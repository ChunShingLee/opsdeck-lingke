"""应用内每日运营报告调度器。应用需保持运行。"""

from __future__ import annotations

from datetime import date, datetime

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from config import config
from database.operations_service import operations_service
from utils.logger_loguru import get_logger
from utils.obsidian_bridge import load_obsidian_config

logger = get_logger("ReportScheduler")


class ReportScheduler(QObject):
    report_generated = pyqtSignal(dict)
    report_failed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_date = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(60_000)
        QTimer.singleShot(1500, self._tick)

    def _tick(self):
        if not config.get("reports.enabled", True):
            return
        # 启动后若今天已存在报告，避免重复生成
        today = date.today().isoformat()
        if self._last_date is None:
            try:
                from database import db_manager
                from database.models import DailyReport
                with db_manager.session_scope() as session:
                    existed = session.query(DailyReport).filter(
                        DailyReport.report_date == today,
                        DailyReport.shop_raw_id == "all",
                    ).first()
                    if existed:
                        self._last_date = today
                        return
            except Exception:
                pass
        now = datetime.now()
        target = str(config.get("reports.daily_time", "09:00"))
        try:
            hh, mm = [int(x) for x in target.split(":", 1)]
        except Exception:
            hh, mm = 9, 0
        today = date.today().isoformat()
        if self._last_date == today:
            return
        # 启动时如果已经过日报时间，也补生成一次
        if (now.hour, now.minute) < (hh, mm):
            return
        try:
            obs = load_obsidian_config(config)
            result = operations_service.generate_daily_report(
                vault_path=obs.get("vault_path") if obs.get("enabled") else None,
                root=obs.get("root", "PDD客服"),
            )
            self._last_date = today
            logger.info(f"运营日报已生成: {result.get('output_path')}")
            self.report_generated.emit(result)
        except Exception as e:
            logger.error(f"运营日报生成失败: {e}")
            self.report_failed.emit(str(e))

    def generate_now(self):
        obs = load_obsidian_config(config)
        result = operations_service.generate_daily_report(
            vault_path=obs.get("vault_path") if obs.get("enabled") else None,
            root=obs.get("root", "PDD客服"),
        )
        self.report_generated.emit(result)
        return result
