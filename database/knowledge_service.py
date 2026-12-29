"""Obsidian-authoritative knowledge service with a non-destructive SQLite layer.

Markdown in the configured Obsidian Vault is the authoritative knowledge
content and the *only* runtime source for platform rules, product knowledge and
customer-service knowledge. SQLite remains in place for PyQt compatibility,
structured indexes, pending-write recovery, migration safety and business data.
Healthy writes update Obsidian first and refresh the SQLite projection second.
Management views may expose clearly labelled compatibility/pending rows, but
automatic replies never consume knowledge正文 from SQLite.

The service is deliberately additive: it creates missing tables through
``Base.metadata.create_all`` and never clears or drops historical knowledge.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence

from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from config import config as app_config
from database.db_manager import db_manager as default_db_manager
from database.models import (
    Base,
    CustomerServiceKnowledge,
    PlatformKnowledge,
    ProductKnowledge,
    KnowledgeSyncState,
    Shop,
)
from utils.logger_loguru import get_logger
from utils.obsidian_bridge import ObsidianBridge, ObsidianNote, load_obsidian_config

logger = get_logger("KnowledgeService")


class KnowledgeRuntimeUnavailable(RuntimeError):
    """Raised when the authoritative Obsidian runtime source is unavailable."""


@dataclass
class ProductKnowledgeRecord:
    id: str
    shop_id: int
    goods_id: int
    goods_name: str
    price: Optional[str] = None
    price_min: Optional[int] = None
    price_max: Optional[int] = None
    sold_quantity: Optional[int] = None
    thumb_url: Optional[str] = None
    specifications: Optional[str] = None
    extracted_content: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    last_extracted_at: Optional[datetime] = None
    path: str = ""
    source: str = "sqlite"
    sources: List[str] = field(default_factory=lambda: ["sqlite"])
    obsidian_id: Optional[str] = None
    sqlite_id: Optional[int] = None
    type: str = "product"
    scope: str = "shop"
    sync_status: str = "legacy_unmigrated"
    fallback_reason: Optional[str] = None


@dataclass
class CustomerServiceKnowledgeRecord:
    id: str
    shop_id: int
    title: str
    content: str
    tags: Optional[str] = None
    enabled: bool = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    path: str = ""
    source: str = "sqlite"
    sources: List[str] = field(default_factory=lambda: ["sqlite"])
    obsidian_id: Optional[str] = None
    sqlite_id: Optional[int] = None
    type: str = "cs"
    scope: str = "shop"
    sync_status: str = "legacy_unmigrated"
    fallback_reason: Optional[str] = None


@dataclass
class PlatformKnowledgeRecord:
    id: str
    shop_id: Optional[int]
    title: str
    content: str
    tags: Optional[str] = None
    enabled: bool = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    path: str = ""
    source: str = "sqlite"
    sources: List[str] = field(default_factory=lambda: ["sqlite"])
    obsidian_id: Optional[str] = None
    sqlite_id: Optional[int] = None
    type: str = "platform"
    scope: str = "global"
    sync_status: str = "legacy_unmigrated"
    fallback_reason: Optional[str] = None


_PRODUCT_FIELD_PATTERNS = {
    "goods_name": re.compile(r"^-\s*商品名称：\s*(.*?)\s*$", re.MULTILINE),
    "price": re.compile(r"^-\s*价格：\s*(.*?)\s*$", re.MULTILINE),
    "price_min": re.compile(r"^-\s*最低价：\s*(.*?)\s*$", re.MULTILINE),
    "price_max": re.compile(r"^-\s*最高价：\s*(.*?)\s*$", re.MULTILINE),
    "sold_quantity": re.compile(r"^-\s*销量：\s*(.*?)\s*$", re.MULTILINE),
    "thumb_url": re.compile(r"^-\s*主图：\s*(.*?)\s*$", re.MULTILINE),
}
_STABLE_ID_RE = re.compile(r"^(?:legacy-)?sqlite-(platform|product|cs)-(\d+)$")


def _parse_optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    match = re.search(r"-?\d+", str(value).replace(",", ""))
    return int(match.group(0)) if match else None


def _extract_section(content: str, heading: str, *, greedy: bool = False) -> str:
    if greedy:
        # 取 heading 之后到文件末尾的全部内容（适用于内嵌 ## 子标题的 section，如客服知识）
        pattern = re.compile(
            rf"^##\s+{re.escape(heading)}\s*$\n?(.*)",
            re.MULTILINE | re.DOTALL,
        )
    else:
        pattern = re.compile(
            rf"^##\s+{re.escape(heading)}\s*$\n?(.*?)(?=^##\s+|\Z)",
            re.MULTILINE | re.DOTALL,
        )
    match = pattern.search(content or "")
    return match.group(1).strip() if match else ""


def _build_product_content(
    *,
    goods_id: int,
    goods_name: str,
    price: Optional[str] = None,
    price_min: Optional[int] = None,
    price_max: Optional[int] = None,
    sold_quantity: Optional[int] = None,
    thumb_url: Optional[str] = None,
    specifications: Optional[str] = None,
    extracted_content: Optional[str] = None,
    image_urls: Optional[list] = None,
    detail_text: Optional[str] = None,
) -> str:
    lines = [
        "## 商品基础信息",
        "",
        f"- 商品 ID：`{goods_id}`",
        f"- 商品名称：{goods_name}",
    ]
    for label, value in (
        ("价格", price),
        ("最低价", price_min),
        ("最高价", price_max),
        ("销量", sold_quantity),
        ("主图", thumb_url),
    ):
        if value not in (None, ""):
            lines.append(f"- {label}：{value}")

    urls: list[str] = []
    seen: set[str] = set()
    for item in list(image_urls or []):
        url = str(item or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        urls.append(url)
    if thumb_url and str(thumb_url).strip() and str(thumb_url).strip() not in seen:
        urls.insert(0, str(thumb_url).strip())
    if urls:
        lines.extend(["", "## 主图 / 详情图", ""])
        for idx, url in enumerate(urls, 1):
            lines.append(f"{idx}. {url}")
        lines.append("")
        lines.append(f"> 共 {len(urls)} 张图（主图+轮播+详情，按抓取顺序）")

    detail = str(detail_text or "").strip()
    if detail:
        lines.extend(["", "## 详情页文案", "", detail])

    if specifications:
        spec_text: Any = specifications
        try:
            if isinstance(specifications, str):
                spec_text = json.dumps(json.loads(specifications), ensure_ascii=False, indent=2)
            else:
                spec_text = json.dumps(specifications, ensure_ascii=False, indent=2)
        except Exception:
            spec_text = str(specifications)
        lines.extend(["", "## 商品规格", "", "```json", str(spec_text), "```"])
    lines.extend(["", "## 客服知识", "", (extracted_content or "商品详情知识待提取。").strip()])
    return "\n".join(lines).strip()


def _normalize_title(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().lower()


def _tags_list(value: Optional[str] | Sequence[str]) -> List[str]:
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,，]", value) if part.strip()]
    return [str(part).strip() for part in (value or []) if str(part).strip()]


def _stable_id(note_type: str, sqlite_id: int) -> str:
    return f"sqlite-{note_type}-{int(sqlite_id)}"


def _parse_stable_id(value: Any, expected_type: Optional[str] = None) -> Optional[int]:
    match = _STABLE_ID_RE.match(str(value or ""))
    if not match or (expected_type and match.group(1) != expected_type):
        return None
    return int(match.group(2))


def _sort_time(value: Optional[datetime]) -> datetime:
    return value or datetime.min


class KnowledgeService:
    """Obsidian-authoritative service retaining SQLite as index/compatibility storage."""

    def __init__(
        self,
        config_obj=None,
        database_manager=None,
        obsidian_bridge: Optional[ObsidianBridge] = None,
    ):
        self.config_obj = config_obj or app_config
        self.db_manager = database_manager or default_db_manager
        self._injected_bridge = obsidian_bridge
        self._cached_bridge: Optional[ObsidianBridge] = None
        self._cached_bridge_key: Optional[tuple[str, str]] = None
        self._bridge_warning_key: Optional[str] = None
        self._last_bridge_error: Optional[str] = None
        engine = getattr(self.db_manager, "engine", None)
        if engine is not None:
            Base.metadata.create_all(engine)
        logger.info("KnowledgeService 初始化成功：Obsidian 知识主存 + SQLite 安全索引/兼容层")

    # ---------- infrastructure and identity ----------

    @contextmanager
    def _session(self) -> Iterator[Any]:
        session = self.db_manager.Session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_session(self):
        """Compatibility API for older PyQt callers that need a raw session."""
        return self.db_manager.Session()

    def _bridge_or_none(self) -> Optional[ObsidianBridge]:
        try:
            if self._injected_bridge is not None:
                self._injected_bridge.setup()
                self._last_bridge_error = None
                return self._injected_bridge
            cfg = load_obsidian_config(self.config_obj)
            if not cfg.get("enabled") or not cfg.get("vault_path"):
                return None
            key = (str(cfg["vault_path"]), str(cfg.get("root", "PDD客服")))
            if self._cached_bridge is None or self._cached_bridge_key != key:
                self._cached_bridge = ObsidianBridge(
                    vault_path=key[0], db_manager=self.db_manager, root=key[1]
                )
                self._cached_bridge_key = key
            self._cached_bridge.setup()
            self._bridge_warning_key = None
            self._last_bridge_error = None
            return self._cached_bridge
        except Exception as exc:
            self._last_bridge_error = f"{type(exc).__name__}: {exc}"
            warning_key = f"{type(exc).__name__}:{exc}"
            if warning_key != self._bridge_warning_key:
                logger.warning(f"Obsidian 暂不可用；SQLite 仅保留兼容数据和待同步队列：{exc}")
                self._bridge_warning_key = warning_key
            return None

    @staticmethod
    def _content_hash(content: str) -> str:
        return hashlib.sha256((content or "").encode("utf-8")).hexdigest()

    def storage_status(self) -> Dict[str, Any]:
        """Expose authoritative runtime status without advertising SQLite as fallback."""
        bridge = self._bridge_or_none()
        return {
            "primary": "obsidian",
            "obsidian_available": bridge is not None,
            "runtime_source": "obsidian" if bridge is not None else "unavailable",
            # Kept for older clients. SQLite is intentionally never a runtime fallback.
            "fallback": None,
            "fallback_reason": self._last_bridge_error if bridge is None else None,
            "pending_store": "sqlite",
            "runtime_degraded": bridge is None,
            "sqlite_preserved": True,
            "sqlite_runtime_allowed": False,
            "sections": ["platform", "product", "cs"],
        }

    def require_runtime_obsidian(self) -> ObsidianBridge:
        """Return the Vault bridge or fail closed for automatic-reply knowledge reads."""
        bridge = self._bridge_or_none()
        if bridge is None:
            reason = self._last_bridge_error or "Obsidian Vault 未启用或不可访问"
            raise KnowledgeRuntimeUnavailable(
                f"Obsidian 权威知识源不可用，已禁止使用 SQLite 旧正文自动回复：{reason}"
            )
        return bridge

    def _upsert_sync_state(
        self,
        *,
        note_id: str,
        note_type: str,
        sqlite_id: Optional[int],
        shop_raw_id: Optional[str],
        goods_id: Optional[int] = None,
        path: Optional[str] = None,
        content: str = "",
        sync_status: str = "synced",
        last_error: Optional[str] = None,
        deleted: bool = False,
    ) -> None:
        """Persist a mapping/tombstone without modifying historical knowledge tables."""
        try:
            with self._session() as session:
                state = session.scalar(select(KnowledgeSyncState).where(
                    KnowledgeSyncState.note_id == str(note_id)
                ))
                if state is None and sqlite_id is not None:
                    state = session.scalar(select(KnowledgeSyncState).where(
                        KnowledgeSyncState.note_type == note_type,
                        KnowledgeSyncState.sqlite_id == int(sqlite_id),
                    ))
                if state is None:
                    state = KnowledgeSyncState(note_id=str(note_id), note_type=note_type)
                    session.add(state)
                state.note_id = str(note_id)
                state.note_type = note_type
                state.sqlite_id = int(sqlite_id) if sqlite_id is not None else None
                state.shop_raw_id = str(shop_raw_id) if shop_raw_id not in (None, "") else None
                state.goods_id = int(goods_id) if goods_id is not None else None
                state.path = str(path) if path else None
                state.content_hash = self._content_hash(content) if content else state.content_hash
                state.sync_status = sync_status
                state.last_error = last_error
                state.deleted_at = datetime.now() if deleted else None
                state.updated_at = datetime.now()
        except Exception as exc:
            # Markdown remains authoritative even when the optional index cannot update.
            logger.warning(f"知识同步索引写入失败，Markdown 内容仍保留：{exc}")

    def _tombstones(self, note_type: str) -> tuple[set[int], set[str]]:
        try:
            with self.db_manager.Session() as session:
                states = list(session.scalars(select(KnowledgeSyncState).where(
                    KnowledgeSyncState.note_type == note_type,
                    KnowledgeSyncState.deleted_at.is_not(None),
                )))
            return (
                {int(row.sqlite_id) for row in states if row.sqlite_id is not None},
                {str(row.note_id) for row in states},
            )
        except Exception:
            return set(), set()

    def _mark_sqlite_management_record(self, record: Any, *, pending: bool = False) -> Any:
        """Label SQLite content as management-only; it is never valid runtime knowledge."""
        record.source = "sqlite_pending" if pending else "sqlite_compatibility"
        record.sources = ["sqlite"]
        record.sync_status = "offline_pending" if pending else "vault_unavailable"
        record.fallback_reason = self._last_bridge_error or "Obsidian Vault 未启用或不可访问"
        return record

    def _mark_legacy(self, record: Any) -> Any:
        record.source = "sqlite_legacy"
        record.sources = ["sqlite"]
        record.sync_status = "legacy_unmigrated"
        return record

    def _mark_note_primary(self, record: Any, *, has_sqlite: bool) -> Any:
        record.id = record.obsidian_id or record.id
        record.source = "obsidian"
        record.sources = ["obsidian", "sqlite"] if has_sqlite else ["obsidian"]
        record.sync_status = "synced" if has_sqlite else "sqlite_cache_pending"
        record.fallback_reason = None
        return record

    def _shops(self) -> List[Dict[str, Any]]:
        try:
            return list(self.db_manager.get_shops_by_channel("pinduoduo") or [])
        except Exception:
            return []

    def _resolve_raw_shop_id(self, shop_id: int | str) -> str:
        value = str(shop_id)
        for shop in self._shops():
            if str(shop.get("id")) == value or str(shop.get("shop_id")) == value:
                return str(shop.get("shop_id"))
        return value

    def _resolve_db_shop_id(self, shop_id: int | str) -> Optional[int]:
        value = str(shop_id)
        for shop in self._shops():
            if str(shop.get("id")) == value or str(shop.get("shop_id")) == value:
                return int(shop.get("id"))
        if value.isdigit():
            with self.db_manager.Session() as session:
                if session.get(Shop, int(value)) is not None:
                    return int(value)
        return None

    def _require_db_shop_id(self, shop_id: int | str) -> int:
        db_shop_id = self._resolve_db_shop_id(shop_id)
        if db_shop_id is None:
            raise ValueError(f"店铺不存在: {shop_id}")
        return db_shop_id

    @staticmethod
    def _note_time(note: ObsidianNote) -> datetime:
        try:
            return datetime.fromtimestamp(note.path.stat().st_mtime)
        except OSError:
            return datetime.now()

    def _notes(self, note_type: str, shop_id: int | str | None) -> List[ObsidianNote]:
        bridge = self._bridge_or_none()
        if bridge is None:
            return []
        raw_shop_id = self._resolve_raw_shop_id(shop_id) if shop_id is not None else ""
        try:
            notes = []
            for note in bridge.list_notes():
                if note.note_type != note_type:
                    continue
                if note_type == "platform":
                    if note.shop_id and str(note.shop_id) != raw_shop_id:
                        continue
                elif str(note.shop_id or "") != raw_shop_id:
                    continue
                notes.append(note)
            return notes
        except Exception as exc:
            logger.warning(f"Obsidian 知识读取失败，保留 SQLite 结果：{exc}")
            return []

    @staticmethod
    def _note_matches_sqlite(note: ObsidianNote, note_type: str, sqlite_id: int) -> bool:
        if note.sqlite_id == int(sqlite_id):
            return True
        parsed = _parse_stable_id(note.note_id, note_type)
        return parsed == int(sqlite_id)

    # ---------- projections and merge ----------

    @staticmethod
    def _product_from_sqlite(row: ProductKnowledge) -> ProductKnowledgeRecord:
        return ProductKnowledgeRecord(
            id=_stable_id("product", row.id),
            sqlite_id=int(row.id),
            shop_id=int(row.shop_id),
            goods_id=int(row.goods_id),
            goods_name=str(row.goods_name),
            price=row.price,
            price_min=row.price_min,
            price_max=row.price_max,
            sold_quantity=row.sold_quantity,
            thumb_url=row.thumb_url,
            specifications=row.specifications,
            extracted_content=row.extracted_content,
            created_at=row.created_at,
            updated_at=row.updated_at,
            last_extracted_at=row.last_extracted_at,
        )

    def _product_from_note(self, note: ObsidianNote) -> ProductKnowledgeRecord:
        fields: Dict[str, Optional[str]] = {}
        for key, pattern in _PRODUCT_FIELD_PATTERNS.items():
            match = pattern.search(note.content or "")
            fields[key] = match.group(1).strip().strip("`") if match else None
        specs = _extract_section(note.content, "商品规格")
        if specs.startswith("```json") and specs.endswith("```"):
            specs = specs[len("```json") : -len("```")].strip()
        when = self._note_time(note)
        return ProductKnowledgeRecord(
            id=note.note_id,
            obsidian_id=note.note_id,
            sqlite_id=note.sqlite_id,
            shop_id=self._resolve_db_shop_id(note.shop_id or "") or 0,
            goods_id=int(note.goods_id or 0),
            goods_name=fields.get("goods_name") or re.sub(r"^商品-", "", note.title).strip(),
            price=fields.get("price"),
            price_min=_parse_optional_int(fields.get("price_min")),
            price_max=_parse_optional_int(fields.get("price_max")),
            sold_quantity=_parse_optional_int(fields.get("sold_quantity")),
            thumb_url=fields.get("thumb_url"),
            specifications=specs or None,
            extracted_content=_extract_section(note.content, "客服知识", greedy=True) or note.content,
            created_at=when,
            updated_at=when,
            last_extracted_at=when,
            path=str(note.path),
            source="obsidian",
            sources=["obsidian"],
            sync_status="sqlite_cache_pending" if note.sqlite_id is None else "synced",
        )

    @staticmethod
    def _merge_product(base: ProductKnowledgeRecord, note_row: ProductKnowledgeRecord) -> ProductKnowledgeRecord:
        for name in (
            "goods_name", "price", "price_min", "price_max", "sold_quantity", "thumb_url",
            "specifications", "extracted_content",
        ):
            value = getattr(note_row, name)
            if value not in (None, ""):
                setattr(base, name, value)
        base.id = note_row.id
        base.path = note_row.path
        base.obsidian_id = note_row.obsidian_id
        base.source = "obsidian"
        base.sources = ["obsidian", "sqlite"]
        base.sync_status = "synced"
        base.fallback_reason = None
        if note_row.updated_at and (not base.updated_at or note_row.updated_at > base.updated_at):
            base.updated_at = note_row.updated_at
        return base

    @staticmethod
    def _cs_from_sqlite(row: CustomerServiceKnowledge) -> CustomerServiceKnowledgeRecord:
        return CustomerServiceKnowledgeRecord(
            id=_stable_id("cs", row.id), sqlite_id=int(row.id), shop_id=int(row.shop_id),
            title=str(row.title), content=str(row.content), tags=row.tags, enabled=bool(row.enabled),
            created_at=row.created_at, updated_at=row.updated_at,
        )

    def _cs_from_note(self, note: ObsidianNote) -> CustomerServiceKnowledgeRecord:
        when = self._note_time(note)
        return CustomerServiceKnowledgeRecord(
            id=note.note_id, obsidian_id=note.note_id, sqlite_id=note.sqlite_id,
            shop_id=self._resolve_db_shop_id(note.shop_id or "") or 0,
            title=note.title, content=note.content, tags=",".join(note.tags) or None,
            enabled=bool(note.enabled), created_at=when, updated_at=when,
            path=str(note.path), source="obsidian", sources=["obsidian"],
            sync_status="sqlite_cache_pending" if note.sqlite_id is None else "synced",
        )

    @staticmethod
    def _merge_cs(base: CustomerServiceKnowledgeRecord, note_row: CustomerServiceKnowledgeRecord) -> CustomerServiceKnowledgeRecord:
        base.title = note_row.title or base.title
        base.content = note_row.content or base.content
        base.tags = note_row.tags if note_row.tags is not None else base.tags
        base.enabled = note_row.enabled
        base.id = note_row.id
        base.path = note_row.path
        base.obsidian_id = note_row.obsidian_id
        base.source = "obsidian"
        base.sources = ["obsidian", "sqlite"]
        base.sync_status = "synced"
        base.fallback_reason = None
        if note_row.updated_at and (not base.updated_at or note_row.updated_at > base.updated_at):
            base.updated_at = note_row.updated_at
        return base

    @staticmethod
    def _platform_from_sqlite(row: PlatformKnowledge) -> PlatformKnowledgeRecord:
        return PlatformKnowledgeRecord(
            id=_stable_id("platform", row.id), sqlite_id=int(row.id),
            shop_id=int(row.shop_id) if row.shop_id is not None else None,
            title=str(row.title), content=str(row.content), tags=row.tags, enabled=bool(row.enabled),
            created_at=row.created_at, updated_at=row.updated_at,
            scope="shop" if row.shop_id is not None else "global",
        )

    def _platform_from_note(self, note: ObsidianNote) -> PlatformKnowledgeRecord:
        when = self._note_time(note)
        db_shop_id = self._resolve_db_shop_id(note.shop_id) if note.shop_id else None
        return PlatformKnowledgeRecord(
            id=note.note_id, obsidian_id=note.note_id, sqlite_id=note.sqlite_id,
            shop_id=db_shop_id, title=note.title, content=note.content,
            tags=",".join(note.tags) or None, enabled=bool(note.enabled),
            created_at=when, updated_at=when, path=str(note.path),
            source="obsidian", sources=["obsidian"], scope="shop" if note.shop_id else "global",
            sync_status="sqlite_cache_pending" if note.sqlite_id is None else "synced",
        )

    @staticmethod
    def _merge_platform(base: PlatformKnowledgeRecord, note_row: PlatformKnowledgeRecord) -> PlatformKnowledgeRecord:
        base.title = note_row.title or base.title
        base.content = note_row.content or base.content
        base.tags = note_row.tags if note_row.tags is not None else base.tags
        base.enabled = note_row.enabled
        base.id = note_row.id
        base.path = note_row.path
        base.obsidian_id = note_row.obsidian_id
        base.source = "obsidian"
        base.sources = ["obsidian", "sqlite"]
        base.sync_status = "synced"
        base.fallback_reason = None
        if note_row.updated_at and (not base.updated_at or note_row.updated_at > base.updated_at):
            base.updated_at = note_row.updated_at
        return base

    # ---------- Obsidian-primary writes and SQLite projections ----------

    def _matching_notes(
        self,
        *,
        note_type: str,
        sqlite_id: int,
        shop_id: Optional[int],
        title: str,
        goods_id: Optional[int] = None,
    ) -> List[ObsidianNote]:
        notes = self._notes(note_type, shop_id)
        exact = [note for note in notes if self._note_matches_sqlite(note, note_type, sqlite_id)]
        if exact:
            return exact
        if note_type == "product" and goods_id is not None:
            return [note for note in notes if note.goods_id == int(goods_id)]
        expected_scope = "shop" if shop_id is not None else "global"
        return [
            note for note in notes
            if _normalize_title(note.title) == _normalize_title(title)
            and ("shop" if note.shop_id else "global") == expected_scope
        ]

    # Legacy SQLite→Markdown migration lives in ``ObsidianBridge``.
    # Runtime CRUD below is deliberately Obsidian-first.

    # ---------- product knowledge ----------

    def list_products_by_shop(self, shop_id: int | str) -> List[ProductKnowledgeRecord]:
        bridge = self._bridge_or_none()
        tombstone_sqlite, tombstone_notes = self._tombstones("product")
        db_shop_id = self._resolve_db_shop_id(shop_id)
        rows: List[ProductKnowledgeRecord] = []
        if db_shop_id is not None:
            with self.db_manager.Session() as session:
                stmt = (
                    select(ProductKnowledge)
                    .where(ProductKnowledge.shop_id == db_shop_id)
                    .order_by(ProductKnowledge.updated_at.desc(), ProductKnowledge.id.desc())
                )
                rows = [
                    self._product_from_sqlite(row) for row in session.scalars(stmt)
                    if int(row.id) not in tombstone_sqlite
                ]
        if bridge is None:
            return sorted(
                [self._mark_sqlite_management_record(row) for row in rows],
                key=lambda row: _sort_time(row.updated_at), reverse=True,
            )

        by_goods = {row.goods_id: row for row in rows}
        matched_sqlite: set[int] = set()
        for note in self._notes("product", shop_id):
            if note.note_id in tombstone_notes:
                continue
            note_row = self._product_from_note(note)
            existing = by_goods.get(note_row.goods_id)
            if existing:
                matched_sqlite.add(int(existing.sqlite_id))
                self._merge_product(existing, note_row)
                row = existing
            else:
                row = self._mark_note_primary(note_row, has_sqlite=False)
                by_goods[note_row.goods_id] = row
            self._upsert_sync_state(
                note_id=note.note_id, note_type="product", sqlite_id=row.sqlite_id,
                shop_raw_id=note.shop_id, goods_id=note.goods_id, path=str(note.path),
                content=note.content, sync_status=row.sync_status,
            )
        for row in by_goods.values():
            if row.source == "sqlite":
                self._mark_legacy(row)
        return sorted(by_goods.values(), key=lambda row: _sort_time(row.updated_at), reverse=True)

    def count_products_by_shop(self, shop_id: int | str) -> int:
        return len(self.list_products_by_shop(shop_id))

    def get_product_by_goods_id(self, shop_id: int | str, goods_id: int) -> Optional[ProductKnowledgeRecord]:
        return next((row for row in self.list_products_by_shop(shop_id) if row.goods_id == int(goods_id)), None)

    def get_product_by_id(self, product_id: str | int) -> Optional[ProductKnowledgeRecord]:
        sqlite_id = _parse_stable_id(product_id, "product")
        if sqlite_id is None and str(product_id).isdigit():
            sqlite_id = int(product_id)
        if sqlite_id is not None:
            with self.db_manager.Session() as session:
                row = session.get(ProductKnowledge, sqlite_id)
                if row is None:
                    return None
                shop_id, goods_id = row.shop_id, row.goods_id
            return self.get_product_by_goods_id(shop_id, goods_id)
        bridge = self._bridge_or_none()
        note = bridge.get_note(str(product_id)) if bridge else None
        if not note or note.note_type != "product":
            return None
        merged = self.get_product_by_goods_id(note.shop_id or "", int(note.goods_id or 0))
        return merged or self._product_from_note(note)

    def add_or_update_product(
        self,
        shop_id: int | str,
        goods_id: int,
        goods_name: str,
        price: Optional[str] = None,
        price_min: Optional[int] = None,
        price_max: Optional[int] = None,
        sold_quantity: Optional[int] = None,
        thumb_url: Optional[str] = None,
        specifications: Optional[str] = None,
        extracted_content: Optional[str] = None,
        image_urls: Optional[list] = None,
        detail_text: Optional[str] = None,
    ) -> ProductKnowledgeRecord:
        """Create or update a product with Markdown as the authoritative copy."""
        db_shop_id = self._require_db_shop_id(shop_id)
        raw_shop_id = self._resolve_raw_shop_id(shop_id)
        current = self.get_product_by_goods_id(shop_id, int(goods_id))
        values = {
            "goods_name": goods_name or (current.goods_name if current else f"goods_{goods_id}"),
            "price": price if price is not None else (current.price if current else None),
            "price_min": price_min if price_min is not None else (current.price_min if current else None),
            "price_max": price_max if price_max is not None else (current.price_max if current else None),
            "sold_quantity": sold_quantity if sold_quantity is not None else (current.sold_quantity if current else None),
            "thumb_url": thumb_url if thumb_url is not None else (current.thumb_url if current else None),
            "specifications": specifications if specifications is not None else (current.specifications if current else None),
            "extracted_content": extracted_content if extracted_content is not None else (current.extracted_content if current else None),
        }
        content = _build_product_content(
            goods_id=int(goods_id),
            image_urls=image_urls,
            detail_text=detail_text,
            **values,
        )
        bridge = self._bridge_or_none()
        note: Optional[ObsidianNote] = None
        if bridge is not None:
            try:
                saved = bridge.upsert_product_note(
                    shop_id=raw_shop_id,
                    goods_id=int(goods_id),
                    title=f"商品-{values['goods_name']}",
                    content=content,
                    tags=["商品", f"goods-{goods_id}"],
                    note_id=current.obsidian_id if current else str(uuid.uuid4()),
                    sqlite_id=current.sqlite_id if current else None,
                )
                note = bridge.get_note(saved["id"])
            except Exception as exc:
                self._last_bridge_error = f"{type(exc).__name__}: {exc}"
                logger.error(f"Obsidian 产品知识写入失败，改存显式离线待同步项：{exc}")

        if note is None:
            with self._session() as session:
                row = session.scalar(select(ProductKnowledge).where(
                    ProductKnowledge.shop_id == db_shop_id,
                    ProductKnowledge.goods_id == int(goods_id),
                ))
                if row is None:
                    row = ProductKnowledge(
                        shop_id=db_shop_id, goods_id=int(goods_id), goods_name=values["goods_name"]
                    )
                    session.add(row)
                for name, value in values.items():
                    setattr(row, name, value)
                row.updated_at = datetime.now()
                if specifications is not None or extracted_content is not None:
                    row.last_extracted_at = datetime.now()
                session.flush()
                record = self._product_from_sqlite(row)
            self._upsert_sync_state(
                note_id=(current.obsidian_id if current else record.id),
                note_type="product", sqlite_id=record.sqlite_id, shop_raw_id=raw_shop_id,
                goods_id=int(goods_id), content=content, sync_status="offline_pending",
                last_error=self._last_bridge_error,
            )
            return self._mark_sqlite_management_record(record, pending=True)

        sqlite_id = current.sqlite_id if current else note.sqlite_id
        try:
            with self._session() as session:
                row = session.scalar(select(ProductKnowledge).where(
                    ProductKnowledge.shop_id == db_shop_id,
                    ProductKnowledge.goods_id == int(goods_id),
                ))
                if row is None:
                    row = ProductKnowledge(
                        shop_id=db_shop_id, goods_id=int(goods_id), goods_name=values["goods_name"]
                    )
                    session.add(row)
                for name, value in values.items():
                    setattr(row, name, value)
                row.updated_at = datetime.now()
                if specifications is not None or extracted_content is not None:
                    row.last_extracted_at = datetime.now()
                session.flush()
                sqlite_id = int(row.id)
            if note.sqlite_id != sqlite_id:
                bridge.update_note(note.note_id, sqlite_id=sqlite_id)
                note = bridge.get_note(note.note_id) or note
        except Exception as exc:
            logger.warning(f"Obsidian 产品知识已保存，SQLite 兼容缓存更新失败：{exc}")

        record = self._product_from_note(note)
        record.sqlite_id = sqlite_id
        self._mark_note_primary(record, has_sqlite=sqlite_id is not None)
        self._upsert_sync_state(
            note_id=note.note_id, note_type="product", sqlite_id=sqlite_id,
            shop_raw_id=note.shop_id, goods_id=int(goods_id), path=str(note.path),
            content=note.content, sync_status=record.sync_status,
        )
        return record

    def update_product(self, product_id: str | int, **changes: Any) -> Optional[ProductKnowledgeRecord]:
        current = self.get_product_by_id(product_id)
        if current is None:
            return None
        allowed = {
            "goods_name", "price", "price_min", "price_max", "sold_quantity", "thumb_url",
            "specifications", "extracted_content",
        }
        values = {name: getattr(current, name) for name in allowed}
        for name, value in changes.items():
            if name in allowed and value is not None:
                values[name] = value
        return self.add_or_update_product(
            current.shop_id, current.goods_id, values.pop("goods_name"), **values
        )

    def update_product_extracted_content(
        self,
        shop_id: int | str,
        goods_id: int,
        specifications: Optional[str] = None,
        extracted_content: Optional[str] = None,
    ) -> bool:
        row = self.get_product_by_goods_id(shop_id, goods_id)
        if row is None:
            return False
        return self.update_product(
            row.id, specifications=specifications, extracted_content=extracted_content
        ) is not None

    def delete_product(self, product_id: str | int) -> bool:
        current = self.get_product_by_id(product_id)
        if current is None:
            return False
        bridge = self._bridge_or_none()
        if bridge is None:
            raise ValueError("Obsidian Vault 不可用，已阻止删除以避免主存与 SQLite 副本不一致")
        note_ids: List[str] = []
        if current.obsidian_id and bridge.get_note(current.obsidian_id):
            note_ids.append(current.obsidian_id)
        if not note_ids:
            note_ids = [note.note_id for note in self._matching_notes(
                note_type="product", sqlite_id=current.sqlite_id or -1,
                shop_id=current.shop_id, title=f"商品-{current.goods_name}",
                goods_id=current.goods_id,
            )]
        for note_id in note_ids:
            bridge.delete_note(note_id)
        tombstone_id = current.obsidian_id or (note_ids[0] if note_ids else current.id)
        self._upsert_sync_state(
            note_id=tombstone_id, note_type="product", sqlite_id=current.sqlite_id,
            shop_raw_id=self._resolve_raw_shop_id(current.shop_id), goods_id=current.goods_id,
            content=current.extracted_content or current.specifications or "",
            sync_status="deleted", deleted=True,
        )
        if current.sqlite_id is not None:
            try:
                with self._session() as session:
                    row = session.get(ProductKnowledge, current.sqlite_id)
                    if row is not None:
                        session.delete(row)
            except Exception as exc:
                logger.warning(f"Obsidian 产品知识已删除；SQLite 旧副本由墓碑屏蔽：{exc}")
        return bool(note_ids or current.sqlite_id is not None)

    def clear_products_by_shop(self, shop_id: int | str) -> int:
        rows = self.list_products_by_shop(shop_id)
        return sum(1 for row in rows if self.delete_product(row.id))

    # ---------- customer service knowledge ----------

    def list_customer_service_with_disabled(self, shop_id: int | str) -> List[CustomerServiceKnowledgeRecord]:
        bridge = self._bridge_or_none()
        tombstone_sqlite, tombstone_notes = self._tombstones("cs")
        db_shop_id = self._resolve_db_shop_id(shop_id)
        rows: List[CustomerServiceKnowledgeRecord] = []
        if db_shop_id is not None:
            with self.db_manager.Session() as session:
                stmt = (
                    select(CustomerServiceKnowledge)
                    .where(CustomerServiceKnowledge.shop_id == db_shop_id)
                    .order_by(CustomerServiceKnowledge.updated_at.desc(), CustomerServiceKnowledge.id.desc())
                )
                rows = [
                    self._cs_from_sqlite(row) for row in session.scalars(stmt)
                    if int(row.id) not in tombstone_sqlite
                ]
        if bridge is None:
            return sorted(
                [self._mark_sqlite_management_record(row) for row in rows],
                key=lambda row: _sort_time(row.updated_at), reverse=True,
            )

        by_id = {row.sqlite_id: row for row in rows if row.sqlite_id is not None}
        used: set[int] = set()
        for note in self._notes("cs", shop_id):
            if note.note_id in tombstone_notes:
                continue
            note_row = self._cs_from_note(note)
            match_id = note.sqlite_id or _parse_stable_id(note.note_id, "cs")
            existing = by_id.get(match_id) if match_id is not None else None
            if existing is None:
                existing = next((
                    row for row in rows
                    if row.sqlite_id not in used and _normalize_title(row.title) == _normalize_title(note.title)
                ), None)
            if existing:
                used.add(int(existing.sqlite_id))
                self._merge_cs(existing, note_row)
                row = existing
            else:
                row = self._mark_note_primary(note_row, has_sqlite=False)
                rows.append(row)
            self._upsert_sync_state(
                note_id=note.note_id, note_type="cs", sqlite_id=row.sqlite_id,
                shop_raw_id=note.shop_id, path=str(note.path), content=note.content,
                sync_status=row.sync_status,
            )
        for row in rows:
            if row.source == "sqlite":
                self._mark_legacy(row)
        return sorted(rows, key=lambda row: _sort_time(row.updated_at), reverse=True)

    def list_customer_service_by_shop(self, shop_id: int | str) -> List[CustomerServiceKnowledgeRecord]:
        return [row for row in self.list_customer_service_with_disabled(shop_id) if row.enabled]

    def count_customer_service_by_shop(self, shop_id: int | str) -> int:
        return len(self.list_customer_service_with_disabled(shop_id))

    def get_customer_service_by_id(self, cs_id: str | int) -> Optional[CustomerServiceKnowledgeRecord]:
        sqlite_id = _parse_stable_id(cs_id, "cs")
        if sqlite_id is None and str(cs_id).isdigit():
            sqlite_id = int(cs_id)
        if sqlite_id is not None:
            with self.db_manager.Session() as session:
                row = session.get(CustomerServiceKnowledge, sqlite_id)
                if row is None:
                    return None
                shop_id = row.shop_id
            return next((row for row in self.list_customer_service_with_disabled(shop_id) if row.sqlite_id == sqlite_id), None)
        bridge = self._bridge_or_none()
        note = bridge.get_note(str(cs_id)) if bridge else None
        if not note or note.note_type != "cs":
            return None
        return next((
            row for row in self.list_customer_service_with_disabled(note.shop_id or "")
            if row.obsidian_id == note.note_id or row.id == note.note_id
        ), self._cs_from_note(note))

    def add_customer_service(
        self,
        shop_id: int | str,
        title: str,
        content: str,
        tags: Optional[str] = None,
        enabled: bool = True,
    ) -> CustomerServiceKnowledgeRecord:
        db_shop_id = self._require_db_shop_id(shop_id)
        raw_shop_id = self._resolve_raw_shop_id(shop_id)
        bridge = self._bridge_or_none()
        note: Optional[ObsidianNote] = None
        if bridge is not None:
            try:
                created = bridge.create_note(
                    shop_id=raw_shop_id, title=title, content=content,
                    tags=_tags_list(tags), enabled=enabled, note_type="cs",
                    note_id=str(uuid.uuid4()),
                )
                note = bridge.get_note(created["id"])
            except Exception as exc:
                self._last_bridge_error = f"{type(exc).__name__}: {exc}"
                logger.error(f"Obsidian 客服知识写入失败，改存显式离线待同步项：{exc}")

        if note is None:
            with self._session() as session:
                row = CustomerServiceKnowledge(
                    shop_id=db_shop_id, title=title, content=content, tags=tags, enabled=enabled
                )
                session.add(row)
                session.flush()
                record = self._cs_from_sqlite(row)
            self._upsert_sync_state(
                note_id=record.id, note_type="cs", sqlite_id=record.sqlite_id,
                shop_raw_id=raw_shop_id, content=content, sync_status="offline_pending",
                last_error=self._last_bridge_error,
            )
            return self._mark_sqlite_management_record(record, pending=True)

        sqlite_id: Optional[int] = None
        try:
            with self._session() as session:
                row = CustomerServiceKnowledge(
                    shop_id=db_shop_id, title=note.title, content=note.content,
                    tags=",".join(note.tags) or None, enabled=note.enabled,
                )
                session.add(row)
                session.flush()
                sqlite_id = int(row.id)
            bridge.update_note(note.note_id, sqlite_id=sqlite_id)
            note = bridge.get_note(note.note_id) or note
        except Exception as exc:
            logger.warning(f"Obsidian 已保存，SQLite 客服知识缓存更新失败：{exc}")
        record = self._cs_from_note(note)
        record.sqlite_id = sqlite_id or note.sqlite_id
        self._mark_note_primary(record, has_sqlite=record.sqlite_id is not None)
        self._upsert_sync_state(
            note_id=note.note_id, note_type="cs", sqlite_id=record.sqlite_id,
            shop_raw_id=note.shop_id, path=str(note.path), content=note.content,
            sync_status=record.sync_status,
        )
        return record

    def update_customer_service(
        self,
        cs_id: str | int,
        title: Optional[str] = None,
        content: Optional[str] = None,
        tags: Optional[str] = None,
        enabled: Optional[bool] = None,
    ) -> Optional[CustomerServiceKnowledgeRecord]:
        current = self.get_customer_service_by_id(cs_id)
        if current is None:
            return None
        next_title = title if title is not None else current.title
        next_content = content if content is not None else current.content
        next_tags = tags if tags is not None else current.tags
        next_enabled = enabled if enabled is not None else current.enabled
        raw_shop_id = self._resolve_raw_shop_id(current.shop_id)
        bridge = self._bridge_or_none()

        if bridge is not None:
            try:
                note = bridge.get_note(current.obsidian_id or str(cs_id)) if current.obsidian_id else None
                if note is not None:
                    payload = bridge.update_note(
                        note.note_id, shop_id=raw_shop_id, title=next_title,
                        content=next_content, tags=_tags_list(next_tags),
                        enabled=next_enabled, note_type="cs", sqlite_id=current.sqlite_id,
                    )
                else:
                    payload = bridge.create_note(
                        shop_id=raw_shop_id, title=next_title, content=next_content,
                        tags=_tags_list(next_tags), enabled=next_enabled, note_type="cs",
                        note_id=str(uuid.uuid4()), sqlite_id=current.sqlite_id,
                    )
                note = bridge.get_note(payload["id"])
                if note is None:
                    raise RuntimeError("Obsidian 更新后无法重新读取知识笔记")
                sqlite_id = current.sqlite_id
                try:
                    with self._session() as session:
                        row = session.get(CustomerServiceKnowledge, sqlite_id) if sqlite_id is not None else None
                        if row is None:
                            row = CustomerServiceKnowledge(shop_id=self._require_db_shop_id(current.shop_id))
                            session.add(row)
                        row.title = note.title
                        row.content = note.content
                        row.tags = ",".join(note.tags) or None
                        row.enabled = note.enabled
                        row.updated_at = datetime.now()
                        session.flush()
                        sqlite_id = int(row.id)
                    if note.sqlite_id != sqlite_id:
                        bridge.update_note(note.note_id, sqlite_id=sqlite_id)
                        note = bridge.get_note(note.note_id) or note
                except Exception as exc:
                    logger.warning(f"Obsidian 已更新，SQLite 客服知识缓存刷新失败：{exc}")
                record = self._cs_from_note(note)
                record.sqlite_id = sqlite_id or note.sqlite_id
                self._mark_note_primary(record, has_sqlite=record.sqlite_id is not None)
                self._upsert_sync_state(
                    note_id=note.note_id, note_type="cs", sqlite_id=record.sqlite_id,
                    shop_raw_id=note.shop_id, path=str(note.path), content=note.content,
                    sync_status=record.sync_status,
                )
                return record
            except Exception as exc:
                self._last_bridge_error = f"{type(exc).__name__}: {exc}"
                logger.error(f"Obsidian 客服知识更新失败，SQLite 仅记录离线待同步变更：{exc}")

        if current.sqlite_id is None:
            raise ValueError("Obsidian 不可用，且该知识没有 SQLite 兼容副本，无法安全更新")
        with self._session() as session:
            row = session.get(CustomerServiceKnowledge, current.sqlite_id)
            if row is None:
                return None
            row.title, row.content, row.tags, row.enabled = next_title, next_content, next_tags, next_enabled
            row.updated_at = datetime.now()
            session.flush()
            record = self._cs_from_sqlite(row)
        self._upsert_sync_state(
            note_id=current.obsidian_id or record.id, note_type="cs", sqlite_id=record.sqlite_id,
            shop_raw_id=raw_shop_id, content=next_content, sync_status="offline_pending",
            last_error=self._last_bridge_error,
        )
        return self._mark_sqlite_management_record(record, pending=True)

    def delete_customer_service(self, cs_id: str | int) -> bool:
        current = self.get_customer_service_by_id(cs_id)
        if current is None:
            return False
        bridge = self._bridge_or_none()
        if bridge is None:
            raise ValueError("Obsidian Vault 不可用，已阻止删除以避免主存与 SQLite 副本不一致")
        note_ids: List[str] = []
        if current.obsidian_id and bridge.get_note(current.obsidian_id):
            note_ids.append(current.obsidian_id)
        if not note_ids and current.sqlite_id is not None:
            note_ids = [note.note_id for note in self._matching_notes(
                note_type="cs", sqlite_id=current.sqlite_id, shop_id=current.shop_id,
                title=current.title,
            )]
        for note_id in note_ids:
            bridge.delete_note(note_id)
        tombstone_id = current.obsidian_id or (note_ids[0] if note_ids else current.id)
        self._upsert_sync_state(
            note_id=tombstone_id, note_type="cs", sqlite_id=current.sqlite_id,
            shop_raw_id=self._resolve_raw_shop_id(current.shop_id), content=current.content,
            sync_status="deleted", deleted=True,
        )
        if current.sqlite_id is not None:
            try:
                with self._session() as session:
                    row = session.get(CustomerServiceKnowledge, current.sqlite_id)
                    if row is not None:
                        session.delete(row)
            except Exception as exc:
                logger.warning(f"Obsidian 客服知识已删除；SQLite 旧副本由墓碑屏蔽：{exc}")
        return bool(note_ids or current.sqlite_id is not None)

    def batch_import_customer_service(self, shop_id: int | str, rows: List[Dict[str, Any]]) -> tuple[int, int]:
        existing = {(row.title, row.content) for row in self.list_customer_service_with_disabled(shop_id)}
        success = skipped = 0
        for item in rows:
            title = str(item.get("title") or "").strip() or "未命名知识"
            content = str(item.get("content") or "").strip()
            if not content or (title, content) in existing:
                skipped += 1
                continue
            self.add_customer_service(shop_id, title, content, item.get("tags"), True)
            existing.add((title, content))
            success += 1
        return success, skipped

    def filter_customer_service_by_tag(self, shop_id: int | str, tag: str) -> List[CustomerServiceKnowledgeRecord]:
        return [
            row for row in self.list_customer_service_by_shop(shop_id)
            if tag in _tags_list(row.tags)
        ]

    def get_all_tags(self, shop_id: int | str) -> List[str]:
        return sorted({
            tag for row in self.list_customer_service_with_disabled(shop_id) for tag in _tags_list(row.tags)
        })

    # ---------- platform rules ----------

    def list_platform_knowledge(
        self, shop_id: int | str, *, include_disabled: bool = True
    ) -> List[PlatformKnowledgeRecord]:
        bridge = self._bridge_or_none()
        tombstone_sqlite, tombstone_notes = self._tombstones("platform")
        db_shop_id = self._resolve_db_shop_id(shop_id)
        rows: List[PlatformKnowledgeRecord] = []
        with self.db_manager.Session() as session:
            condition = PlatformKnowledge.shop_id.is_(None)
            if db_shop_id is not None:
                condition = or_(condition, PlatformKnowledge.shop_id == db_shop_id)
            stmt = select(PlatformKnowledge).where(condition).order_by(
                PlatformKnowledge.updated_at.desc(), PlatformKnowledge.id.desc()
            )
            rows = [
                self._platform_from_sqlite(row) for row in session.scalars(stmt)
                if int(row.id) not in tombstone_sqlite
            ]
        if bridge is None:
            result = sorted(
                [self._mark_sqlite_management_record(row) for row in rows],
                key=lambda row: _sort_time(row.updated_at), reverse=True,
            )
            return result if include_disabled else [row for row in result if row.enabled]

        by_id = {row.sqlite_id: row for row in rows if row.sqlite_id is not None}
        used: set[int] = set()
        for note in self._notes("platform", shop_id):
            if note.note_id in tombstone_notes:
                continue
            note_row = self._platform_from_note(note)
            match_id = note.sqlite_id or _parse_stable_id(note.note_id, "platform")
            existing = by_id.get(match_id) if match_id is not None else None
            if existing is None:
                existing = next((
                    row for row in rows
                    if row.sqlite_id not in used and row.scope == note_row.scope
                    and _normalize_title(row.title) == _normalize_title(note.title)
                ), None)
            if existing:
                used.add(int(existing.sqlite_id))
                self._merge_platform(existing, note_row)
                row = existing
            else:
                row = self._mark_note_primary(note_row, has_sqlite=False)
                rows.append(row)
            self._upsert_sync_state(
                note_id=note.note_id, note_type="platform", sqlite_id=row.sqlite_id,
                shop_raw_id=note.shop_id, path=str(note.path), content=note.content,
                sync_status=row.sync_status,
            )
        for row in rows:
            if row.source == "sqlite":
                self._mark_legacy(row)
        result = sorted(rows, key=lambda row: _sort_time(row.updated_at), reverse=True)
        return result if include_disabled else [row for row in result if row.enabled]

    def get_platform_by_id(self, platform_id: str | int, shop_id: int | str | None = None) -> Optional[PlatformKnowledgeRecord]:
        sqlite_id = _parse_stable_id(platform_id, "platform")
        if sqlite_id is None and str(platform_id).isdigit():
            sqlite_id = int(platform_id)
        if sqlite_id is not None:
            with self.db_manager.Session() as session:
                row = session.get(PlatformKnowledge, sqlite_id)
                if row is None:
                    return None
                lookup_shop = row.shop_id if row.shop_id is not None else shop_id
            if lookup_shop is None:
                return self._platform_from_sqlite(row)
            return next((r for r in self.list_platform_knowledge(lookup_shop) if r.sqlite_id == sqlite_id), None)
        bridge = self._bridge_or_none()
        note = bridge.get_note(str(platform_id)) if bridge else None
        if not note or note.note_type != "platform":
            return None
        lookup_shop = note.shop_id or shop_id
        if lookup_shop is None:
            return self._platform_from_note(note)
        return next((
            row for row in self.list_platform_knowledge(lookup_shop)
            if row.obsidian_id == note.note_id or row.id == note.note_id
        ), self._platform_from_note(note))

    def add_platform_knowledge(
        self,
        shop_id: int | str | None,
        title: str,
        content: str,
        tags: Optional[str] = None,
        enabled: bool = True,
        scope: str = "shop",
    ) -> PlatformKnowledgeRecord:
        """Create a platform rule in Obsidian, then refresh the SQLite cache."""
        is_global = scope == "global" or shop_id is None
        db_shop_id = None if is_global else self._require_db_shop_id(shop_id)
        raw_shop_id = None if is_global else self._resolve_raw_shop_id(shop_id)
        bridge = self._bridge_or_none()
        note: Optional[ObsidianNote] = None
        if bridge is not None:
            try:
                created = bridge.create_note(
                    shop_id=raw_shop_id, title=title, content=content,
                    tags=_tags_list(tags), enabled=enabled, note_type="platform",
                    note_id=str(uuid.uuid4()),
                )
                note = bridge.get_note(created["id"])
            except Exception as exc:
                self._last_bridge_error = f"{type(exc).__name__}: {exc}"
                logger.error(f"Obsidian 平台规则写入失败，改存显式离线待同步项：{exc}")

        if note is None:
            with self._session() as session:
                row = PlatformKnowledge(
                    shop_id=db_shop_id, title=title, content=content, tags=tags, enabled=enabled
                )
                session.add(row)
                session.flush()
                record = self._platform_from_sqlite(row)
            self._upsert_sync_state(
                note_id=record.id, note_type="platform", sqlite_id=record.sqlite_id,
                shop_raw_id=raw_shop_id, content=content, sync_status="offline_pending",
                last_error=self._last_bridge_error,
            )
            return self._mark_sqlite_management_record(record, pending=True)

        sqlite_id: Optional[int] = None
        try:
            with self._session() as session:
                row = PlatformKnowledge(
                    shop_id=db_shop_id, title=note.title, content=note.content,
                    tags=",".join(note.tags) or None, enabled=note.enabled,
                )
                session.add(row)
                session.flush()
                sqlite_id = int(row.id)
            bridge.update_note(note.note_id, sqlite_id=sqlite_id)
            note = bridge.get_note(note.note_id) or note
        except Exception as exc:
            logger.warning(f"Obsidian 平台规则已保存，SQLite 兼容缓存更新失败：{exc}")
        record = self._platform_from_note(note)
        record.sqlite_id = sqlite_id or note.sqlite_id
        self._mark_note_primary(record, has_sqlite=record.sqlite_id is not None)
        self._upsert_sync_state(
            note_id=note.note_id, note_type="platform", sqlite_id=record.sqlite_id,
            shop_raw_id=note.shop_id, path=str(note.path), content=note.content,
            sync_status=record.sync_status,
        )
        return record

    def update_platform_knowledge(
        self,
        platform_id: str | int,
        *,
        shop_id: int | str | None = None,
        title: Optional[str] = None,
        content: Optional[str] = None,
        tags: Optional[str] = None,
        enabled: Optional[bool] = None,
        scope: Optional[str] = None,
    ) -> Optional[PlatformKnowledgeRecord]:
        current = self.get_platform_by_id(platform_id, shop_id)
        if current is None:
            return None
        next_scope = scope or current.scope
        next_title = title if title is not None else current.title
        next_content = content if content is not None else current.content
        next_tags = tags if tags is not None else current.tags
        next_enabled = enabled if enabled is not None else current.enabled
        target_shop = shop_id if shop_id is not None else current.shop_id
        is_global = next_scope == "global"
        db_shop_id = None if is_global else self._require_db_shop_id(target_shop)
        raw_shop_id = None if is_global else self._resolve_raw_shop_id(target_shop)
        bridge = self._bridge_or_none()

        if bridge is not None:
            try:
                note: Optional[ObsidianNote] = None
                if current.obsidian_id:
                    note = bridge.get_note(current.obsidian_id)
                if note is not None:
                    saved = bridge.update_note(
                        note.note_id, shop_id=raw_shop_id, title=next_title,
                        content=next_content, tags=_tags_list(next_tags), enabled=next_enabled,
                        note_type="platform", sqlite_id=current.sqlite_id,
                    )
                else:
                    saved = bridge.create_note(
                        shop_id=raw_shop_id, title=next_title, content=next_content,
                        tags=_tags_list(next_tags), enabled=next_enabled, note_type="platform",
                        note_id=current.obsidian_id or str(uuid.uuid4()),
                        sqlite_id=current.sqlite_id,
                    )
                note = bridge.get_note(saved["id"])
                sqlite_id = current.sqlite_id
                try:
                    with self._session() as session:
                        row = session.get(PlatformKnowledge, sqlite_id) if sqlite_id is not None else None
                        if row is None:
                            row = PlatformKnowledge(shop_id=db_shop_id, title=next_title, content=next_content)
                            session.add(row)
                        row.shop_id = db_shop_id
                        row.title, row.content, row.tags, row.enabled = (
                            next_title, next_content, next_tags, next_enabled
                        )
                        row.updated_at = datetime.now()
                        session.flush()
                        sqlite_id = int(row.id)
                    if note and note.sqlite_id != sqlite_id:
                        bridge.update_note(note.note_id, sqlite_id=sqlite_id)
                        note = bridge.get_note(note.note_id) or note
                except Exception as exc:
                    logger.warning(f"Obsidian 平台规则已更新，SQLite 兼容缓存刷新失败：{exc}")
                if note is None:
                    raise RuntimeError("平台规则 Markdown 保存后未能重新读取")
                record = self._platform_from_note(note)
                record.sqlite_id = sqlite_id or note.sqlite_id
                self._mark_note_primary(record, has_sqlite=record.sqlite_id is not None)
                self._upsert_sync_state(
                    note_id=note.note_id, note_type="platform", sqlite_id=record.sqlite_id,
                    shop_raw_id=note.shop_id, path=str(note.path), content=note.content,
                    sync_status=record.sync_status,
                )
                return record
            except Exception as exc:
                self._last_bridge_error = f"{type(exc).__name__}: {exc}"
                logger.error(f"Obsidian 平台规则更新失败，SQLite 仅记录离线待同步变更：{exc}")

        if current.sqlite_id is None:
            raise ValueError("Obsidian 不可用，且该平台规则没有 SQLite 兼容副本，无法安全更新")
        with self._session() as session:
            row = session.get(PlatformKnowledge, current.sqlite_id)
            if row is None:
                return None
            row.shop_id = db_shop_id
            row.title, row.content, row.tags, row.enabled = next_title, next_content, next_tags, next_enabled
            row.updated_at = datetime.now()
            session.flush()
            record = self._platform_from_sqlite(row)
        self._upsert_sync_state(
            note_id=current.obsidian_id or record.id, note_type="platform",
            sqlite_id=record.sqlite_id, shop_raw_id=raw_shop_id, content=next_content,
            sync_status="offline_pending", last_error=self._last_bridge_error,
        )
        return self._mark_sqlite_management_record(record, pending=True)

    def delete_platform_knowledge(self, platform_id: str | int, shop_id: int | str | None = None) -> bool:
        current = self.get_platform_by_id(platform_id, shop_id)
        if current is None:
            return False
        bridge = self._bridge_or_none()
        if bridge is None:
            raise ValueError("Obsidian Vault 不可用，已阻止删除以避免主存与 SQLite 副本不一致")
        note_ids: List[str] = []
        if current.obsidian_id and bridge.get_note(current.obsidian_id):
            note_ids.append(current.obsidian_id)
        if not note_ids and current.sqlite_id is not None:
            note_ids = [note.note_id for note in self._matching_notes(
                note_type="platform", sqlite_id=current.sqlite_id,
                shop_id=current.shop_id, title=current.title,
            )]
        for note_id in note_ids:
            bridge.delete_note(note_id)
        tombstone_id = current.obsidian_id or (note_ids[0] if note_ids else current.id)
        raw_shop_id = None if current.scope == "global" else self._resolve_raw_shop_id(current.shop_id)
        self._upsert_sync_state(
            note_id=tombstone_id, note_type="platform", sqlite_id=current.sqlite_id,
            shop_raw_id=raw_shop_id, content=current.content,
            sync_status="deleted", deleted=True,
        )
        if current.sqlite_id is not None:
            try:
                with self._session() as session:
                    row = session.get(PlatformKnowledge, current.sqlite_id)
                    if row is not None:
                        session.delete(row)
            except Exception as exc:
                logger.warning(f"Obsidian 平台规则已删除；SQLite 旧副本由墓碑屏蔽：{exc}")
        return bool(note_ids or current.sqlite_id is not None)

    # ---------- generic API and retrieval ----------

    @staticmethod
    def _record_dict(record: Any) -> Dict[str, Any]:
        data = asdict(record)
        for key in ("created_at", "updated_at", "last_extracted_at"):
            if isinstance(data.get(key), datetime):
                data[key] = data[key].isoformat(timespec="seconds")
        if record.type == "product":
            data["title"] = record.goods_name
            data["content"] = record.extracted_content or record.specifications or ""
            data["enabled"] = True
            data["tags"] = f"goods-{record.goods_id}"
        data["runtime_usable"] = bool(
            record.source == "obsidian" and getattr(record, "obsidian_id", None)
        )
        data["authority"] = "obsidian" if data["runtime_usable"] else "management_only"
        return data

    def list_knowledge_items(
        self,
        shop_id: int | str,
        knowledge_type: str = "cs",
        *,
        include_disabled: bool = True,
        scope: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if knowledge_type == "product":
            rows: Iterable[Any] = self.list_products_by_shop(shop_id)
        elif knowledge_type == "platform":
            rows = self.list_platform_knowledge(shop_id, include_disabled=include_disabled)
            if scope:
                rows = [row for row in rows if row.scope == scope]
        elif knowledge_type == "cs":
            rows = self.list_customer_service_with_disabled(shop_id)
            if not include_disabled:
                rows = [row for row in rows if row.enabled]
        else:
            raise ValueError("knowledge_type 必须是 platform、product 或 cs")
        return [self._record_dict(row) for row in rows]

    def create_knowledge_item(self, *, knowledge_type: str, shop_id: int | str, **data: Any) -> Dict[str, Any]:
        if knowledge_type == "product":
            goods_id = data.get("goods_id")
            if goods_id is None:
                raise ValueError("产品知识必须提供 goods_id")
            row = self.add_or_update_product(
                shop_id, int(goods_id), data.get("title") or data.get("goods_name") or f"goods_{goods_id}",
                price=data.get("price"), price_min=data.get("price_min"), price_max=data.get("price_max"),
                sold_quantity=data.get("sold_quantity"), thumb_url=data.get("thumb_url"),
                specifications=data.get("specifications"),
                extracted_content=data.get("content") or data.get("extracted_content"),
            )
        elif knowledge_type == "platform":
            row = self.add_platform_knowledge(
                shop_id, data["title"], data["content"], data.get("tags"),
                data.get("enabled", True), data.get("scope", "shop"),
            )
        elif knowledge_type == "cs":
            row = self.add_customer_service(
                shop_id, data["title"], data["content"], data.get("tags"), data.get("enabled", True)
            )
        else:
            raise ValueError("knowledge_type 必须是 platform、product 或 cs")
        return self._record_dict(row)

    def update_knowledge_item(
        self, knowledge_id: str, *, knowledge_type: str, shop_id: int | str | None = None, **changes: Any
    ) -> Optional[Dict[str, Any]]:
        if knowledge_type == "product":
            if "title" in changes and "goods_name" not in changes:
                changes["goods_name"] = changes.pop("title")
            if "content" in changes and "extracted_content" not in changes:
                changes["extracted_content"] = changes.pop("content")
            row = self.update_product(knowledge_id, **changes)
        elif knowledge_type == "platform":
            row = self.update_platform_knowledge(knowledge_id, shop_id=shop_id, **changes)
        elif knowledge_type == "cs":
            row = self.update_customer_service(knowledge_id, **changes)
        else:
            raise ValueError("knowledge_type 必须是 platform、product 或 cs")
        return self._record_dict(row) if row else None

    def delete_knowledge_item(
        self, knowledge_id: str, *, knowledge_type: str, shop_id: int | str | None = None
    ) -> bool:
        if knowledge_type == "product":
            return self.delete_product(knowledge_id)
        if knowledge_type == "platform":
            return self.delete_platform_knowledge(knowledge_id, shop_id)
        if knowledge_type == "cs":
            return self.delete_customer_service(knowledge_id)
        raise ValueError("knowledge_type 必须是 platform、product 或 cs")

    @staticmethod
    def _runtime_obsidian_rows(rows: Iterable[Any]) -> List[Any]:
        """Keep only records whose正文 was resolved from an Obsidian note."""
        return [
            row for row in rows
            if row.source == "obsidian" and bool(getattr(row, "obsidian_id", None))
        ]

    def list_runtime_products_by_shop(self, shop_id: int | str) -> List[ProductKnowledgeRecord]:
        """Return product knowledge allowed for automatic replies (Obsidian only)."""
        self.require_runtime_obsidian()
        return self._runtime_obsidian_rows(self.list_products_by_shop(shop_id))

    def get_runtime_product_by_goods_id(
        self, shop_id: int | str, goods_id: int
    ) -> Optional[ProductKnowledgeRecord]:
        return next((
            row for row in self.list_runtime_products_by_shop(shop_id)
            if row.goods_id == int(goods_id)
        ), None)

    def list_runtime_customer_service_by_shop(
        self, shop_id: int | str
    ) -> List[CustomerServiceKnowledgeRecord]:
        """Return enabled customer-service notes allowed for automatic replies."""
        self.require_runtime_obsidian()
        return [
            row for row in self._runtime_obsidian_rows(
                self.list_customer_service_with_disabled(shop_id)
            )
            if row.enabled
        ]

    def list_runtime_platform_knowledge(
        self, shop_id: int | str
    ) -> List[PlatformKnowledgeRecord]:
        """Return enabled platform-rule notes allowed for automatic replies."""
        self.require_runtime_obsidian()
        return self._runtime_obsidian_rows(
            self.list_platform_knowledge(shop_id, include_disabled=False)
        )

    def search_runtime_knowledge(
        self,
        shop_id: int | str,
        query: Optional[str] = None,
        goods_id: Optional[int] = None,
        limit: int = 10,
    ) -> Dict[str, Any]:
        """Search only the authoritative Obsidian正文 used by the Agent runtime."""
        self.require_runtime_obsidian()
        result: Dict[str, Any] = {
            "platform_knowledge": [],
            "product_knowledge": [],
            "customer_service_knowledge": [],
            "runtime_source": "obsidian",
        }
        if goods_id is not None:
            product = self.get_runtime_product_by_goods_id(shop_id, goods_id)
            if product:
                result["product_knowledge"] = [product]
            return result

        platform = self.list_runtime_platform_knowledge(shop_id)
        products = self.list_runtime_products_by_shop(shop_id)
        customer = self.list_runtime_customer_service_by_shop(shop_id)
        q = (query or "").strip().lower()
        if q:
            tokens = [token for token in re.split(r"\s+", q) if token]

            def matches(blob: str) -> bool:
                lower = blob.lower()
                return q in lower or all(token in lower for token in tokens)

            platform = [
                row for row in platform
                if matches(f"{row.title}\n{row.content}\n{row.tags or ''}")
            ]
            products = [
                row for row in products
                if matches(
                    f"{row.goods_name}\n{row.specifications or ''}\n{row.extracted_content or ''}"
                )
            ]
            customer = [
                row for row in customer
                if matches(f"{row.title}\n{row.content}\n{row.tags or ''}")
            ]
        result["platform_knowledge"] = platform[:limit]
        result["product_knowledge"] = products[:limit]
        result["customer_service_knowledge"] = customer[:limit]
        return result

    def search_knowledge(
        self,
        shop_id: int | str,
        query: Optional[str] = None,
        goods_id: Optional[int] = None,
        limit: int = 10,
    ) -> Dict[str, Any]:
        """Management search including explicitly labelled SQLite compatibility rows."""
        result: Dict[str, Any] = {
            "platform_knowledge": [], "product_knowledge": [], "customer_service_knowledge": []
        }
        if goods_id is not None:
            product = self.get_product_by_goods_id(shop_id, goods_id)
            if product:
                result["product_knowledge"] = [product]
            return result
        platform = self.list_platform_knowledge(shop_id, include_disabled=False)
        products = self.list_products_by_shop(shop_id)
        customer = self.list_customer_service_by_shop(shop_id)
        q = (query or "").strip().lower()
        if q:
            tokens = [token for token in re.split(r"\s+", q) if token]
            def matches(blob: str) -> bool:
                lower = blob.lower()
                return q in lower or all(token in lower for token in tokens)
            platform = [row for row in platform if matches(f"{row.title}\n{row.content}\n{row.tags or ''}")]
            products = [row for row in products if matches(
                f"{row.goods_name}\n{row.specifications or ''}\n{row.extracted_content or ''}"
            )]
            customer = [row for row in customer if matches(f"{row.title}\n{row.content}\n{row.tags or ''}")]
        result["platform_knowledge"] = platform[:limit]
        result["product_knowledge"] = products[:limit]
        result["customer_service_knowledge"] = customer[:limit]
        return result

    def format_search_result(self, result: Dict[str, Any]) -> str:
        output: List[str] = []
        platform = result.get("platform_knowledge", [])
        if platform:
            output.append("【平台规则】")
            for index, row in enumerate(platform, 1):
                output.append(f"{index}. {row.title}\n  {row.content[:400]}")
        products = result.get("product_knowledge", [])
        if products:
            output.append("【产品知识】")
            for index, row in enumerate(products, 1):
                output.append(f"{index}. {row.goods_name} (ID: {row.goods_id})")
                if row.price:
                    output.append(f"  价格: {row.price}")
                if row.extracted_content:
                    output.append(f"  {row.extracted_content[:500]}")
        customer = result.get("customer_service_knowledge", [])
        if customer:
            output.append("【客服知识】")
            for index, row in enumerate(customer, 1):
                output.append(f"{index}. {row.title}\n  {row.content[:300]}")
        return "\n".join(output).strip() or "未找到相关知识。"

    # ---------- shop metadata ----------

    def get_all_shops(self) -> List[Shop]:
        with self.db_manager.Session() as session:
            stmt = select(Shop).options(joinedload(Shop.accounts)).order_by(Shop.shop_name.asc())
            return list(session.scalars(stmt).unique())

    def get_shop_by_id(self, shop_id: int) -> Optional[Shop]:
        with self.db_manager.Session() as session:
            stmt = select(Shop).where(Shop.id == int(shop_id)).options(joinedload(Shop.accounts))
            return session.execute(stmt).unique().scalar_one_or_none()
