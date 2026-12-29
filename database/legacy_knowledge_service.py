"""Read-only SQLite knowledge adapter used for safe Obsidian synchronization.

The adapter never mutates SQLite.  It lets the optional Obsidian layer mirror
existing operational knowledge without deleting or replacing the PyQt data.
"""

from __future__ import annotations

from typing import List, Optional

from sqlalchemy import select

from database.db_manager import db_manager as default_db_manager
from database.models import CustomerServiceKnowledge, PlatformKnowledge, ProductKnowledge
from utils.logger_loguru import get_logger

logger = get_logger("LegacySQLiteKnowledgeReader")


class LegacySQLiteKnowledgeReader:
    """Read-only adapter for non-destructive SQLite-to-Obsidian synchronization."""

    def __init__(self, database_manager=None):
        self.db_manager = database_manager or default_db_manager

    def resolve_db_shop_id(self, shop_raw_id: str) -> Optional[int]:
        """Resolve a PDD raw shop id to the historical ``shops.id`` value."""
        shop = self.db_manager.get_shop("pinduoduo", str(shop_raw_id))
        return int(shop["id"]) if shop else None

    def list_customer_service_by_shop(self, db_shop_id: int) -> List[CustomerServiceKnowledge]:
        """Return detached legacy customer-service rows without modifying them."""
        with self.db_manager.Session() as session:
            stmt = (
                select(CustomerServiceKnowledge)
                .where(CustomerServiceKnowledge.shop_id == int(db_shop_id))
                .order_by(CustomerServiceKnowledge.created_at.asc(), CustomerServiceKnowledge.id.asc())
            )
            return list(session.scalars(stmt))

    def list_products_by_shop(self, db_shop_id: int) -> List[ProductKnowledge]:
        """Return detached legacy product rows without modifying them."""
        with self.db_manager.Session() as session:
            stmt = (
                select(ProductKnowledge)
                .where(ProductKnowledge.shop_id == int(db_shop_id))
                .order_by(ProductKnowledge.created_at.asc(), ProductKnowledge.id.asc())
            )
            return list(session.scalars(stmt))


    def list_platform_for_shop(self, db_shop_id: Optional[int]) -> List[PlatformKnowledge]:
        """Return global platform rules plus optional shop-level overrides."""
        with self.db_manager.Session() as session:
            condition = PlatformKnowledge.shop_id.is_(None)
            if db_shop_id is not None:
                from sqlalchemy import or_
                condition = or_(condition, PlatformKnowledge.shop_id == int(db_shop_id))
            stmt = (
                select(PlatformKnowledge)
                .where(condition)
                .order_by(PlatformKnowledge.created_at.asc(), PlatformKnowledge.id.asc())
            )
            return list(session.scalars(stmt))

    def list_customer_service_by_raw_shop_id(self, shop_raw_id: str) -> List[CustomerServiceKnowledge]:
        db_shop_id = self.resolve_db_shop_id(shop_raw_id)
        if db_shop_id is None:
            logger.warning(f"SQLite 知识同步跳过未知店铺: {shop_raw_id}")
            return []
        return self.list_customer_service_by_shop(db_shop_id)

    def list_products_by_raw_shop_id(self, shop_raw_id: str) -> List[ProductKnowledge]:
        db_shop_id = self.resolve_db_shop_id(shop_raw_id)
        if db_shop_id is None:
            logger.warning(f"SQLite 知识同步跳过未知店铺: {shop_raw_id}")
            return []
        return self.list_products_by_shop(db_shop_id)
