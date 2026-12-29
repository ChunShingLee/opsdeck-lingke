"""Obsidian bridge used as a cooperative knowledge editing and sync layer.

Obsidian Markdown is the authoritative content store. SQLite remains the
operational compatibility, structured-index and offline-fallback layer for the
PyQt client and is never cleared by this module. Historical vault layouts stay
readable.

Recommended layout::

    <vault>/PDD客服/
      平台规则/
      店铺/
        <shop_id>_<shop_name>/
          产品知识/
          客服知识/
          平台规则/          # optional shop override
      inbox/

Historical ``PDD客服/<shop_id>_<shop_name>/*.md`` notes continue to be read.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml

from utils.logger_loguru import get_logger

logger = get_logger("ObsidianBridge")

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
DEFAULT_ROOT = "PDD客服"
VALID_NOTE_TYPES = frozenset({"platform", "product", "cs"})
TYPE_FOLDER_NAMES = {
    "platform": "平台规则",
    "product": "产品知识",
    "cs": "客服知识",
}
_TYPE_ALIASES = {
    "platform_spec": "platform",
    "platform-spec": "platform",
    "spec": "platform",
    "customer_service": "cs",
    "customer-service": "cs",
    "service": "cs",
}


@dataclass
class ObsidianNote:
    path: Path
    note_id: str
    title: str
    content: str
    tags: List[str] = field(default_factory=list)
    shop_id: Optional[str] = None
    enabled: bool = True
    note_type: str = "cs"
    goods_id: Optional[int] = None
    sqlite_id: Optional[int] = None
    raw_meta: Dict[str, Any] = field(default_factory=dict)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _normalize_note_type(value: Any, *, path: Optional[Path] = None, goods_id: Optional[int] = None) -> str:
    note_type = str(value or "").strip().lower()
    note_type = _TYPE_ALIASES.get(note_type, note_type)
    if note_type in VALID_NOTE_TYPES:
        return note_type
    parts = set(path.parts if path else ())
    if "平台规则" in parts or "平台规格" in parts:
        return "platform"
    if "产品知识" in parts or goods_id is not None or (path and path.name.startswith("商品")):
        return "product"
    return "cs"


def _optional_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_markdown_note(path: Path) -> ObsidianNote:
    text = _read_text(path)
    meta: Dict[str, Any] = {}
    body = text
    match = FRONTMATTER_RE.match(text)
    if match:
        try:
            loaded = yaml.safe_load(match.group(1)) or {}
            if isinstance(loaded, dict):
                meta = loaded
        except Exception as exc:
            logger.warning(f"解析 frontmatter 失败 {path}: {exc}")
        body = text[match.end() :]

    title = str(meta.get("title") or path.stem).strip()
    note_id = str(
        meta.get("id")
        or f"legacy-{hashlib.sha256(str(path.resolve()).encode('utf-8')).hexdigest()[:20]}"
    )
    tags_raw = meta.get("tags") or []
    if isinstance(tags_raw, str):
        tags = [part.strip() for part in re.split(r"[,，\s]+", tags_raw) if part.strip()]
    else:
        tags = [str(part).strip() for part in tags_raw if str(part).strip()]

    shop_id = meta.get("shop_id")
    if shop_id not in (None, ""):
        shop_id = str(shop_id)
    else:
        shop_id = None
        # Supports both old flat folders and the new nested three-section layout.
        for parent in path.parents:
            folder_match = re.match(r"^(\d+)(?:_|$)", parent.name)
            if folder_match:
                shop_id = folder_match.group(1)
                break

    goods_id = _optional_int(meta.get("goods_id"))
    sqlite_id = _optional_int(meta.get("sqlite_id"))
    note_type = _normalize_note_type(meta.get("type"), path=path, goods_id=goods_id)

    enabled: Any = meta.get("enabled", True)
    if isinstance(enabled, str):
        enabled = enabled.lower() not in {"false", "0", "no", "off"}

    content = body.strip()
    lines = content.splitlines()
    if lines and lines[0].strip() == f"# {title}":
        content = "\n".join(lines[1:]).strip()

    return ObsidianNote(
        path=path,
        note_id=note_id,
        title=title,
        content=content,
        tags=tags,
        shop_id=shop_id,
        enabled=bool(enabled),
        note_type=note_type,
        goods_id=goods_id,
        sqlite_id=sqlite_id,
        raw_meta=meta,
    )


def iter_vault_notes(vault_path: Path, root: str = DEFAULT_ROOT) -> Iterable[Path]:
    base = vault_path / root
    if not base.exists():
        return []
    return sorted(base.rglob("*.md"))


def ensure_vault_layout(vault_path: Path, root: str = DEFAULT_ROOT) -> Path:
    base = vault_path / root
    for relative in ("inbox", "平台规则", "店铺"):
        (base / relative).mkdir(parents=True, exist_ok=True)

    index = base / "_index.md"
    managed_text = f"""---
title: 拼多多客服知识库
tags: [pdd, 客服, 知识库]
---

# 拼多多客服知识库

知识库分为三个板块：

- `平台规则/`：拼多多规则、禁限售要求、发货/售后规则与运营 SOP
- `店铺/<shop_id>_<店铺名>/产品知识/`：商品资料、规格、卖点与使用说明
- `店铺/<shop_id>_<店铺名>/客服知识/`：话术、物流、售后与常见问题
- `inbox/`：尚未归档的草稿

数据安全约定：

- Obsidian Markdown 是三类知识正文的权威主存
- SQLite/PyQt 与 Obsidian 共存，SQLite 保留业务数据、结构化索引、兼容缓存和离线兜底
- 同步不会清空或删除 SQLite 中的历史知识记录
- Obsidian 暂不可用时，写入会标记为待同步，恢复后可安全补齐

更新时间：{datetime.now().isoformat(timespec="seconds")}
"""
    if not index.exists():
        index.write_text(managed_text, encoding="utf-8")
    else:
        # Only replace obsolete architecture wording in the system-managed index.
        current = index.read_text(encoding="utf-8")
        obsolete = (
            "Obsidian Markdown 是客服与商品知识的唯一事实源",
            "SQLite 旧知识只用于一次性迁移，不再参与 AI 检索",
        )
        if any(marker in current for marker in obsolete):
            index.write_text(managed_text, encoding="utf-8")
    return base


def render_note_markdown(
    title: str,
    content: str,
    *,
    tags: Optional[List[str]] = None,
    shop_id: Optional[str] = None,
    note_type: str = "cs",
    goods_id: Optional[int] = None,
    enabled: bool = True,
    note_id: Optional[str] = None,
    sqlite_id: Optional[int] = None,
) -> str:
    note_type = _normalize_note_type(note_type, goods_id=goods_id)
    meta: Dict[str, Any] = {
        "id": note_id or str(uuid.uuid4()),
        "title": title,
        "type": note_type,
        "enabled": enabled,
        "tags": tags or [],
        "updated": datetime.now().isoformat(timespec="seconds"),
    }
    if shop_id not in (None, ""):
        meta["shop_id"] = str(shop_id)
    if goods_id is not None:
        meta["goods_id"] = int(goods_id)
    if sqlite_id is not None:
        meta["sqlite_id"] = int(sqlite_id)
    frontmatter = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{frontmatter}\n---\n\n# {title}\n\n{(content or '').strip()}\n"


class ObsidianBridge:
    """Read/write the authoritative Markdown knowledge while preserving SQLite."""

    def __init__(self, vault_path: str | Path, db_manager=None, root: str = DEFAULT_ROOT):
        self.vault_path = Path(vault_path).expanduser().resolve()
        root_path = Path(str(root).strip() or DEFAULT_ROOT)
        if root_path.is_absolute() or ".." in root_path.parts:
            raise ValueError("Obsidian 根目录必须是 Vault 内的相对路径")
        self.root = str(root_path)
        self.db_manager = db_manager

    def setup(self) -> Path:
        self.vault_path.mkdir(parents=True, exist_ok=True)
        return ensure_vault_layout(self.vault_path, self.root)

    @property
    def base_path(self) -> Path:
        return self.vault_path / self.root

    def list_notes(self) -> List[ObsidianNote]:
        notes: List[ObsidianNote] = []
        for path in iter_vault_notes(self.vault_path, self.root):
            if path.name.startswith("_"):
                continue
            try:
                notes.append(parse_markdown_note(path))
            except Exception as exc:
                logger.error(f"读取笔记失败 {path}: {exc}")
        return notes

    @staticmethod
    def _safe_filename(title: str) -> str:
        safe = re.sub(r'[\\/:*?"<>|]', "_", title).strip().strip(".")[:100]
        return safe or "未命名知识"

    def _shop_name(self, shop_id: str) -> str:
        if not self.db_manager:
            return ""
        try:
            shop = self.db_manager.get_shop("pinduoduo", str(shop_id))
            return str((shop or {}).get("shop_name") or "")
        except Exception:
            return ""

    def _shop_root_folder(self, shop_id: str, shop_name: str = "") -> Path:
        self.setup()
        safe_id = self._safe_filename(str(shop_id))
        candidates: List[Path] = []
        for parent in (self.base_path / "店铺", self.base_path):
            if not parent.exists():
                continue
            candidates.extend(
                path
                for path in parent.iterdir()
                if path.is_dir() and (path.name == safe_id or path.name.startswith(f"{safe_id}_"))
            )
        if candidates:
            # Prefer the new nested layout, then keep a stable path after renames.
            candidates.sort(key=lambda path: (path.parent != self.base_path / "店铺", path.name))
            return candidates[0]
        name = shop_name or self._shop_name(shop_id)
        folder = self.base_path / "店铺" / f"{safe_id}_{self._safe_filename(name)}".rstrip("_")
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _folder_for_note(
        self,
        *,
        note_type: str,
        shop_id: Optional[str],
        shop_name: str = "",
    ) -> Path:
        note_type = _normalize_note_type(note_type)
        if note_type == "platform" and not shop_id:
            folder = self.base_path / TYPE_FOLDER_NAMES[note_type]
        else:
            if not shop_id:
                raise ValueError(f"{TYPE_FOLDER_NAMES[note_type]}必须绑定店铺 ID")
            folder = self._shop_root_folder(str(shop_id), shop_name) / TYPE_FOLDER_NAMES[note_type]
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    # Historical helper retained for compatibility with older callers/tests.
    def _shop_folder(self, shop_id: str, shop_name: str = "") -> Path:
        return self._shop_root_folder(shop_id, shop_name)

    def get_note(self, note_id: str) -> Optional[ObsidianNote]:
        return next((note for note in self.list_notes() if note.note_id == str(note_id)), None)

    def _find_note(self, note_id: str) -> Optional[ObsidianNote]:
        return self.get_note(note_id)

    @staticmethod
    def note_to_dict(note: ObsidianNote) -> Dict[str, Any]:
        return {
            "id": note.note_id,
            "shop_id": note.shop_id or "",
            "title": note.title,
            "content": note.content,
            "tags": ",".join(note.tags),
            "enabled": note.enabled,
            "type": note.note_type,
            "goods_id": note.goods_id,
            "sqlite_id": note.sqlite_id,
            "scope": "shop" if note.shop_id else "global",
            "source": "obsidian",
            "sources": ["obsidian"],
            "path": str(note.path),
            "updated_at": datetime.fromtimestamp(note.path.stat().st_mtime).isoformat(timespec="seconds"),
        }

    def list_knowledge(
        self,
        shop_id: Optional[str],
        *,
        include_disabled: bool = True,
        note_type: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        normalized_type = _normalize_note_type(note_type) if note_type else None
        items: List[Dict[str, Any]] = []
        for note in self.list_notes():
            if normalized_type == "platform":
                if note.note_type != "platform":
                    continue
                if note.shop_id and str(note.shop_id) != str(shop_id or ""):
                    continue
            else:
                if str(note.shop_id or "") != str(shop_id or ""):
                    continue
                if normalized_type and note.note_type != normalized_type:
                    continue
            if not include_disabled and not note.enabled:
                continue
            items.append(self.note_to_dict(note))
        return sorted(items, key=lambda item: (item["title"].lower(), item["id"]))

    def create_note(
        self,
        *,
        shop_id: Optional[str],
        title: str,
        content: str,
        tags: Optional[List[str]] = None,
        enabled: bool = True,
        note_type: str = "cs",
        goods_id: Optional[int] = None,
        shop_name: str = "",
        note_id: Optional[str] = None,
        sqlite_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        note_type = _normalize_note_type(note_type, goods_id=goods_id)
        stable_id = str(note_id or uuid.uuid4())
        folder = self._folder_for_note(note_type=note_type, shop_id=shop_id, shop_name=shop_name)
        base_name = self._safe_filename(title)
        path = folder / f"{base_name}.md"
        suffix = 2
        while path.exists():
            path = folder / f"{base_name}-{suffix}.md"
            suffix += 1
        path.write_text(
            render_note_markdown(
                title,
                content,
                tags=tags,
                shop_id=shop_id,
                note_type=note_type,
                goods_id=goods_id,
                enabled=enabled,
                note_id=stable_id,
                sqlite_id=sqlite_id,
            ),
            encoding="utf-8",
        )
        return self.note_to_dict(parse_markdown_note(path))

    def update_note(self, note_id: str, **changes: Any) -> Dict[str, Any]:
        current = self._find_note(note_id)
        if not current:
            raise FileNotFoundError("知识笔记不存在")
        title = str(changes.get("title", current.title)).strip()
        content = str(changes.get("content", current.content)).strip()
        tags_value = changes.get("tags", current.tags)
        if isinstance(tags_value, str):
            tags = [part.strip() for part in re.split(r"[,，]", tags_value) if part.strip()]
        else:
            tags = [str(part).strip() for part in (tags_value or []) if str(part).strip()]
        enabled = bool(changes.get("enabled", current.enabled))
        note_type = _normalize_note_type(
            changes.get("note_type", changes.get("type", current.note_type)),
            goods_id=changes.get("goods_id", current.goods_id),
        )
        goods_id = _optional_int(changes.get("goods_id", current.goods_id))
        sqlite_id = _optional_int(changes.get("sqlite_id", current.sqlite_id))
        raw_shop_id = changes.get("shop_id", current.shop_id)
        shop_id = str(raw_shop_id) if raw_shop_id not in (None, "") else None
        target_dir = self._folder_for_note(note_type=note_type, shop_id=shop_id)
        target = target_dir / f"{self._safe_filename(title)}.md"
        if target != current.path and target.exists():
            target = target_dir / f"{self._safe_filename(title)}-{current.note_id[:8]}.md"
        target.write_text(
            render_note_markdown(
                title,
                content,
                tags=tags,
                shop_id=shop_id,
                note_type=note_type,
                goods_id=goods_id,
                enabled=enabled,
                note_id=current.note_id,
                sqlite_id=sqlite_id,
            ),
            encoding="utf-8",
        )
        if target != current.path and current.path.exists():
            current.path.unlink()
        return self.note_to_dict(parse_markdown_note(target))

    def delete_note(self, note_id: str) -> bool:
        current = self._find_note(note_id)
        if not current:
            return False
        current.path.unlink()
        return True

    def product_notes(self, shop_id: str, goods_id: int, limit: int = 5) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for note in self.list_notes():
            if not note.enabled or note.note_type != "product":
                continue
            if str(note.shop_id or "") != str(shop_id) or note.goods_id != int(goods_id):
                continue
            result.append(self.note_to_dict(note))
            if len(result) >= limit:
                break
        return result

    def upsert_product_note(
        self,
        *,
        shop_id: str,
        goods_id: int,
        title: str,
        content: str,
        tags: Optional[List[str]] = None,
        enabled: bool = True,
        shop_name: str = "",
        note_id: Optional[str] = None,
        sqlite_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        existing = self.product_notes(str(shop_id), int(goods_id), limit=1)
        if existing:
            return self.update_note(
                existing[0]["id"],
                shop_id=str(shop_id),
                title=title,
                content=content,
                tags=tags or [],
                enabled=enabled,
                note_type="product",
                goods_id=int(goods_id),
                sqlite_id=sqlite_id,
            )
        return self.create_note(
            shop_id=str(shop_id),
            shop_name=shop_name,
            title=title,
            content=content,
            tags=tags or [],
            enabled=enabled,
            note_type="product",
            goods_id=int(goods_id),
            note_id=note_id,
            sqlite_id=sqlite_id,
        )

    @staticmethod
    def _legacy_product_content(row: Any) -> str:
        lines = [
            "## 商品基础信息",
            "",
            f"- 商品 ID：`{row.goods_id}`",
            f"- 商品名称：{row.goods_name}",
        ]
        for label, value in (
            ("价格", getattr(row, "price", None)),
            ("最低价", getattr(row, "price_min", None)),
            ("最高价", getattr(row, "price_max", None)),
            ("销量", getattr(row, "sold_quantity", None)),
            ("主图", getattr(row, "thumb_url", None)),
        ):
            if value not in (None, ""):
                lines.append(f"- {label}：{value}")
        specifications = getattr(row, "specifications", None)
        if specifications:
            lines.extend(["", "## 商品规格", "", "```json", str(specifications), "```"])
        lines.extend(
            [
                "",
                "## 客服知识",
                "",
                (getattr(row, "extracted_content", None) or "商品详情知识待提取。").strip(),
            ]
        )
        return "\n".join(lines).strip()

    def migrate_legacy_sqlite_shop(
        self,
        *,
        legacy_reader: Any,
        shop_raw_id: str,
        shop_name: str = "",
    ) -> Dict[str, Any]:
        """Non-destructively mirror one shop's SQLite knowledge into Markdown."""
        self.setup()
        shop_raw_id = str(shop_raw_id)
        existing = [
            note for note in self.list_notes()
            if str(note.shop_id or "") == shop_raw_id
            or (note.note_type == "platform" and not note.shop_id)
        ]
        existing_ids = {note.note_id for note in existing}
        existing_sqlite_keys = {
            (note.note_type, int(note.sqlite_id))
            for note in existing if note.sqlite_id is not None
        }
        existing_keys = {(note.note_type, note.goods_id, note.title) for note in existing}
        stats: Dict[str, Any] = {
            "exported": 0,
            "platform": 0,
            "customer_service": 0,
            "products": 0,
            "skipped": 0,
            "errors": 0,
            "dir": str(self._shop_root_folder(shop_raw_id, shop_name)),
        }

        def write_row(
            *,
            note_id: str,
            sqlite_id: int,
            title: str,
            content: str,
            tags: List[str],
            note_type: str,
            goods_id: Optional[int] = None,
            scope_shop_id: Optional[str] = shop_raw_id,
        ) -> None:
            key = (note_type, goods_id, title)
            stable_aliases = {note_id, f"legacy-{note_id}"}
            if (
                stable_aliases.intersection(existing_ids)
                or (note_type, int(sqlite_id)) in existing_sqlite_keys
                or key in existing_keys
            ):
                stats["skipped"] += 1
                return
            self.create_note(
                shop_id=scope_shop_id,
                shop_name=shop_name,
                title=title,
                content=content,
                tags=tags,
                note_type=note_type,
                goods_id=goods_id,
                enabled=True,
                note_id=note_id,
                sqlite_id=sqlite_id,
            )
            existing_ids.add(note_id)
            existing_sqlite_keys.add((note_type, int(sqlite_id)))
            existing_keys.add(key)
            stats["exported"] += 1
            counter = {"platform": "platform", "product": "products", "cs": "customer_service"}[note_type]
            stats[counter] += 1

        for row in legacy_reader.list_customer_service_by_raw_shop_id(shop_raw_id):
            try:
                write_row(
                    note_id=f"sqlite-cs-{row.id}",
                    sqlite_id=int(row.id),
                    title=str(row.title),
                    content=str(row.content or ""),
                    tags=[part.strip() for part in str(row.tags or "").split(",") if part.strip()],
                    note_type="cs",
                )
            except Exception as exc:
                stats["errors"] += 1
                logger.error(f"同步 SQLite 客服知识失败 row={getattr(row, 'id', '?')}: {exc}")

        for row in legacy_reader.list_products_by_raw_shop_id(shop_raw_id):
            try:
                goods_id = int(row.goods_id)
                write_row(
                    note_id=f"sqlite-product-{row.id}",
                    sqlite_id=int(row.id),
                    title=f"商品-{row.goods_name}",
                    content=self._legacy_product_content(row),
                    tags=["商品", "SQLite同步", f"goods-{goods_id}"],
                    note_type="product",
                    goods_id=goods_id,
                )
            except Exception as exc:
                stats["errors"] += 1
                logger.error(f"同步 SQLite 商品知识失败 row={getattr(row, 'id', '?')}: {exc}")

        list_platform = getattr(legacy_reader, "list_platform_for_shop", None)
        if callable(list_platform):
            for row in list_platform(legacy_reader.resolve_db_shop_id(shop_raw_id)):
                try:
                    raw_scope = shop_raw_id if row.shop_id is not None else None
                    write_row(
                        note_id=f"sqlite-platform-{row.id}",
                        sqlite_id=int(row.id),
                        title=str(row.title),
                        content=str(row.content or ""),
                        tags=[part.strip() for part in str(row.tags or "").split(",") if part.strip()],
                        note_type="platform",
                        scope_shop_id=raw_scope,
                    )
                except Exception as exc:
                    stats["errors"] += 1
                    logger.error(f"同步 SQLite 平台规则失败 row={getattr(row, 'id', '?')}: {exc}")
        return stats

    def search_notes(
        self,
        query: str,
        *,
        shop_id: Optional[str] = None,
        limit: int = 10,
        note_types: Optional[Iterable[str]] = None,
    ) -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        if not q:
            return []
        allowed_types = {_normalize_note_type(value) for value in note_types} if note_types else None
        hits: List[Dict[str, Any]] = []
        for note in self.list_notes():
            if not note.enabled:
                continue
            if allowed_types and note.note_type not in allowed_types:
                continue
            # Global platform rules are visible to every shop.
            if shop_id and note.shop_id and str(note.shop_id) != str(shop_id):
                continue
            blob = f"{note.title}\n{note.content}\n{' '.join(note.tags)}".lower()
            tokens = [token for token in re.split(r"\s+", q) if token]
            if q not in blob and (not tokens or not all(token in blob for token in tokens)):
                continue
            item = self.note_to_dict(note)
            item["content"] = note.content[:800]
            hits.append(item)
            if len(hits) >= limit:
                break
        return hits


def load_obsidian_config(config_obj=None) -> Dict[str, Any]:
    """Read the optional Obsidian section without making it mandatory at runtime."""
    import os

    vault = os.getenv("OBSIDIAN_VAULT_PATH", "").strip()
    root = DEFAULT_ROOT
    enabled = True
    data: Dict[str, Any] = {}
    if config_obj is not None:
        try:
            if hasattr(config_obj, "get"):
                data = config_obj.get("obsidian") or {}
            elif isinstance(config_obj, dict):
                data = config_obj.get("obsidian") or {}
        except Exception:
            data = {}
    if isinstance(data, dict):
        vault = str(data.get("vault_path") or vault or "").strip()
        root = str(data.get("root") or root)
        enabled = bool(data.get("enabled", enabled))
    if not vault:
        candidates = [
            Path.home() / "Documents" / "Obsidian Vault",
            Path.home() / "Documents" / "Obsidian",
            Path.home() / "Obsidian",
            Path.home() / "Documents" / "笔记",
        ]
        vault = str(next((candidate for candidate in candidates if candidate.exists()), candidates[0]))
    return {"enabled": enabled, "vault_path": vault, "root": root}
