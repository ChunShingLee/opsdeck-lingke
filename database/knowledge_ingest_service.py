"""Corpus ingest for knowledge: files/URLs -> LLM extract -> learning proposals.

Never writes production Obsidian knowledge directly. Output is always
pending_review learning proposals (proposal_type=knowledge) that require
human approve + explicit publish, then draft CS notes with enabled=false.
"""
from __future__ import annotations

import base64
import html
import json
import mimetypes
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from pypdf import PdfReader

from config import config as app_config
from database.agent_governance_service import AgentGovernanceService
from utils.logger_loguru import get_logger
from utils.runtime_path import ensure_temp_dir

logger = get_logger("KnowledgeIngest")

ALLOWED_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
TEXT_EXTENSIONS = {".txt", ".md", ".markdown"}
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_FILES_PER_JOB = 5
MAX_URL_BYTES = 2 * 1024 * 1024
MAX_PROPOSALS_PER_JOB = 20
MAX_EXTRACT_CHARS = 80_000


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^\w.\-一-龥]+", "_", (name or "corpus").strip())
    return (cleaned or "corpus")[:120]


def _guess_extension(filename: str, content_type: str = "") -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix in ALLOWED_EXTENSIONS:
        return suffix
    guessed = mimetypes.guess_extension((content_type or "").split(";")[0].strip()) or ""
    mapping = {
        ".jpe": ".jpg",
        ".jpeg": ".jpg",
        ".markdown": ".md",
    }
    guessed = mapping.get(guessed, guessed)
    return guessed if guessed in ALLOWED_EXTENSIONS else ""


def _strip_html(raw: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
    text = re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = re.sub(r"(?is)</p>", "\n\n", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def _truncate(text: str, limit: int = MAX_EXTRACT_CHARS) -> str:
    value = (text or "").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 20] + "\n\n…(内容已截断)"


class KnowledgeIngestService:
    def __init__(
        self,
        *,
        config_obj=None,
        governance: Optional[AgentGovernanceService] = None,
        llm_client: Any = None,
    ):
        self.config = config_obj or app_config
        self.governance = governance or AgentGovernanceService(config_obj=self.config)
        self._llm_client = llm_client
        self.root = ensure_temp_dir("knowledge_corpus")

    def _job_dir(self, job_id: str) -> Path:
        path = self.root / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _job_path(self, job_id: str) -> Path:
        return self._job_dir(job_id) / "job.json"

    def _write_job(self, job: Dict[str, Any]) -> Dict[str, Any]:
        path = self._job_path(str(job["id"]))
        path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        return job

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        path = self._job_path(str(job_id))
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _new_job(self, *, shop_id: str, source_kind: str, actor: str, instructions: str) -> Dict[str, Any]:
        job_id = str(uuid.uuid4())
        job = {
            "id": job_id,
            "shop_id": str(shop_id),
            "source_kind": source_kind,
            "status": "queued",
            "phase": "accepted",
            "instructions": (instructions or "").strip(),
            "created_by": actor,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
            "sources": [],
            "proposal_ids": [],
            "proposals": [],
            "error": None,
            "message": "任务已创建",
        }
        return self._write_job(job)

    def _update(self, job: Dict[str, Any], **changes: Any) -> Dict[str, Any]:
        job.update(changes)
        job["updated_at"] = _now_iso()
        return self._write_job(job)

    def _validate_bytes(self, raw: bytes, *, filename: str, content_type: str = "") -> str:
        if not raw:
            raise ValueError(f"文件为空: {filename or 'unknown'}")
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"文件超过 {MAX_FILE_BYTES // (1024 * 1024)}MB 限制: {filename}")
        ext = _guess_extension(filename, content_type)
        if not ext:
            raise ValueError(
                f"不支持的文件类型: {filename or content_type or 'unknown'}。"
                "v1 仅支持 txt/md/pdf/png/jpg/jpeg/webp/gif"
            )
        return ext

    def _extract_text_from_pdf(self, path: Path) -> str:
        reader = PdfReader(str(path))
        chunks: List[str] = []
        for page in reader.pages:
            try:
                chunks.append(page.extract_text() or "")
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning(f"PDF 页面提取失败: {exc}")
        return _truncate("\n".join(chunks).strip())

    def _read_source_payload(self, source: Dict[str, Any]) -> Dict[str, Any]:
        path = Path(source["path"])
        ext = source["extension"]
        if ext in TEXT_EXTENSIONS:
            text = path.read_text(encoding="utf-8", errors="ignore")
            return {"kind": "text", "text": _truncate(text), "images": []}
        if ext == ".pdf":
            text = self._extract_text_from_pdf(path)
            images: List[Dict[str, str]] = []
            if not text:
                # No embedded text: keep a short marker; multimodal models can still
                # receive any future image renders, but v1 only ships text-layer PDF.
                text = "（PDF 未能提取到可选中文本，请结合文件名与运营补充说明整理话术。）"
            return {"kind": "pdf", "text": text, "images": images}
        if ext in IMAGE_EXTENSIONS:
            raw = path.read_bytes()
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            data_url = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
            return {
                "kind": "image",
                "text": f"图片文件：{source.get('filename') or path.name}",
                "images": [{"url": data_url, "filename": source.get("filename") or path.name}],
            }
        raise ValueError(f"不支持的扩展名: {ext}")

    def _fetch_url(self, url: str) -> Dict[str, Any]:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("链接必须是有效的 http(s) 公开地址")
        host = (parsed.hostname or "").lower()
        if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
            raise ValueError("不允许抓取本机或内网链接")
        req = Request(
            url,
            headers={
                "User-Agent": "PDD-Operations-KnowledgeIngest/1.0",
                "Accept": "text/html,application/xhtml+xml,text/plain,application/pdf;q=0.9,*/*;q=0.8",
            },
            method="GET",
        )
        try:
            with urlopen(req, timeout=20) as response:
                content_type = str(response.headers.get("Content-Type") or "")
                raw = response.read(MAX_URL_BYTES + 1)
        except HTTPError as exc:
            raise ValueError(f"链接抓取失败: HTTP {exc.code}") from exc
        except URLError as exc:
            raise ValueError(f"链接抓取失败: {exc.reason}") from exc
        if len(raw) > MAX_URL_BYTES:
            raise ValueError(f"链接内容超过 {MAX_URL_BYTES // (1024 * 1024)}MB 限制")
        lower_type = content_type.lower()
        if "pdf" in lower_type or url.lower().endswith(".pdf"):
            return {"kind": "pdf_bytes", "raw": raw, "content_type": content_type, "filename": Path(parsed.path).name or "page.pdf"}
        if any(x in lower_type for x in ("image/",)) or Path(parsed.path).suffix.lower() in IMAGE_EXTENSIONS:
            return {"kind": "image_bytes", "raw": raw, "content_type": content_type, "filename": Path(parsed.path).name or "image.bin"}
        # Treat remaining as text/html
        charset = "utf-8"
        match = re.search(r"charset=([\w-]+)", content_type, flags=re.I)
        if match:
            charset = match.group(1)
        try:
            decoded = raw.decode(charset, errors="ignore")
        except LookupError:
            decoded = raw.decode("utf-8", errors="ignore")
        text = _strip_html(decoded) if "html" in lower_type or "<html" in decoded[:500].lower() else decoded
        return {
            "kind": "text",
            "text": _truncate(text),
            "content_type": content_type,
            "filename": Path(parsed.path).name or url,
        }

    def _llm_chat(self, messages: List[Dict[str, Any]]) -> str:
        if self._llm_client is not None:
            return self._llm_client.chat(messages)

        from openai import OpenAI

        model_name = str(self.config.get("llm.model_name", "") or "").strip()
        api_key = str(self.config.get("llm.api_key", "") or "").strip()
        api_base = str(self.config.get("llm.api_base", "") or "").strip() or None
        if not api_key or not model_name:
            raise ValueError("未配置 LLM（llm.api_key / llm.model_name），无法从语料整理话术")

        client = OpenAI(api_key=api_key, base_url=api_base, timeout=120.0)
        response = client.chat.completions.create(
            model=model_name,
            messages=messages,
            temperature=0.2,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content or ""
        return content.strip()

    def _parse_items(self, content: str) -> List[Dict[str, Any]]:
        text = content.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        data = json.loads(text)
        if isinstance(data, dict):
            items = data.get("items") or data.get("scripts") or data.get("knowledge") or []
            if not items and data.get("title") and data.get("content"):
                items = [data]
        elif isinstance(data, list):
            items = data
        else:
            items = []
        normalized: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            body = str(item.get("content") or item.get("reply") or item.get("script") or "").strip()
            if not title or not body:
                continue
            tags = item.get("tags") or []
            if isinstance(tags, str):
                tags = [part.strip() for part in re.split(r"[,，/|]", tags) if part.strip()]
            elif isinstance(tags, list):
                tags = [str(x).strip() for x in tags if str(x).strip()]
            else:
                tags = []
            scenario = str(item.get("scenario") or "").strip()
            if scenario and scenario not in tags:
                tags.append(scenario)
            for required in ("语料导入", "待启用"):
                if required not in tags:
                    tags.append(required)
            normalized.append(
                {
                    "title": title[:255],
                    "content": body[:50000],
                    "tags": tags[:20],
                    "scenario": scenario,
                }
            )
            if len(normalized) >= MAX_PROPOSALS_PER_JOB:
                break
        return normalized

    def _build_messages(
        self,
        *,
        shop_id: str,
        instructions: str,
        payloads: Sequence[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        system = (
            "你是电商客服知识整理助手。根据运营上传的语料，提取可直接用于拼多多客服回复的标准话术/FAQ。"
            "只输出 JSON 对象，格式："
            '{"items":[{"title":"场景标题","content":"完整回复话术或FAQ正文","tags":["标签"],"scenario":"场景名"}]}。'
            "要求："
            "1) 不要编造平台政策、承诺时效或赔付；语料没有的信息不要补全。"
            "2) content 使用客服可直接发送的口语化中文，可含分点。"
            "3) 每条聚焦一个场景；最多输出 20 条。"
            "4) 若语料是产品说明书，也整理成客服问答话术，而不是原文照搬。"
        )
        parts: List[Dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    f"店铺 ID: {shop_id}\n"
                    f"目标知识类型: 客服知识(cs)\n"
                    f"补充说明: {instructions or '无'}\n"
                    "请从下列语料整理 items。"
                ),
            }
        ]
        for index, payload in enumerate(payloads, start=1):
            label = payload.get("label") or f"语料{index}"
            text = payload.get("text") or ""
            parts.append({"type": "text", "text": f"\n--- {label} ---\n{text}"})
            for image in payload.get("images") or []:
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": image["url"]},
                    }
                )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": parts},
        ]

    def _create_proposals(
        self,
        *,
        job: Dict[str, Any],
        items: List[Dict[str, Any]],
        actor: str,
        source_labels: Sequence[str],
    ) -> List[Dict[str, Any]]:
        created: List[Dict[str, Any]] = []
        for item in items:
            evidence = [
                {
                    "source": "corpus_ingest",
                    "job_id": job["id"],
                    "shop_id": job["shop_id"],
                    "knowledge_type": "cs",
                    "enabled_on_publish": False,
                    "tags": item.get("tags") or [],
                    "sources": list(source_labels),
                    "scenario": item.get("scenario") or "",
                }
            ]
            rationale = (
                f"语料导入任务 {job['id']} 自动整理，待人工审核。"
                f"来源：{', '.join(source_labels) or '未知'}。"
                "发布后将写入客服知识草稿（enabled=false），需在知识库手动启用后才参与自动回复。"
            )
            proposal = self.governance.create_proposal(
                {
                    "proposal_type": "knowledge",
                    "title": item["title"],
                    "rationale": rationale,
                    "current_content": "",
                    "proposed_content": item["content"],
                    "evidence": evidence,
                },
                actor=f"corpus_ingest:{actor}",
            )
            created.append(proposal)
        return created

    def _run_extraction(self, job: Dict[str, Any], payloads: List[Dict[str, Any]], actor: str) -> Dict[str, Any]:
        self._update(job, status="running", phase="extracting", message="正在调用模型整理话术")
        messages = self._build_messages(
            shop_id=job["shop_id"],
            instructions=job.get("instructions") or "",
            payloads=payloads,
        )
        raw = self._llm_chat(messages)
        try:
            items = self._parse_items(raw)
        except (json.JSONDecodeError, TypeError, ValueError) as exc:
            raise ValueError(f"模型返回无法解析的 JSON：{exc}") from exc
        if not items:
            raise ValueError("模型未整理出可用话术，请补充更清晰的语料或说明后重试")

        source_labels = [str(x.get("label") or x.get("filename") or x.get("url") or "source") for x in payloads]
        proposals = self._create_proposals(
            job=job, items=items, actor=actor, source_labels=source_labels
        )
        return self._update(
            job,
            status="completed",
            phase="proposals_created",
            message=f"已生成 {len(proposals)} 条待审核知识提案",
            proposal_ids=[p["id"] for p in proposals],
            proposals=[
                {
                    "id": p["id"],
                    "title": p["title"],
                    "status": p["status"],
                    "proposal_type": p["proposal_type"],
                }
                for p in proposals
            ],
            error=None,
        )

    def ingest_files(
        self,
        *,
        shop_id: str,
        files: Sequence[Dict[str, Any]],
        actor: str,
        instructions: str = "",
    ) -> Dict[str, Any]:
        if not str(shop_id or "").strip():
            raise ValueError("shop_id 不能为空")
        if not files:
            raise ValueError("请至少上传一个语料文件")
        if len(files) > MAX_FILES_PER_JOB:
            raise ValueError(f"单次最多上传 {MAX_FILES_PER_JOB} 个文件")

        job = self._new_job(shop_id=shop_id, source_kind="upload", actor=actor, instructions=instructions)
        try:
            self._update(job, status="running", phase="saving", message="正在保存语料文件")
            payloads: List[Dict[str, Any]] = []
            sources: List[Dict[str, Any]] = []
            for index, item in enumerate(files, start=1):
                filename = str(item.get("filename") or f"file-{index}")
                content_type = str(item.get("content_type") or "")
                raw: bytes = item.get("content") or b""
                ext = self._validate_bytes(raw, filename=filename, content_type=content_type)
                stored_name = f"{index:02d}_{_safe_name(Path(filename).stem)}{ext}"
                path = self._job_dir(job["id"]) / stored_name
                path.write_bytes(raw)
                source = {
                    "filename": filename,
                    "stored_name": stored_name,
                    "path": str(path),
                    "extension": ext,
                    "size": len(raw),
                    "content_type": content_type,
                    "label": filename,
                }
                sources.append(source)
                payload = self._read_source_payload(source)
                payload["label"] = filename
                payloads.append(payload)
            self._update(job, sources=sources)
            return self._run_extraction(job, payloads, actor)
        except Exception as exc:
            logger.exception(f"语料导入失败 job={job.get('id')}: {exc}")
            return self._update(
                job,
                status="failed",
                phase="error",
                error=str(exc),
                message=str(exc),
            )

    def ingest_url(
        self,
        *,
        shop_id: str,
        url: str,
        actor: str,
        instructions: str = "",
    ) -> Dict[str, Any]:
        if not str(shop_id or "").strip():
            raise ValueError("shop_id 不能为空")
        url = str(url or "").strip()
        if not url:
            raise ValueError("url 不能为空")

        job = self._new_job(shop_id=shop_id, source_kind="url", actor=actor, instructions=instructions)
        try:
            self._update(job, status="running", phase="fetching", message="正在抓取公开链接")
            fetched = self._fetch_url(url)
            payloads: List[Dict[str, Any]] = []
            sources: List[Dict[str, Any]] = []
            if fetched["kind"] == "text":
                text_path = self._job_dir(job["id"]) / "page.txt"
                text_path.write_text(fetched["text"], encoding="utf-8")
                source = {
                    "url": url,
                    "filename": fetched.get("filename") or "page.txt",
                    "path": str(text_path),
                    "extension": ".txt",
                    "size": len(fetched["text"].encode("utf-8")),
                    "content_type": fetched.get("content_type") or "text/html",
                    "label": url,
                }
                sources.append(source)
                payloads.append({"label": url, "text": fetched["text"], "images": []})
            elif fetched["kind"] == "pdf_bytes":
                filename = fetched.get("filename") or "page.pdf"
                ext = self._validate_bytes(fetched["raw"], filename=filename, content_type="application/pdf")
                path = self._job_dir(job["id"]) / f"01_{_safe_name(Path(filename).stem)}{ext}"
                path.write_bytes(fetched["raw"])
                source = {
                    "url": url,
                    "filename": filename,
                    "path": str(path),
                    "extension": ext,
                    "size": len(fetched["raw"]),
                    "content_type": "application/pdf",
                    "label": url,
                }
                sources.append(source)
                payload = self._read_source_payload(source)
                payload["label"] = url
                payloads.append(payload)
            elif fetched["kind"] == "image_bytes":
                filename = fetched.get("filename") or "image.bin"
                ext = self._validate_bytes(
                    fetched["raw"],
                    filename=filename,
                    content_type=fetched.get("content_type") or "",
                )
                path = self._job_dir(job["id"]) / f"01_{_safe_name(Path(filename).stem)}{ext}"
                path.write_bytes(fetched["raw"])
                source = {
                    "url": url,
                    "filename": filename,
                    "path": str(path),
                    "extension": ext,
                    "size": len(fetched["raw"]),
                    "content_type": fetched.get("content_type") or "",
                    "label": url,
                }
                sources.append(source)
                payload = self._read_source_payload(source)
                payload["label"] = url
                payloads.append(payload)
            else:
                raise ValueError("无法识别链接内容类型")
            self._update(job, sources=sources)
            return self._run_extraction(job, payloads, actor)
        except Exception as exc:
            logger.exception(f"链接导入失败 job={job.get('id')}: {exc}")
            return self._update(
                job,
                status="failed",
                phase="error",
                error=str(exc),
                message=str(exc),
            )
