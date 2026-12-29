"""Shared agent persona context for auto-reply, workbench, and diagnosis.

Goal 5: multi-entry surfaces share the same reviewed prompt / skill / memory
foundation. Hermes may enhance text, but must not invent a separate personality
or bypass proposal-only learning.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _clip(value: Any, limit: int = 400) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def build_shared_agent_context(
    *,
    shop_id: Optional[str] = None,
    buyer_uid: Optional[str] = None,
    query: str = "",
    skill_limit: int = 5,
    memory_limit: int = 8,
    governance_service: Any = None,
    memory_service: Any = None,
    record_hits: bool = False,
    hit_surface: str = "shared_context",
) -> Dict[str, Any]:
    """Load runtime-compatible prompt/skills/memories for non-chat surfaces.

    Fail-closed: any storage/import error yields empty persona parts so rules
    still work without Hermes or local DB memory.

    When record_hits=True, increment Skill/Memory hit counters for this surface
    (telemetry only; never auto-publish or platform-submit).
    """
    shop_key = None if not shop_id or str(shop_id) in {"", "all", "None"} else str(shop_id)
    buyer_key = str(buyer_uid).strip() if buyer_uid else None
    query_text = str(query or "").strip()

    prompt: Dict[str, Any] = {}
    skills: List[Dict[str, Any]] = []
    memories: List[Dict[str, Any]] = []
    skills_text = ""
    memories_text = ""

    try:
        if governance_service is None:
            from database.agent_governance_service import AgentGovernanceService

            governance_service = AgentGovernanceService()
        runtime = governance_service.runtime_context() or {}
        prompt_raw = runtime.get("prompt") or {}
        if isinstance(prompt_raw, dict):
            prompt = {
                "id": prompt_raw.get("id"),
                "name": prompt_raw.get("name"),
                "version": prompt_raw.get("version"),
                "tone": _clip(prompt_raw.get("tone"), 120),
                "response_style": _clip(prompt_raw.get("response_style"), 120),
                "language_policy": _clip(prompt_raw.get("language_policy"), 200),
                "role_prompt_excerpt": _clip(prompt_raw.get("role_prompt"), 500),
                "handoff_rules": [
                    _clip(x, 120) for x in (prompt_raw.get("handoff_rules") or [])[:8]
                ],
            }
        enabled_skills = [
            s for s in (runtime.get("skills") or []) if isinstance(s, dict) and s.get("enabled", True)
        ]
        try:
            from Agent.CustomerAgent.custom.message_builder import MessageBuilder

            selected = MessageBuilder.select_relevant_skills(
                enabled_skills,
                query=query_text,
                limit=max(1, min(int(skill_limit or 5), 12)),
            )
        except Exception:
            selected = sorted(
                enabled_skills,
                key=lambda s: (int(s.get("priority") or 100), str(s.get("name") or "")),
            )[: max(1, min(int(skill_limit or 5), 12))]
        for skill in selected:
            skills.append(
                {
                    "id": skill.get("id"),
                    "name": skill.get("name"),
                    "priority": skill.get("priority"),
                    "trigger_phrases": list(skill.get("trigger_phrases") or [])[:12],
                    "content_excerpt": _clip(skill.get("content") or skill.get("description"), 500),
                }
            )
        if skills:
            lines = []
            for skill in skills:
                lines.append(
                    f"- {skill.get('name') or 'Skill'}: {skill.get('content_excerpt') or ''}"
                )
            skills_text = "【本轮相关 Skill】\n" + "\n".join(lines)
    except Exception as exc:
        logger.debug("shared agent prompt/skills unavailable: %s", exc)

    try:
        if memory_service is None:
            from database.memory_service import AgentMemoryService

            memory_service = AgentMemoryService()
        memories = memory_service.runtime_memories(
            shop_id=shop_key,
            buyer_uid=buyer_key,
            limit=max(1, min(int(memory_limit or 8), 20)),
        )
        memories_text = memory_service.format_for_prompt(memories) or ""
    except Exception as exc:
        logger.debug("shared agent memories unavailable: %s", exc)
        memories = []
        memories_text = ""

    persona_bits = []
    if prompt.get("name"):
        persona_bits.append(f"Prompt:{prompt.get('name')}")
    if skills:
        persona_bits.append(f"Skills:{len(skills)}")
    if memories:
        persona_bits.append(f"Memory:{len(memories)}")

    runtime_hits: Dict[str, Any] = {
        "surface": str(hit_surface or "shared_context")[:80],
        "recorded": False,
        "skills": [],
        "memories": [],
        "skill_hit_total": 0,
        "memory_hit_total": 0,
    }
    if record_hits and (skills or memories):
        skill_ids = [s.get("id") for s in skills if s.get("id") is not None]
        memory_ids = [m.get("id") for m in memories if isinstance(m, dict) and m.get("id") is not None]
        skill_hit = {"updated": 0}
        memory_hit = {"updated": 0}
        try:
            if skill_ids and governance_service is not None and hasattr(governance_service, "record_skill_hits"):
                skill_hit = governance_service.record_skill_hits(
                    skill_ids,
                    surface=str(hit_surface or "shared_context"),
                    query=query_text,
                ) or {"updated": 0}
        except Exception as exc:
            logger.debug("skill hit record failed: %s", exc)
            skill_hit = {"updated": 0, "error": "hit_record_failed"}
        try:
            if memory_ids and memory_service is not None and hasattr(memory_service, "record_memory_hits"):
                memory_hit = memory_service.record_memory_hits(
                    memory_ids,
                    surface=str(hit_surface or "shared_context"),
                ) or {"updated": 0}
        except Exception as exc:
            logger.debug("memory hit record failed: %s", exc)
            memory_hit = {"updated": 0, "error": "hit_record_failed"}
        runtime_hits = {
            "surface": str(hit_surface or "shared_context")[:80],
            "recorded": bool(int(skill_hit.get("updated") or 0) or int(memory_hit.get("updated") or 0)),
            "skills": [
                {
                    "id": s.get("id"),
                    "name": s.get("name"),
                    "match_mode": "trigger_or_priority",
                }
                for s in skills
                if s.get("id") is not None
            ][:12],
            "memories": [
                {
                    "id": m.get("id"),
                    "title": m.get("title"),
                    "memory_type": m.get("memory_type"),
                }
                for m in memories
                if isinstance(m, dict) and m.get("id") is not None
            ][:12],
            "skill_hit_total": int(skill_hit.get("updated") or 0),
            "memory_hit_total": int(memory_hit.get("updated") or 0),
            "recorded_at": skill_hit.get("recorded_at") or memory_hit.get("recorded_at"),
        }

    return {
        "shop_id": shop_key,
        "buyer_uid": buyer_key,
        "query": _clip(query_text, 300),
        "prompt": prompt,
        "skills": skills,
        "memories": [
            {
                "id": m.get("id"),
                "memory_type": m.get("memory_type"),
                "title": m.get("title"),
                "content_excerpt": _clip(m.get("content"), 400),
                "shop_id": m.get("shop_id"),
                "buyer_uid": m.get("buyer_uid"),
            }
            for m in memories
            if isinstance(m, dict)
        ],
        "skills_text": skills_text,
        "memories_text": memories_text,
        "persona_summary": " · ".join(persona_bits) or "default-rules",
        "runtime_hits": runtime_hits,
    }


def apply_persona_to_workbench_suggestion(
    suggestion: Dict[str, Any],
    context: Dict[str, Any],
) -> Dict[str, Any]:
    """Annotate rule suggestion with shared skill/memory without auto-executing."""
    result = dict(suggestion or {})
    skills = context.get("skills") or []
    memories = context.get("memories") or []
    if not skills and not memories and not (context.get("prompt") or {}).get("name"):
        result["shared_persona"] = {
            "applied": False,
            "persona_summary": context.get("persona_summary") or "default-rules",
        }
        return result

    note_parts = [str(result.get("internal_note") or "").strip()]
    note_parts.append(
        "共用人格基础："
        + str(context.get("persona_summary") or "default-rules")
        + "（与自动回复同一套已审核 Prompt/Skill/记忆；候选记忆须人工启用）。"
    )
    if skills:
        names = "、".join(str(s.get("name") or "Skill") for s in skills[:5])
        note_parts.append(f"相关 Skill：{names}。")
    if memories:
        titles = "、".join(
            f"{m.get('memory_type') or 'memory'}:{m.get('title') or '未命名'}" for m in memories[:5]
        )
        note_parts.append(f"已启用分层记忆：{titles}。")
    if skills:
        top_name = str((skills[0] or {}).get("name") or "Skill").strip() or "Skill"
        note_parts.append(
            f"二次处理命中 Skill：{top_name}（已发布/已启用；仅注入草稿，不自动提交平台）。"
        )
    result["internal_note"] = " ".join(p for p in note_parts if p)[:2000]

    # Surface matched published Skill SOP into draft for second-handling speed.
    # Skills here are already selected by trigger ranking + enabled-only runtime.
    skill_lines = []
    for skill in skills[:4]:
        if not isinstance(skill, dict):
            continue
        name = str(skill.get("name") or "").strip() or "Skill"
        content = str(skill.get("content_excerpt") or skill.get("content") or "").strip()
        if not content:
            continue
        skill_lines.append(f"- [{name}] {content}")
    if skill_lines:
        draft = str(result.get("draft_text") or "").rstrip()
        block = "【命中已发布 Skill SOP】\n" + "\n".join(skill_lines)
        if "【命中已发布 Skill SOP】" not in draft:
            result["draft_text"] = (draft + "\n\n" + block).strip()[:12000]

    # Surface shop SOP / env facts into draft as operator-visible constraints.
    sop_lines = []
    for mem in memories:
        mtype = str(mem.get("memory_type") or "")
        if mtype not in {"shop_sop", "env_fact", "buyer_profile"}:
            continue
        title = str(mem.get("title") or "").strip() or "记忆"
        content = str(mem.get("content_excerpt") or mem.get("content") or "").strip()
        if not content:
            continue
        label = {
            "shop_sop": "店铺口径",
            "env_fact": "环境事实",
            "buyer_profile": "买家备注",
        }.get(mtype, "记忆")
        sop_lines.append(f"- [{label}] {title}：{content}")
    if sop_lines:
        draft = str(result.get("draft_text") or "").rstrip()
        block = "【须遵守的店铺口径/记忆】\n" + "\n".join(sop_lines[:6])
        if "【须遵守的店铺口径/记忆】" not in draft:
            result["draft_text"] = (draft + "\n\n" + block).strip()[:12000]

    hits = context.get("runtime_hits") if isinstance(context.get("runtime_hits"), dict) else {}
    top_skill = skills[0] if skills and isinstance(skills[0], dict) else {}
    result["shared_persona"] = {
        "applied": True,
        "persona_summary": context.get("persona_summary"),
        "skill_names": [s.get("name") for s in skills[:8]],
        "top_skill_name": top_skill.get("name"),
        "top_skill_id": top_skill.get("id"),
        "skill_sop_injected": bool(skill_lines),
        "memory_titles": [m.get("title") for m in memories[:8]],
        "prompt_name": (context.get("prompt") or {}).get("name"),
        "runtime_hits": {
            "surface": hits.get("surface"),
            "skill_count": len(hits.get("skills") or skills[:8]),
            "memory_count": len(hits.get("memories") or memories[:8]),
            "skill_names": [s.get("name") for s in (hits.get("skills") or skills)[:8]],
            "memory_titles": [
                (m.get("title") if isinstance(m, dict) else None)
                for m in (hits.get("memories") or memories)[:8]
            ],
            "recorded": bool(hits.get("recorded")),
        },
    }
    if hits:
        result["runtime_hits"] = hits
    return result


def build_agent_capability_hub(
    *,
    shop_id: Optional[str] = None,
    config_obj: Any = None,
    governance_service: Any = None,
    memory_service: Any = None,
    recent_limit: int = 5,
) -> Dict[str, Any]:
    """Operator-facing Agent capability hub: persona + evolution pipeline + safety locks.

    Deep Hermes / self-contained goal: make the Agent surface read as an execution
    and evolution hub, not a model-relay settings panel. Never auto-publish.
    """
    try:
        from config import config as app_config
    except Exception:  # pragma: no cover - tests inject config_obj
        app_config = None
    cfg = config_obj or app_config

    def _cfg(key: str, default: Any = None) -> Any:
        if cfg is None:
            return default
        try:
            return cfg.get(key, default)
        except Exception:
            return default

    if governance_service is None:
        try:
            from database.agent_governance_service import AgentGovernanceService

            governance_service = AgentGovernanceService()
        except Exception as exc:
            logger.debug("capability hub governance unavailable: %s", exc)
            governance_service = None
    if memory_service is None and governance_service is not None:
        try:
            from database.memory_service import AgentMemoryService

            memory_service = AgentMemoryService(
                database_manager=getattr(governance_service, "db_manager", None)
            )
        except Exception as exc:
            logger.debug("capability hub memory unavailable: %s", exc)
            memory_service = None
    elif memory_service is None:
        try:
            from database.memory_service import AgentMemoryService

            memory_service = AgentMemoryService()
        except Exception as exc:
            logger.debug("capability hub memory unavailable: %s", exc)
            memory_service = None

    shared = build_shared_agent_context(
        shop_id=shop_id,
        governance_service=governance_service,
        memory_service=memory_service,
        skill_limit=8,
        memory_limit=8,
    )

    prompts: List[Dict[str, Any]] = []
    skills_all: List[Dict[str, Any]] = []
    proposals: List[Dict[str, Any]] = []
    feedback: List[Dict[str, Any]] = []
    memories: List[Dict[str, Any]] = []
    if governance_service is not None:
        try:
            prompts = list(governance_service.list_prompt_profiles() or [])
        except Exception as exc:
            logger.debug("capability hub prompts unavailable: %s", exc)
        try:
            skills_all = list(governance_service.list_skills(enabled_only=False) or [])
        except Exception as exc:
            logger.debug("capability hub skills unavailable: %s", exc)
        try:
            proposals = list(governance_service.list_proposals() or [])
        except Exception as exc:
            logger.debug("capability hub proposals unavailable: %s", exc)
        try:
            feedback = list(governance_service.list_feedback(limit=50) or [])
        except Exception as exc:
            logger.debug("capability hub feedback unavailable: %s", exc)
    if memory_service is not None:
        try:
            memories = list(
                memory_service.list_memories(
                    shop_id=None if not shop_id or str(shop_id) in {"", "all", "None"} else str(shop_id),
                    limit=200,
                )
                or []
            )
        except Exception as exc:
            logger.debug("capability hub memories unavailable: %s", exc)
            memories = []

    pending = [p for p in proposals if str(p.get("status") or "") == "pending_review"]
    approved = [p for p in proposals if str(p.get("status") or "") == "approved"]
    published = [p for p in proposals if str(p.get("status") or "") == "published"]
    enabled_skills = [s for s in skills_all if s.get("enabled")]
    enabled_memories = [m for m in memories if m.get("enabled")]
    disabled_memories = [m for m in memories if not m.get("enabled")]
    top_skill_hits = sorted(
        [s for s in skills_all if int(s.get("hit_count") or 0) > 0],
        key=lambda s: (-int(s.get("hit_count") or 0), str(s.get("name") or "")),
    )[: max(1, min(int(recent_limit or 5), 10))]
    top_memory_hits = sorted(
        [m for m in memories if int(m.get("hit_count") or 0) > 0],
        key=lambda m: (-int(m.get("hit_count") or 0), str(m.get("title") or "")),
    )[: max(1, min(int(recent_limit or 5), 10))]
    active_prompt = next((p for p in prompts if p.get("active")), None)
    if active_prompt is None and shared.get("prompt"):
        active_prompt = shared.get("prompt")

    backend = str(_cfg("agent.backend", "builtin") or "builtin")
    hermes_endpoint = str(_cfg("agent.hermes_endpoint", "") or "").strip()
    hermes_model = str(_cfg("agent.hermes_model", "") or "").strip()
    hermes_key = str(_cfg("agent.hermes_api_key", "") or "").strip()
    hermes_configured = bool(hermes_endpoint and hermes_model)
    ops_enhance = bool(_cfg("agent.ops_enhance", False))
    learning_enabled = bool(_cfg("learning.enabled", True))

    def _recent_proposal(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": row.get("id"),
            "title": row.get("title"),
            "proposal_type": row.get("proposal_type"),
            "status": row.get("status"),
            "updated_at": row.get("updated_at") or row.get("created_at"),
        }

    def _recent_memory(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": row.get("id"),
            "title": row.get("title"),
            "memory_type": row.get("memory_type"),
            "enabled": bool(row.get("enabled")),
            "shop_id": row.get("shop_id"),
            "updated_at": row.get("updated_at") or row.get("created_at"),
        }

    def _recent_feedback(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": row.get("id"),
            "feedback_type": row.get("feedback_type"),
            "shop_id": row.get("shop_id"),
            "created_at": row.get("created_at"),
        }

    limit = max(1, min(int(recent_limit or 5), 20))
    pipeline = {
        "feedback_count": len(feedback),
        "pending_proposals": len(pending),
        "approved_unpublished": len(approved),
        "published_proposals": len(published),
        "enabled_skills": len(enabled_skills),
        "total_skills": len(skills_all),
        "enabled_memories": len(enabled_memories),
        "pending_memories": len(disabled_memories),
        "active_prompt_name": (active_prompt or {}).get("name"),
        "active_prompt_version": (active_prompt or {}).get("version"),
        "skill_hit_total": sum(int(s.get("hit_count") or 0) for s in skills_all),
        "memory_hit_total": sum(int(m.get("hit_count") or 0) for m in memories),
        "skills_with_hits": len(top_skill_hits),
        "memories_with_hits": len(top_memory_hits),
        "recent_proposals": [_recent_proposal(p) for p in pending[:limit]],
        "recent_memories": [_recent_memory(m) for m in memories[:limit]],
        "recent_feedback": [_recent_feedback(f) for f in feedback[:limit]],
        "top_skill_hits": [
            {
                "id": s.get("id"),
                "name": s.get("name"),
                "hit_count": int(s.get("hit_count") or 0),
                "last_hit_at": s.get("last_hit_at"),
                "enabled": bool(s.get("enabled")),
            }
            for s in top_skill_hits
        ],
        "top_memory_hits": [
            {
                "id": m.get("id"),
                "title": m.get("title"),
                "memory_type": m.get("memory_type"),
                "hit_count": int(m.get("hit_count") or 0),
                "last_hit_at": m.get("last_hit_at"),
                "enabled": bool(m.get("enabled")),
            }
            for m in top_memory_hits
        ],
    }

    role = (
        "capability_engine"
        if hermes_configured or ops_enhance or learning_enabled
        else "local_rules"
    )
    summary_bits = [
        f"后端:{'Hermes' if backend == 'hermes' else 'Builtin'}",
        f"人格:{shared.get('persona_summary') or 'default-rules'}",
        f"待审提案:{pipeline['pending_proposals']}",
        f"待启用记忆:{pipeline['pending_memories']}",
    ]
    if ops_enhance:
        summary_bits.append("运营增强:开")

    return {
        "summary": " · ".join(summary_bits),
        "role": role,
        "role_label": "能力引擎 / 进化中枢" if role == "capability_engine" else "本地规则引擎",
        "backend": {
            "production": backend,
            "production_label": "Hermes" if backend == "hermes" else "Builtin（稳定默认）",
            "ops_enhance": ops_enhance,
            "hermes_configured": hermes_configured,
            "hermes_endpoint": hermes_endpoint or None,
            "hermes_model": hermes_model or None,
            "hermes_api_key_configured": bool(hermes_key),
        },
        "shared_persona": {
            "applied": bool(
                (shared.get("prompt") or {}).get("name")
                or shared.get("skills")
                or shared.get("memories")
            ),
            "persona_summary": shared.get("persona_summary") or "default-rules",
            "prompt_name": (shared.get("prompt") or {}).get("name"),
            "skill_names": [s.get("name") for s in (shared.get("skills") or [])[:8]],
            "memory_titles": [m.get("title") for m in (shared.get("memories") or [])[:8]],
            "surfaces": ["auto_reply", "workbench", "diagnosis"],
        },
        "learning_pipeline": pipeline,
        "execution": {
            "mode": "governed_workflow",
            "mode_label": "受控工作流执行（规则优先 / Hermes 可选规划）",
            "surfaces": ["workbench", "diagnosis", "learning", "auto_reply"],
            "workflows": [
                {
                    "code": "workbench_execution",
                    "label": "售后/工单执行计划",
                    "endpoint": "/api/commerce/workbench/plan",
                    "steps": ["verify", "draft", "review", "handoff", "record_result", "learn"],
                },
                {
                    "code": "run_until_human",
                    "label": "内部执行到人工门禁",
                    "endpoint": "/api/commerce/workbench/advance",
                    "mode": "until_human",
                    "steps": ["verify", "draft"],
                    "stops_before": ["review", "handoff", "record_result"],
                },
            ],
            "ops_enhance": ops_enhance,
            "hermes_planner": hermes_configured,
            "hermes_step_assist": hermes_configured,
            "step_kinds_assisted": ["verify", "draft", "learn"],
            "auto_executable": False,
            "platform_auto_submit": False,
            "runtime_hit_tracking": True,
            "pipeline_summary": True,
            "notes": [
                "Agent 生成多步骤执行计划，不直接写平台",
                "until_human 连续执行 Agent 内部步骤，在人工门禁前停下",
                "可选 Hermes 步骤辅助：核验结论 / 草稿润色 / learn 提案润色（fail-closed，proposal-only）",
                "handoff / 结果回填必须人工确认",
                "学习沉淀仍走 proposal_only",
                "Skill/记忆命中计入进化反馈，不自动发布",
            ],
        },
        "evolution_feedback": {
            "skill_hit_total": pipeline["skill_hit_total"],
            "memory_hit_total": pipeline["memory_hit_total"],
            "skills_with_hits": pipeline["skills_with_hits"],
            "memories_with_hits": pipeline["memories_with_hits"],
            "top_skill_hits": pipeline["top_skill_hits"],
            "top_memory_hits": pipeline["top_memory_hits"],
            "notes": [
                "命中次数表示运行时注入/选用次数，不等于平台处理成功",
                "二次处理更快依赖：发布 Skill + 启用记忆 + 命中排序",
                "永不 auto_publish；永不自动提交平台",
            ],
        },
        "safety": {
            "proposal_only": True,
            "auto_publish": False,
            "learning_enabled": learning_enabled,
            "production_mutation_requires_review": True,
            "platform_auto_submit": False,
            "notes": [
                "学习结果仅提案，人工审核后显式发布",
                "记忆候选默认禁用，启用后才注入运行时",
                "工作台草稿永不自动提交平台",
                "生产自动回复可保持 builtin；Hermes 负责增强与进化",
            ],
        },
        "next_actions": _capability_hub_next_actions(pipeline, learning_enabled, hermes_configured, ops_enhance),
    }


def _capability_hub_next_actions(
    pipeline: Dict[str, Any],
    learning_enabled: bool,
    hermes_configured: bool,
    ops_enhance: bool,
) -> List[Dict[str, str]]:
    actions: List[Dict[str, str]] = []
    pending = int(pipeline.get("pending_proposals") or 0)
    approved = int(pipeline.get("approved_unpublished") or 0)
    pending_mem = int(pipeline.get("pending_memories") or 0)
    if pending:
        actions.append(
            {
                "code": "review_proposals",
                "label": f"审核 {pending} 条学习提案",
                "href": "learning",
                "tier": "semi_auto",
            }
        )
    if approved:
        actions.append(
            {
                "code": "publish_approved",
                "label": f"显式发布 {approved} 条已通过提案",
                "href": "learning",
                "tier": "human_ai",
            }
        )
    if pending_mem:
        actions.append(
            {
                "code": "enable_memories",
                "label": f"启用或清理 {pending_mem} 条待启用记忆",
                "href": "learning",
                "tier": "semi_auto",
            }
        )
    if learning_enabled and int(pipeline.get("feedback_count") or 0) and not pending:
        actions.append(
            {
                "code": "generate_from_feedback",
                "label": "从反馈生成 Hermes 学习提案",
                "href": "learning",
                "tier": "semi_auto",
            }
        )
    if hermes_configured and not ops_enhance:
        actions.append(
            {
                "code": "enable_ops_enhance",
                "label": "可选开启 Hermes 运营增强（诊断/工作台）",
                "href": "agent",
                "tier": "auto",
            }
        )
    if not actions:
        actions.append(
            {
                "code": "healthy",
                "label": "进化流水线空闲；继续观察会话与工作台回流",
                "href": "dashboard",
                "tier": "auto",
            }
        )
    if not any(a.get("code") == "run_workbench_plan" for a in actions):
        actions.append(
            {
                "code": "run_workbench_plan",
                "label": "在售后工作台生成受控执行计划",
                "href": "aftersales",
                "tier": "semi_auto",
            }
        )
    if not any(a.get("code") == "run_until_human" for a in actions):
        actions.append(
            {
                "code": "run_until_human",
                "label": "工作台「内部执行到人工」跑核验/草稿",
                "href": "aftersales",
                "tier": "semi_auto",
            }
        )
    if hermes_configured and ops_enhance and not any(a.get("code") == "hermes_step_assist" for a in actions):
        actions.append(
            {
                "code": "hermes_step_assist",
                "label": "运营增强已开：步骤执行可走 Hermes 辅助",
                "href": "agent",
                "tier": "auto",
            }
        )
    return actions[:6]

