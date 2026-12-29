"""PyQt knowledge center backed by the unified operations API.

Obsidian Markdown remains the authoritative body and Agent runtime source. SQLite is
kept for business data, structured projections, PyQt compatibility, and an explicit
offline sync queue. The PyQt client never reads privileged knowledge tables directly;
all reads and writes pass through FastAPI RBAC and shop-scope checks.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests
from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import ComboBox, InfoBar, PrimaryPushButton, PushButton

from core.operations_api import OperationsAPIClient, OperationsAPIError, operations_api
from utils.logger_loguru import get_logger

logger = get_logger("KnowledgeUI")


KNOWLEDGE_TYPES = ("platform", "product", "cs")
TYPE_NAMES = {"platform": "平台规则", "product": "产品知识", "cs": "客服知识"}
SOURCE_NAMES = {
    "sqlite": "SQLite 兼容层",
    "sqlite_pending": "SQLite 待同步队列",
    "sqlite_compatibility": "SQLite 兼容数据",
    "sqlite_legacy": "SQLite 历史待迁移",
    "obsidian": "Obsidian 权威正文",
    "hybrid": "历史双写记录",
    "management_degraded": "管理视图降级",
}
SYNC_NAMES = {
    "synced": "已同步",
    "sqlite_cache_pending": "兼容缓存待刷新",
    "offline_pending": "离线待同步",
    "vault_unavailable": "Vault 不可用",
    "legacy_unmigrated": "历史待迁移",
    "deleted": "已删除",
}

_URL_RE = re.compile(r"https?://[^\s\)\]\"'<>]+", re.IGNORECASE)
_IMAGE_EXT_RE = re.compile(r"\.(?:jpg|jpeg|png|webp|gif|bmp)(?:\?|$)", re.IGNORECASE)


def _short(value: Any, length: int = 90) -> str:
    text = str(value or "").strip().replace("\r", " ").replace("\n", " ")
    return text if len(text) <= length else text[:length] + "…"


def _time(value: Any) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(str(value)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value)


def _source(value: Any) -> str:
    return SOURCE_NAMES.get(str(value or ""), str(value or "未知"))


def _sync(value: Any) -> str:
    return SYNC_NAMES.get(str(value or ""), str(value or "未知"))


def _product_text_blob(item: Dict[str, Any]) -> str:
    parts = [
        item.get("content"),
        item.get("extracted_content"),
        item.get("specifications"),
        item.get("title"),
        item.get("goods_name"),
    ]
    return "\n".join(str(p) for p in parts if p)


def _product_image_urls(item: Dict[str, Any]) -> List[str]:
    """Collect product image URLs from structured fields and markdown body."""
    urls: List[str] = []
    seen = set()

    def add(url: Any) -> None:
        text = str(url or "").strip().rstrip(").,，。;；")
        if not text or not text.startswith("http") or text in seen:
            return
        seen.add(text)
        urls.append(text)

    add(item.get("thumb_url"))
    for key in ("image_urls", "images", "gallery"):
        raw = item.get(key)
        if isinstance(raw, (list, tuple)):
            for entry in raw:
                add(entry)
        elif isinstance(raw, str) and raw.strip():
            for match in _URL_RE.findall(raw):
                add(match)

    body = _product_text_blob(item)
    for match in _URL_RE.findall(body):
        if _IMAGE_EXT_RE.search(match) or "image" in match.lower() or "img" in match.lower() or "pddpic" in match.lower():
            add(match)
    return urls


def _product_selling_points(item: Dict[str, Any]) -> str:
    text = str(
        item.get("extracted_content")
        or item.get("content")
        or item.get("specifications")
        or ""
    ).strip()
    if not text:
        return ""
    # Prefer the dedicated selling-points section if present in Obsidian notes.
    for marker in ("## 客服知识 / 卖点说明", "## 客服知识", "## 卖点"):
        if marker in text:
            text = text.split(marker, 1)[1]
            break
    # Drop image-only blocks for a cleaner summary.
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("http") and _IMAGE_EXT_RE.search(stripped):
            continue
        if stripped.startswith(">") and "张图" in stripped:
            continue
        if re.match(r"^\d+\.\s*https?://", stripped):
            continue
        lines.append(stripped)
    return "\n".join(lines).strip()


def _product_detail_text(item: Dict[str, Any]) -> str:
    text = str(item.get("content") or item.get("extracted_content") or "").strip()
    if "## 详情页文案" in text:
        chunk = text.split("## 详情页文案", 1)[1]
        for stop in ("## 商品规格", "## 客服知识", "## 卖点"):
            if stop in chunk:
                chunk = chunk.split(stop, 1)[0]
        return chunk.strip()
    return _short(text, 800)


def _product_completeness(item: Dict[str, Any]) -> Dict[str, Any]:
    """Heuristic completeness for product knowledge rows."""
    checks: List[Tuple[str, bool]] = []
    name = str(item.get("title") or item.get("goods_name") or "").strip()
    price = str(item.get("price") or "").strip() or (
        item.get("price_min") is not None or item.get("price_max") is not None
    )
    specs = str(item.get("specifications") or "").strip()
    selling = _product_selling_points(item)
    images = _product_image_urls(item)
    goods_id = item.get("goods_id") not in (None, "", 0)

    checks.append(("商品 ID", bool(goods_id)))
    checks.append(("商品名称", bool(name)))
    checks.append(("价格", bool(price)))
    checks.append(("主图/详情图", bool(images)))
    checks.append(("规格", bool(specs) and specs not in ("{}", "[]", "null")))
    checks.append(("卖点/客服知识", bool(selling) and "待提取" not in selling[:40]))

    filled = sum(1 for _, ok in checks if ok)
    total = len(checks)
    ratio = filled / total if total else 0.0
    if ratio >= 0.85:
        level, color, label = "high", "#15803d", "完整"
    elif ratio >= 0.5:
        level, color, label = "mid", "#b45309", "一般"
    else:
        level, color, label = "low", "#b91c1c", "不足"
    missing = [name for name, ok in checks if not ok]
    return {
        "filled": filled,
        "total": total,
        "ratio": ratio,
        "level": level,
        "color": color,
        "label": f"{label} {filled}/{total}",
        "missing": missing,
        "image_count": len(images),
        "images": images,
        "selling": selling,
    }


class _APICallWorker(QThread):
    succeeded = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], Dict[str, Any]], parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            self.succeeded.emit(dict(self.fn() or {}))
        except Exception as exc:  # UI boundary: never expose a traceback or credentials
            self.failed.emit(str(exc)[:500])


class _ThumbLoader(QThread):
    loaded = pyqtSignal(str, QPixmap)

    def __init__(self, url: str, size: int = 48, parent=None):
        super().__init__(parent)
        self.url = url
        self.size = size

    def run(self):
        try:
            response = requests.get(self.url, timeout=8)
            response.raise_for_status()
            pixmap = QPixmap()
            if not pixmap.loadFromData(response.content) or pixmap.isNull():
                return
            scaled = pixmap.scaled(
                self.size,
                self.size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.loaded.emit(self.url, scaled)
        except Exception as exc:
            logger.debug("thumb load failed %s: %s", self.url, exc)


class KnowledgeEditorDialog(QDialog):
    """Create/edit/view one knowledge item using the generic API schema."""

    def __init__(
        self,
        knowledge_type: str,
        item: Optional[Dict[str, Any]] = None,
        *,
        writable: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.knowledge_type = knowledge_type
        self.item = item or {}
        self.writable = writable
        action = "查看" if not writable else ("编辑" if item else "添加")
        self.setWindowTitle(f"{action}{TYPE_NAMES[knowledge_type]}")
        self.resize(720, 650)

        form = QFormLayout(self)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.goods_id = QLineEdit(str(self.item.get("goods_id") or ""))
        self.title = QLineEdit(str(self.item.get("title") or self.item.get("goods_name") or ""))
        self.content = QPlainTextEdit(str(self.item.get("content") or self.item.get("extracted_content") or ""))
        self.content.setMinimumHeight(230)
        self.tags = QLineEdit(str(self.item.get("tags") or ""))
        self.enabled = QCheckBox("启用")
        self.enabled.setChecked(bool(self.item.get("enabled", True)))
        self.scope = ComboBox()
        self.scope.addItem("当前店铺", "shop")
        self.scope.addItem("全局（所有店铺）", "global")
        self.scope.setCurrentIndex(max(0, self.scope.findData(self.item.get("scope") or "shop")))

        self.price = QLineEdit(str(self.item.get("price") or ""))
        self.sold_quantity = QSpinBox()
        self.sold_quantity.setRange(0, 2_000_000_000)
        self.sold_quantity.setValue(int(self.item.get("sold_quantity") or 0))
        self.specifications = QPlainTextEdit(str(self.item.get("specifications") or ""))
        self.specifications.setMinimumHeight(110)

        if knowledge_type == "product":
            form.addRow("商品 ID", self.goods_id)
            if item:
                self.goods_id.setEnabled(False)
            form.addRow("商品名称", self.title)
            form.addRow("价格", self.price)
            form.addRow("销量", self.sold_quantity)
            form.addRow("规格 / 卖点", self.specifications)
            form.addRow("客服知识正文", self.content)
        else:
            form.addRow("标题", self.title)
            form.addRow("内容", self.content)
            form.addRow("标签", self.tags)
            if knowledge_type == "platform":
                form.addRow("适用范围", self.scope)
            form.addRow("状态", self.enabled)

        storage = QLabel(
            "保存时由服务端先写入 Obsidian 权威正文，再刷新 SQLite 兼容投影；Vault 不可用时不会悄悄改用 SQLite 作为自动回复知识。"
        )
        storage.setWordWrap(True)
        storage.setStyleSheet("color:#64748b;padding:8px;background:#f8fafc;border-radius:6px")
        form.addRow(storage)

        buttons = QDialogButtonBox(
            (QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
            if writable else QDialogButtonBox.StandardButton.Close
        )
        if writable:
            buttons.accepted.connect(self._validate_and_accept)
            buttons.rejected.connect(self.reject)
        else:
            buttons.rejected.connect(self.reject)
            buttons.accepted.connect(self.accept)
            for widget in (
                self.goods_id, self.title, self.content, self.tags, self.enabled,
                self.scope, self.price, self.sold_quantity, self.specifications,
            ):
                widget.setEnabled(False)
        form.addRow(buttons)

    def _validate_and_accept(self):
        if not self.title.text().strip():
            QMessageBox.warning(self, "内容不完整", "标题或商品名称不能为空")
            return
        if self.knowledge_type == "product" and not self.item:
            try:
                int(self.goods_id.text().strip())
            except ValueError:
                QMessageBox.warning(self, "内容不完整", "商品 ID 必须是数字")
                return
        if self.knowledge_type != "product" and not self.content.toPlainText().strip():
            QMessageBox.warning(self, "内容不完整", "知识内容不能为空")
            return
        self.accept()

    def payload(self) -> Dict[str, Any]:
        if self.knowledge_type == "product":
            return {
                "title": self.title.text().strip(),
                "content": self.content.toPlainText().strip(),
                "goods_id": int(self.goods_id.text().strip()) if self.goods_id.text().strip() else None,
                "price": self.price.text().strip() or None,
                "sold_quantity": self.sold_quantity.value(),
                "specifications": self.specifications.toPlainText().strip() or None,
            }
        return {
            "title": self.title.text().strip(),
            "content": self.content.toPlainText().strip(),
            "tags": self.tags.text().strip(),
            "enabled": self.enabled.isChecked(),
            "scope": self.scope.currentData() or "shop",
        }


# Compatibility names retained for code/tests that imported the old dialog classes.
ProductDetailDialog = KnowledgeEditorDialog
CsAddEditDialog = KnowledgeEditorDialog
PlatformAddEditDialog = KnowledgeEditorDialog


class ProductPreviewDialog(QDialog):
    """Read-only product knowledge preview: thumb, image count, detail, selling points."""

    def __init__(self, item: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.item = item or {}
        self._thumb_worker: Optional[_ThumbLoader] = None
        name = self.item.get("title") or self.item.get("goods_name") or self.item.get("goods_id") or "商品"
        self.setWindowTitle(f"商品知识预览 · {name}")
        self.resize(780, 680)

        root = QVBoxLayout(self)
        root.setSpacing(12)

        header = QHBoxLayout()
        self.thumb_label = QLabel("无图")
        self.thumb_label.setFixedSize(96, 96)
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_label.setStyleSheet(
            "background:#f1f5f9;border:1px solid #e2e8f0;border-radius:10px;color:#94a3b8;font-size:12px"
        )
        header.addWidget(self.thumb_label)

        meta = QVBoxLayout()
        title = QLabel(str(name))
        title.setWordWrap(True)
        title.setStyleSheet("font-size:16px;font-weight:600;color:#0f172a")
        meta.addWidget(title)

        goods_id = self.item.get("goods_id") or "—"
        price = self.item.get("price") or (
            f"{self.item.get('price_min') or '—'} ~ {self.item.get('price_max') or '—'}"
            if self.item.get("price_min") is not None or self.item.get("price_max") is not None
            else "—"
        )
        sold = self.item.get("sold_quantity")
        sold_text = "—" if sold in (None, "") else str(sold)
        meta_line = QLabel(f"ID {goods_id}  ·  价格 {price}  ·  销量 {sold_text}")
        meta_line.setStyleSheet("color:#475569")
        meta.addWidget(meta_line)

        completeness = _product_completeness(self.item)
        badge = QLabel(
            f"知识完整度：{completeness['label']}"
            + (f"  ·  缺：{'、'.join(completeness['missing'])}" if completeness["missing"] else "")
        )
        badge.setWordWrap(True)
        badge.setStyleSheet(
            f"color:white;background:{completeness['color']};padding:6px 10px;border-radius:8px;font-weight:600"
        )
        meta.addWidget(badge)

        sync_line = QLabel(
            f"来源 {_source(self.item.get('source'))}  ·  "
            f"{_sync(self.item.get('sync_status'))}  ·  "
            f"{_time(self.item.get('updated_at') or self.item.get('last_extracted_at'))}"
        )
        sync_line.setStyleSheet("color:#64748b;font-size:12px")
        meta.addWidget(sync_line)
        meta.addStretch()
        header.addLayout(meta, 1)
        root.addLayout(header)

        images = completeness["images"]
        img_box = QFrame()
        img_box.setStyleSheet("QFrame{background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px}")
        img_layout = QVBoxLayout(img_box)
        img_title = QLabel(f"主图 / 详情图 · {len(images)} 张")
        img_title.setStyleSheet("font-weight:600;color:#0f172a;border:0")
        img_layout.addWidget(img_title)
        if images:
            urls_text = QPlainTextEdit("\n".join(images))
            urls_text.setReadOnly(True)
            urls_text.setMaximumHeight(110)
            urls_text.setStyleSheet("border:0;background:transparent")
            img_layout.addWidget(urls_text)
        else:
            empty = QLabel("暂无主图 URL（同步后或笔记中写入图片链接后会显示）")
            empty.setStyleSheet("color:#94a3b8;border:0")
            img_layout.addWidget(empty)
        root.addWidget(img_box)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)

        def section(title_text: str, content: str) -> None:
            label = QLabel(title_text)
            label.setStyleSheet("font-weight:600;color:#0f172a;margin-top:4px")
            body_layout.addWidget(label)
            box = QPlainTextEdit(content or "（暂无）")
            box.setReadOnly(True)
            box.setMinimumHeight(120)
            box.setStyleSheet(
                "QPlainTextEdit{background:white;border:1px solid #e2e8f0;border-radius:8px;padding:8px}"
            )
            body_layout.addWidget(box)

        section("卖点摘要 / 客服知识", completeness["selling"] or "（尚未提取卖点）")
        section("详情页文案", _product_detail_text(self.item) or "（暂无详情文案）")
        specs = str(self.item.get("specifications") or "").strip()
        section("规格", specs or "（暂无规格）")
        body_layout.addStretch()
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)

        if images:
            self._thumb_worker = _ThumbLoader(images[0], size=96, parent=self)
            self._thumb_worker.loaded.connect(self._on_thumb)
            self._thumb_worker.start()

    def _on_thumb(self, _url: str, pixmap: QPixmap):
        if pixmap and not pixmap.isNull():
            self.thumb_label.setPixmap(pixmap)
            self.thumb_label.setText("")


class CorpusIngestDialog(QDialog):
    """Upload files or a public URL for LLM corpus -> learning proposals."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导入语料整理话术")
        self.resize(640, 520)
        self.selected_files: List[str] = []

        layout = QVBoxLayout(self)
        intro = QLabel(
            "支持图片/截图、txt/md、PDF，或公开网页链接。"
            "系统只生成待审核学习提案，不会自动写入启用中的生产知识。"
            "发布后默认为未启用草稿，需在知识库手动启用。"
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color:#334155;padding:4px 0 8px")
        layout.addWidget(intro)

        form = QFormLayout()
        self.mode = ComboBox()
        self.mode.addItem("上传文件", "files")
        self.mode.addItem("公开链接", "url")
        self.mode.currentIndexChanged.connect(self._sync_mode)
        form.addRow("导入方式", self.mode)

        file_row = QHBoxLayout()
        self.file_list = QListWidget()
        self.file_list.setMinimumHeight(120)
        pick = PushButton("选择文件…")
        pick.clicked.connect(self._pick_files)
        clear = PushButton("清空")
        clear.clicked.connect(self._clear_files)
        file_btns = QVBoxLayout()
        file_btns.addWidget(pick)
        file_btns.addWidget(clear)
        file_btns.addStretch()
        file_row.addWidget(self.file_list, 1)
        file_row.addLayout(file_btns)
        self.file_widget = QWidget()
        self.file_widget.setLayout(file_row)
        form.addRow("语料文件", self.file_widget)

        self.url = QLineEdit()
        self.url.setPlaceholderText("https://...")
        form.addRow("公开链接", self.url)

        self.instructions = QPlainTextEdit()
        self.instructions.setPlaceholderText("例如：整理成售后退款场景标准话术，不要承诺时效。")
        self.instructions.setMinimumHeight(100)
        form.addRow("整理说明", self.instructions)
        layout.addLayout(form)

        hint = QLabel("单文件≤10MB，最多5个；图片走视觉模型识别。链接仅支持无需登录的公开页。")
        hint.setStyleSheet("color:#64748b")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("开始整理")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._sync_mode()

    def _sync_mode(self):
        is_files = (self.mode.currentData() or "files") == "files"
        self.file_widget.setEnabled(is_files)
        self.url.setEnabled(not is_files)

    def _pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "选择语料文件",
            "",
            "语料 (*.txt *.md *.markdown *.pdf *.png *.jpg *.jpeg *.webp *.gif);;所有文件 (*)",
        )
        if not paths:
            return
        existing = set(self.selected_files)
        for path in paths:
            if path not in existing:
                self.selected_files.append(path)
                existing.add(path)
        self.file_list.clear()
        for path in self.selected_files:
            self.file_list.addItem(path)

    def _clear_files(self):
        self.selected_files = []
        self.file_list.clear()

    def payload(self) -> Dict[str, Any]:
        mode = self.mode.currentData() or "files"
        return {
            "mode": mode,
            "files": list(self.selected_files),
            "url": self.url.text().strip(),
            "instructions": self.instructions.toPlainText().strip(),
        }

    def accept(self):
        data = self.payload()
        if data["mode"] == "url":
            if not data["url"]:
                QMessageBox.warning(self, "导入语料", "请填写公开链接")
                return
        else:
            if not data["files"]:
                QMessageBox.warning(self, "导入语料", "请选择至少一个语料文件")
                return
            if len(data["files"]) > 5:
                QMessageBox.warning(self, "导入语料", "单次最多上传 5 个文件")
                return
        super().accept()


class KnowledgeUI(QWidget):

    """Three-section knowledge center with unified RBAC and shop scope."""

    table_headers = {
        "platform": ["规则标题", "规则摘要", "标签", "适用范围", "状态", "来源", "同步状态", "更新时间", "操作"],
        "product": ["主图", "商品信息", "完整度", "价格", "销量", "卖点摘要", "同步状态", "操作"],
        "cs": ["标题", "内容", "标签", "状态", "适用范围", "来源", "更新时间", "操作"],
    }

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        api_client: Optional[OperationsAPIClient] = None,
    ):
        super().__init__(parent)
        self.setObjectName("KnowledgeUI")
        self.api_client = api_client or operations_api
        self.current_shop_id = ""
        self._items: Dict[str, List[Dict[str, Any]]] = {key: [] for key in KNOWLEDGE_TYPES}
        self._workers: set[_APICallWorker] = set()
        self._thumb_workers: set[_ThumbLoader] = set()
        self._thumb_cache: Dict[str, QPixmap] = {}
        self.product_search: Optional[QLineEdit] = None
        self.product_filter_label: Optional[QLabel] = None
        self.sync_product_btn: Optional[QPushButton] = None
        self.full_sync_product_btn: Optional[QPushButton] = None
        self._init_ui()
        self._load_shops()

    @property
    def can_write(self) -> bool:
        return self.api_client.has_permission("knowledge.write")

    def _init_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(12)

        top = QHBoxLayout()
        top.addWidget(QLabel("当前店铺"))
        self.shop_combo = ComboBox()
        self.shop_combo.setMinimumWidth(260)
        self.shop_combo.currentIndexChanged.connect(self._shop_changed)
        top.addWidget(self.shop_combo)
        top.addStretch()
        self.status_label = QLabel("等待加载")
        self.status_label.setStyleSheet("color:#64748b")
        top.addWidget(self.status_label)
        self.import_corpus_btn = PushButton("导入语料")
        self.import_corpus_btn.setVisible(self.can_write)
        self.import_corpus_btn.clicked.connect(self._import_corpus)
        top.addWidget(self.import_corpus_btn)
        self.rescan_btn = PushButton("扫描 Obsidian")
        self.rescan_btn.setVisible(self.can_write)
        self.rescan_btn.clicked.connect(self._scan_obsidian)
        top.addWidget(self.rescan_btn)
        self.migrate_btn = PushButton("兼容同步 SQLite→Obsidian")
        self.migrate_btn.setVisible(self.api_client.has_permission("settings.manage"))
        self.migrate_btn.clicked.connect(self._migrate_legacy)
        top.addWidget(self.migrate_btn)
        root.addLayout(top)

        notice = QLabel(
            "知识库固定为三块：平台规则、产品知识、客服知识。Obsidian 是唯一正文与 Agent 运行时来源；"
            "SQLite 不会删除，继续承担业务数据、结构化投影、PyQt 兼容与离线待同步队列。"
        )
        notice.setWordWrap(True)
        notice.setStyleSheet("padding:10px 12px;border-radius:8px;background:#eef6ff;color:#334155")
        root.addWidget(notice)

        self.tabs = QTabWidget()
        self.tables: Dict[str, QTableWidget] = {}
        self.add_buttons: Dict[str, QPushButton] = {}
        for knowledge_type in KNOWLEDGE_TYPES:
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 8, 0, 0)
            toolbar = QHBoxLayout()
            hint = QLabel(self._tab_hint(knowledge_type))
            hint.setStyleSheet("color:#64748b")
            toolbar.addWidget(hint)
            toolbar.addStretch()

            if knowledge_type == "product":
                self.product_search = QLineEdit()
                self.product_search.setPlaceholderText("搜索商品名 / goods_id…")
                self.product_search.setClearButtonEnabled(True)
                self.product_search.setMinimumWidth(220)
                self.product_search.setMaximumWidth(320)
                self.product_search.setStyleSheet(
                    "QLineEdit{padding:6px 10px;border:1px solid #cbd5e1;border-radius:8px;background:white}"
                )
                self.product_search.textChanged.connect(self._filter_products)
                toolbar.addWidget(self.product_search)

                self.product_filter_label = QLabel("")
                self.product_filter_label.setStyleSheet("color:#64748b;font-size:12px")
                toolbar.addWidget(self.product_filter_label)

                self.sync_product_btn = PrimaryPushButton("从拼多多同步产品")
                self.sync_product_btn.setVisible(self.can_write)
                self.sync_product_btn.setToolTip("增量同步：拉取本地尚未入库的商品并提取知识")
                self.sync_product_btn.clicked.connect(lambda: self._sync_products(full_sync=False))
                toolbar.addWidget(self.sync_product_btn)

                self.full_sync_product_btn = PushButton("全量重同步")
                self.full_sync_product_btn.setVisible(self.can_write)
                self.full_sync_product_btn.setToolTip("全量重同步：重新拉取并覆盖本店全部商品知识（较慢）")
                self.full_sync_product_btn.setStyleSheet(
                    "QPushButton{background:#fff7ed;color:#9a3412;border:1px solid #fdba74;"
                    "border-radius:6px;padding:6px 12px;font-weight:600}"
                    "QPushButton:hover{background:#ffedd5}"
                )
                self.full_sync_product_btn.clicked.connect(lambda: self._sync_products(full_sync=True))
                toolbar.addWidget(self.full_sync_product_btn)

            add_button = PrimaryPushButton(f"添加{TYPE_NAMES[knowledge_type]}")
            add_button.setVisible(self.can_write)
            add_button.clicked.connect(lambda _checked=False, key=knowledge_type: self._edit_item(key, None))
            self.add_buttons[knowledge_type] = add_button
            toolbar.addWidget(add_button)
            page_layout.addLayout(toolbar)

            table = QTableWidget(0, len(self.table_headers[knowledge_type]))
            table.setHorizontalHeaderLabels(self.table_headers[knowledge_type])
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setAlternatingRowColors(True)
            table.verticalHeader().setVisible(False)
            table.horizontalHeader().setStretchLastSection(True)
            table.setStyleSheet(
                "QTableWidget{background:white;border:1px solid #e5e7eb;border-radius:8px;gridline-color:#eef0f3}"
                "QHeaderView::section{background:#f8fafc;padding:8px;border:0;border-bottom:1px solid #e5e7eb;font-weight:600}"
                "QTableWidget::item{padding:4px}"
            )
            if knowledge_type == "product":
                table.setColumnWidth(0, 64)
                table.setColumnWidth(1, 220)
                table.setColumnWidth(2, 100)
                table.setColumnWidth(5, 220)
                table.setColumnWidth(7, 210)
                header = table.horizontalHeader()
                if header is not None:
                    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
                    header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
                table.cellDoubleClicked.connect(
                    lambda row, _column: self._preview_product(self._item_at("product", row))
                )
            else:
                table.cellDoubleClicked.connect(
                    lambda row, _column, key=knowledge_type: self._edit_item(
                        key, self._item_at(key, row), view_only=not self.can_write
                    )
                )
            self.tables[knowledge_type] = table
            page_layout.addWidget(table, 1)
            self.tabs.addTab(page, TYPE_NAMES[knowledge_type])

        self.tabs.currentChanged.connect(lambda _index: self.refresh_current())
        root.addWidget(self.tabs, 1)

    @staticmethod
    def _tab_hint(knowledge_type: str) -> str:
        return {
            "platform": "平台条款、禁限售要求、举证规则和处理 SOP",
            "product": "商品主图 · 完整度 · 卖点预览；支持搜索与拼多多同步",
            "cs": "标准话术、FAQ、场景标签、启用状态与适用范围",
        }[knowledge_type]

    def current_type(self) -> str:
        return KNOWLEDGE_TYPES[max(0, min(self.tabs.currentIndex(), len(KNOWLEDGE_TYPES) - 1))]

    def _load_shops(self):
        current = self.current_shop_id
        self.shop_combo.blockSignals(True)
        self.shop_combo.clear()
        seen = set()
        try:
            payload = self.api_client.get("/api/shops", timeout=15)
            rows = payload.get("items") or []
        except OperationsAPIError as exc:
            rows = []
            self.status_label.setText(str(exc))
        for row in rows:
            shop_id = str(row.get("shop_id") or "")
            if not shop_id or shop_id in seen:
                continue
            seen.add(shop_id)
            self.shop_combo.addItem(str(row.get("shop_name") or shop_id), shop_id)
        if current:
            index = self.shop_combo.findData(current)
            if index >= 0:
                self.shop_combo.setCurrentIndex(index)
        self.shop_combo.blockSignals(False)
        if self.shop_combo.count():
            self.current_shop_id = str(self.shop_combo.currentData() or "")
            self.refresh_current()
        else:
            self.current_shop_id = ""
            self.status_label.setText("暂无授权店铺")

    def _shop_changed(self, _index: int):
        self.current_shop_id = str(self.shop_combo.currentData() or "")
        if self.product_search is not None:
            self.product_search.blockSignals(True)
            self.product_search.clear()
            self.product_search.blockSignals(False)
        self.refresh_current()

    def refresh_current(self):
        knowledge_type = self.current_type()
        table = self.tables[knowledge_type]
        if not self.current_shop_id:
            table.setRowCount(0)
            self.status_label.setText("请选择授权店铺")
            return
        try:
            payload = self.api_client.get(
                "/api/knowledge",
                params={"shop_id": self.current_shop_id, "knowledge_type": knowledge_type, "include_disabled": True},
                timeout=30,
            )
            rows = list(payload.get("items") or [])
            self._items[knowledge_type] = rows
            if knowledge_type == "product":
                self._apply_product_filter()
            else:
                self._fill_table(knowledge_type, rows)
            primary = _source(payload.get("primary") or payload.get("source"))
            degraded = " · 运行时已降级" if payload.get("runtime_degraded") else ""
            self.status_label.setText(f"{TYPE_NAMES[knowledge_type]} {len(rows)} 条 · 权威源：{primary}{degraded}")
        except OperationsAPIError as exc:
            self._items[knowledge_type] = []
            table.setRowCount(0)
            self.status_label.setText(str(exc))
            self._message("error", f"知识加载失败：{exc}")

    def _filter_products(self, _text: str = ""):
        if self.current_type() == "product":
            self._apply_product_filter()

    def _apply_product_filter(self):
        rows = list(self._items.get("product") or [])
        query = (self.product_search.text() if self.product_search else "").strip().lower()
        if query:
            filtered = []
            for item in rows:
                name = str(item.get("title") or item.get("goods_name") or "").lower()
                goods_id = str(item.get("goods_id") or "").lower()
                if query in name or query in goods_id:
                    filtered.append(item)
            rows = filtered
        if self.product_filter_label is not None:
            total = len(self._items.get("product") or [])
            if query:
                self.product_filter_label.setText(f"显示 {len(rows)}/{total}")
            else:
                self.product_filter_label.setText(f"共 {total} 件" if total else "")
        self._fill_table("product", rows)

    def _fill_table(self, knowledge_type: str, rows: List[Dict[str, Any]]):
        table = self.tables[knowledge_type]
        table.setRowCount(len(rows))
        for row_index, item in enumerate(rows):
            if knowledge_type == "platform":
                values = [
                    item.get("title"), _short(item.get("content")), item.get("tags"),
                    "全局" if item.get("scope") == "global" else "当前店铺",
                    "启用" if item.get("enabled", True) else "禁用", _source(item.get("source")),
                    _sync(item.get("sync_status")), _time(item.get("updated_at")), "",
                ]
                for column, value in enumerate(values):
                    cell = QTableWidgetItem(str(value if value not in (None, "") else "—"))
                    cell.setToolTip(str(value or ""))
                    if column == 0:
                        cell.setData(Qt.ItemDataRole.UserRole, str(item.get("id") or ""))
                    table.setItem(row_index, column, cell)
                self._set_actions(knowledge_type, row_index, item)
                table.setRowHeight(row_index, 52)
            elif knowledge_type == "product":
                self._fill_product_row(table, row_index, item)
            else:
                values = [
                    item.get("title"), _short(item.get("content")), item.get("tags"),
                    "启用" if item.get("enabled", True) else "禁用",
                    "全局" if item.get("scope") == "global" else "当前店铺",
                    _source(item.get("source")), _time(item.get("updated_at")), "",
                ]
                for column, value in enumerate(values):
                    cell = QTableWidgetItem(str(value if value not in (None, "") else "—"))
                    cell.setToolTip(str(value or ""))
                    if column == 0:
                        cell.setData(Qt.ItemDataRole.UserRole, str(item.get("id") or ""))
                    table.setItem(row_index, column, cell)
                self._set_actions(knowledge_type, row_index, item)
                table.setRowHeight(row_index, 52)
        if knowledge_type != "product":
            table.resizeColumnsToContents()

    def _fill_product_row(self, table: QTableWidget, row_index: int, item: Dict[str, Any]):
        completeness = _product_completeness(item)
        name = str(item.get("title") or item.get("goods_name") or "—")
        goods_id = item.get("goods_id") or "—"
        price = item.get("price")
        if price in (None, ""):
            if item.get("price_min") is not None or item.get("price_max") is not None:
                price = f"{item.get('price_min') or '—'} ~ {item.get('price_max') or '—'}"
            else:
                price = "—"
        sold = item.get("sold_quantity")
        sold_text = "—" if sold in (None, "") else str(sold)
        selling = completeness["selling"]
        sync_text = f"{_sync(item.get('sync_status'))}\n{_time(item.get('updated_at') or item.get('last_extracted_at'))}"

        # 0: thumb placeholder
        thumb_cell = QTableWidgetItem("")
        thumb_cell.setData(Qt.ItemDataRole.UserRole, str(item.get("id") or ""))
        table.setItem(row_index, 0, thumb_cell)
        self._set_product_thumb(table, row_index, completeness["images"])

        # 1: product info
        info = QTableWidgetItem(f"{name}\nID {goods_id}")
        info.setToolTip(f"{name}\ngoods_id={goods_id}")
        table.setItem(row_index, 1, info)

        # 2: completeness badge-like text
        badge = QTableWidgetItem(completeness["label"])
        badge.setForeground(QColor(completeness["color"]))
        tip = "、".join(completeness["missing"]) if completeness["missing"] else "字段齐全"
        badge.setToolTip(f"完整度 {completeness['filled']}/{completeness['total']} · {tip}")
        badge.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        table.setItem(row_index, 2, badge)

        # 3-6
        for column, value, tip in (
            (3, price, str(price)),
            (4, sold_text, str(sold_text)),
            (5, _short(selling, 80) or "（暂无卖点）", selling or "暂无卖点/客服知识"),
            (6, sync_text, f"{_source(item.get('source'))} · {_sync(item.get('sync_status'))}"),
        ):
            cell = QTableWidgetItem(str(value))
            cell.setToolTip(tip)
            if column == 6:
                cell.setForeground(QColor("#475569"))
            table.setItem(row_index, column, cell)

        self._set_actions("product", row_index, item)
        table.setRowHeight(row_index, 64)

    def _set_product_thumb(self, table: QTableWidget, row: int, images: List[str]):
        label = QLabel()
        label.setFixedSize(48, 48)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(
            "background:#f1f5f9;border:1px solid #e2e8f0;border-radius:8px;color:#94a3b8;font-size:11px"
        )
        if not images:
            label.setText("无图")
            table.setCellWidget(row, 0, self._center_widget(label))
            return

        url = images[0]
        label.setToolTip(f"{len(images)} 张图\n{url}")
        cached = self._thumb_cache.get(url)
        if cached and not cached.isNull():
            label.setPixmap(cached.scaled(48, 48, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                          Qt.TransformationMode.SmoothTransformation))
        else:
            label.setText("…")
            worker = _ThumbLoader(url, size=48, parent=self)

            def on_loaded(loaded_url: str, pixmap: QPixmap, target=label, cache_url=url):
                self._thumb_workers.discard(worker)
                if pixmap and not pixmap.isNull():
                    self._thumb_cache[cache_url] = pixmap
                    if target is not None:
                        target.setPixmap(pixmap)
                        target.setText("")
                worker.deleteLater()

            worker.loaded.connect(on_loaded)
            self._thumb_workers.add(worker)
            worker.start()
        table.setCellWidget(row, 0, self._center_widget(label))

    @staticmethod
    def _center_widget(child: QWidget) -> QWidget:
        wrap = QWidget()
        layout = QHBoxLayout(wrap)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addStretch()
        layout.addWidget(child)
        layout.addStretch()
        return wrap

    def _set_actions(self, knowledge_type: str, row: int, item: Dict[str, Any]):
        table = self.tables[knowledge_type]
        column = table.columnCount() - 1
        actions = QWidget()
        layout = QHBoxLayout(actions)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(4)

        if knowledge_type == "product":
            preview = QPushButton("预览")
            preview.setStyleSheet(
                "QPushButton{background:#eff6ff;color:#1d4ed8;border:1px solid #bfdbfe;"
                "border-radius:6px;padding:4px 10px;font-weight:600}"
                "QPushButton:hover{background:#dbeafe}"
            )
            preview.clicked.connect(lambda _checked=False, current=item: self._preview_product(current))
            layout.addWidget(preview)

        view = QPushButton("查看")
        view.clicked.connect(
            lambda _checked=False, key=knowledge_type, current=item: self._edit_item(key, current, view_only=True)
        )
        layout.addWidget(view)
        if self.can_write:
            edit = QPushButton("编辑")
            edit.clicked.connect(
                lambda _checked=False, key=knowledge_type, current=item: self._edit_item(key, current)
            )
            delete = QPushButton("删除")
            delete.setStyleSheet("QPushButton{color:#b91c1c}")
            delete.clicked.connect(
                lambda _checked=False, key=knowledge_type, current=item: self._delete_item(key, current)
            )
            layout.addWidget(edit)
            layout.addWidget(delete)
        layout.addStretch()
        table.setCellWidget(row, column, actions)

    def _item_at(self, knowledge_type: str, row: int) -> Optional[Dict[str, Any]]:
        if knowledge_type == "product":
            # Table may be filtered; resolve by row contents is fragile — rebuild from filtered list.
            rows = list(self._items.get("product") or [])
            query = (self.product_search.text() if self.product_search else "").strip().lower()
            if query:
                rows = [
                    item for item in rows
                    if query in str(item.get("title") or item.get("goods_name") or "").lower()
                    or query in str(item.get("goods_id") or "").lower()
                ]
            return rows[row] if 0 <= row < len(rows) else None
        values = self._items.get(knowledge_type) or []
        return values[row] if 0 <= row < len(values) else None

    def _preview_product(self, item: Optional[Dict[str, Any]]):
        if not item:
            return
        dialog = ProductPreviewDialog(item, parent=self)
        dialog.exec()

    def _edit_item(self, knowledge_type: str, item: Optional[Dict[str, Any]], view_only: bool = False):
        if not view_only:
            try:
                self.api_client.require_permission("knowledge.write")
            except OperationsAPIError as exc:
                self._message("warning", str(exc))
                return
        dialog = KnowledgeEditorDialog(knowledge_type, item, writable=not view_only, parent=self)
        result = dialog.exec()
        if view_only or result != QDialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        try:
            if item:
                knowledge_id = self.api_client.path_segment(item.get("id") or "")
                self.api_client.patch(
                    f"/api/knowledge/{knowledge_id}", json=payload,
                    params={"shop_id": self.current_shop_id, "knowledge_type": knowledge_type}, timeout=30,
                )
            else:
                self.api_client.post(
                    "/api/knowledge",
                    json={"shop_id": self.current_shop_id, "knowledge_type": knowledge_type, **payload}, timeout=30,
                )
            self._message("success", f"{TYPE_NAMES[knowledge_type]}已保存到 Obsidian 权威知识库")
            self.refresh_current()
        except Exception as exc:
            self._message("error", f"保存失败：{str(exc)[:400]}")

    def _delete_item(self, knowledge_type: str, item: Dict[str, Any]):
        try:
            self.api_client.require_permission("knowledge.write")
        except OperationsAPIError as exc:
            self._message("warning", str(exc))
            return
        title = item.get("title") or item.get("goods_name") or item.get("goods_id")
        confirm = QMessageBox.question(
            self, "确认删除", f"确定删除“{title}”吗？\n\n将先删除 Obsidian 权威正文；Vault 不可用时服务端会阻止删除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        try:
            knowledge_id = self.api_client.path_segment(item.get("id") or "")
            self.api_client.delete(
                f"/api/knowledge/{knowledge_id}",
                params={"shop_id": self.current_shop_id, "knowledge_type": knowledge_type}, timeout=30,
            )
            self._message("success", "删除成功")
            self.refresh_current()
        except Exception as exc:
            self._message("error", f"删除失败：{str(exc)[:400]}")

    def _busy_buttons(self) -> List[Optional[QPushButton]]:
        return [
            self.import_corpus_btn,
            self.rescan_btn,
            self.migrate_btn,
            self.sync_product_btn,
            self.full_sync_product_btn,
        ]

    def _run_background(self, fn: Callable[[], Dict[str, Any]], *, busy_text: str, done: Callable[[Dict[str, Any]], None]):
        worker = _APICallWorker(fn, self)
        self._workers.add(worker)
        self.status_label.setText(busy_text)
        for button in self._busy_buttons():
            if button:
                button.setEnabled(False)

        def finish(result: Dict[str, Any]):
            self._workers.discard(worker)
            for button in self._busy_buttons():
                if button:
                    button.setEnabled(True)
            done(result)
            worker.deleteLater()

        def fail(message: str):
            self._workers.discard(worker)
            for button in self._busy_buttons():
                if button:
                    button.setEnabled(True)
            self._message("error", message)
            self.refresh_current()
            worker.deleteLater()

        worker.succeeded.connect(finish)
        worker.failed.connect(fail)
        worker.start()

    def _import_corpus(self):
        if not self.current_shop_id:
            self._message("warning", "请先选择店铺")
            return
        try:
            self.api_client.require_permission("knowledge.write")
        except OperationsAPIError as exc:
            self._message("warning", str(exc))
            return
        dialog = CorpusIngestDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.payload()
        shop_id = self.current_shop_id
        instructions = data.get("instructions") or ""

        def call():
            if data["mode"] == "url":
                return self.api_client.post(
                    "/api/knowledge/ingest/url",
                    json={
                        "shop_id": shop_id,
                        "url": data["url"],
                        "instructions": instructions,
                    },
                    timeout=600,
                )
            files = []
            try:
                for path in data["files"]:
                    name = Path(path).name
                    files.append(("files", (name, open(path, "rb"), "application/octet-stream")))
                return self.api_client.request(
                    "POST",
                    "/api/knowledge/ingest/upload",
                    data={"shop_id": shop_id, "instructions": instructions},
                    files=files,
                    timeout=600,
                )
            finally:
                for item in files:
                    handle = item[1][1]
                    try:
                        handle.close()
                    except Exception:
                        pass

        def done(result: Dict[str, Any]):
            ids = result.get("proposal_ids") or []
            message = result.get("message") or f"已生成 {len(ids)} 条待审核提案"
            if self.api_client.has_permission("settings.manage"):
                message += "。请到系统设置审核并通过后显式发布为未启用草稿。"
            else:
                message += "。请联系有系统设置权限的成员审核发布。"
            self._message("success", message)

        self._run_background(
            call,
            busy_text="模型整理语料中，可能需要一分钟…",
            done=done,
        )

    def _scan_obsidian(self):
        try:
            self.api_client.require_permission("knowledge.write")
        except OperationsAPIError as exc:
            self._message("warning", str(exc))
            return
        self._run_background(
            lambda: self.api_client.post("/api/knowledge/scan", timeout=120),
            busy_text="正在扫描 Obsidian Vault…",
            done=lambda result: (
                self._message("success", f"已扫描 {result.get('notes', 0)} 篇 Obsidian 笔记"), self.refresh_current()
            ),
        )

    def _migrate_legacy(self):
        try:
            self.api_client.require_permission("settings.manage")
        except OperationsAPIError as exc:
            self._message("warning", str(exc))
            return
        self._run_background(
            lambda: self.api_client.post("/api/knowledge/sync-sqlite-to-obsidian", timeout=600),
            busy_text="正在非破坏性同步历史 SQLite 知识…",
            done=lambda result: (
                self._message("success", f"已兼容同步 {result.get('exported', 0)} 条；SQLite 保持不变"), self.refresh_current()
            ),
        )

    def _sync_products(self, full_sync: bool = False):
        if not self.current_shop_id:
            self._message("warning", "请先选择店铺")
            return
        try:
            self.api_client.require_permission("knowledge.write")
        except OperationsAPIError as exc:
            self._message("warning", str(exc))
            return
        if full_sync:
            confirm = QMessageBox.question(
                self,
                "全量重同步",
                "将重新拉取本店全部商品并覆盖产品知识，耗时更长。\n\n确定继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
        shop_id = self.current_shop_id
        mode_text = "全量重同步" if full_sync else "增量同步"
        self._run_background(
            lambda: self.api_client.post(
                "/api/knowledge/products/sync",
                json={"shop_id": shop_id, "full_sync": full_sync}, timeout=1800,
            ),
            busy_text=f"正在从拼多多{mode_text}商品并提取产品知识…",
            done=lambda result: (
                self._message(
                    "success",
                    f"产品{mode_text}完成："
                    f"平台 {result.get('platform_total', 0)}，"
                    f"获取 {result.get('fetched', 0)}，"
                    f"本次处理 {result.get('scheduled', 0)}，"
                    f"跳过 {result.get('skipped', 0)}，"
                    f"成功 {result.get('success', 0)}，"
                    f"失败 {result.get('failed', 0)}，"
                    f"无效 {result.get('invalid_items', 0)}",
                ),
                self.refresh_current(),
            ),
        )

    def _message(self, level: str, content: str):
        method = getattr(InfoBar, level, InfoBar.info)
        method(title="", content=content, parent=self, duration=4500)

    def showEvent(self, event):
        super().showEvent(event)
        self._load_shops()
