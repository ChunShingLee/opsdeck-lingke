"""SQLite database manager facade composed from focused persistence repositories."""

from __future__ import annotations

from typing import Optional

from database.repositories.common import *
from database.repositories.accounts import AccountRepositoryMixin
from database.repositories.infrastructure import DatabaseInfrastructureMixin
from database.repositories.keywords import KeywordRepositoryMixin
from database.repositories.sensitive_words import SensitiveWordRepositoryMixin


class DatabaseManager(DatabaseInfrastructureMixin, AccountRepositoryMixin, KeywordRepositoryMixin, SensitiveWordRepositoryMixin):
    """Database lifecycle and persistence API; business orchestration lives in domain/."""


_db_instance: Optional["DatabaseManager"] = None


def get_db_manager() -> "DatabaseManager":
    global _db_instance
    try:
        from core.di_container import container
        if container.is_registered(DatabaseManager):
            return container.get(DatabaseManager)
    except ImportError:
        pass
    if _db_instance is None:
        _db_instance = DatabaseManager()
    return _db_instance


class _LazyDBProxy:
    def __getattr__(self, name: str):
        return getattr(get_db_manager(), name)


db_manager = _LazyDBProxy()
