"""User, audit, and handoff rule administration routes."""

from __future__ import annotations

import re

from fastapi import APIRouter

from server.dependencies import *
from core.sensitive_word.rules import BUILTIN_RULES, CATEGORY_LABELS

router = APIRouter()

@router.get("/api/users")
def users(user=Depends(require("user.manage"))):
    return {"items": admin_repository.list_users()}


@router.post("/api/users")
def create_user(body: UserBody, request: Request, user=Depends(require("user.manage"))):
    if user["role"] != "owner" and body.role in {"owner", "admin"}:
        raise HTTPException(403, "只有所有者可以创建管理员或所有者")
    try:
        result = admin_repository.create_user(body.username, body.display_name, body.password, body.role, body.shop_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "user", result["id"], detail={"username": result["username"], "role": result["role"], "shops": result["shop_ids"]})
    return result


@router.patch("/api/users/{user_id}")
def update_user(user_id: int, body: UserPatch, request: Request, user=Depends(require("user.manage"))):
    target = next((x for x in admin_repository.list_users() if x["id"] == user_id), None)
    if not target:
        raise HTTPException(404, "用户不存在")
    if target["role"] == "owner" and user["role"] != "owner":
        raise HTTPException(403, "管理员不能修改所有者")
    if target["role"] == "owner" and body.role is not None and body.role != "owner":
        owners = [x for x in admin_repository.list_users() if x["role"] == "owner" and x["active"]]
        if len(owners) <= 1:
            raise HTTPException(400, "不能降级最后一个所有者")
    if target["role"] == "owner" and body.active is False:
        owners = [x for x in admin_repository.list_users() if x["role"] == "owner" and x["active"]]
        if len(owners) <= 1:
            raise HTTPException(400, "不能停用最后一个所有者")
    if body.role in {"owner", "admin"} and user["role"] != "owner":
        raise HTTPException(403, "只有所有者可以授予管理员以上角色")
    if user_id == user["id"] and body.active is False:
        raise HTTPException(400, "不能停用当前登录账号")
    try:
        result = admin_repository.update_user(user_id, **body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "update", "user", user_id, detail=body.model_dump(exclude_unset=True))
    return result


@router.get("/api/audit")
def audit_logs(limit: int = 200, user=Depends(require("audit.read"))):
    return {"items": admin_repository.list_audit(min(limit, 500))}
KEYWORD_MAX_LEN = 100
KEYWORD_IMPORT_LIMIT = 200
def _require_handoff_manage(user):
    """写操作服务端权限校验：settings.manage（owner/admin）。"""
    if not has_permission(user.get("role", ""), "settings.manage"):
        raise HTTPException(status_code=403, detail="无此操作权限")


def _reload_keyword_handler():
    """关键词变更后热刷新运行时 handler 缓存（若已初始化）。"""
    try:
        import Message as message_pkg
        handler = getattr(message_pkg, "_cached_keyword_handler", None)
        if handler is not None:
            handler.reload_keywords()
    except Exception:
        pass


def _keyword_hit_count():
    """近 7 天由关键词硬规则触发转人工的消息数；无数据返回 None（前端显示"暂无统计"）。"""
    try:
        from database.models import MessageRecord
        with db_manager.session_scope() as session:
            n = (
                session.query(MessageRecord)
                .filter(
                    MessageRecord.handler == "keyword",
                    MessageRecord.received_at >= datetime.now() - timedelta(days=7),
                )
                .count()
            )
            return n if n else None
    except Exception:
        return None


@router.get("/api/handoff/keywords")
def get_handoff_keywords(user=Depends(require("settings.manage"))):
    items = db_manager.get_all_keywords()
    return {
        "items": items,
        "total": len(items),
        "enabled": len(items),  # 当前机制无停用开关，全部生效
        "recent_hits": _keyword_hit_count(),
        "scope": "global",
    }


@router.post("/api/handoff/keywords")
def add_handoff_keyword(body: KeywordBody, request: Request, user=Depends(require("settings.manage"))):
    _require_handoff_manage(user)
    kw = body.keyword.strip()
    if not kw:
        raise HTTPException(400, "关键词不能为空")
    if len(kw) > KEYWORD_MAX_LEN:
        raise HTTPException(400, f"关键词长度不能超过 {KEYWORD_MAX_LEN} 个字符")
    if not db_manager.add_keyword(kw):
        raise HTTPException(409, f"关键词「{kw}」已存在")
    audit(request, user, "create", "handoff_keyword", kw, detail={"keyword": kw})
    _reload_keyword_handler()
    return {"ok": True, "item": db_manager.get_keyword(kw)}


@router.patch("/api/handoff/keywords/{keyword_id}")
def update_handoff_keyword(keyword_id: int, body: KeywordUpdateBody, request: Request, user=Depends(require("settings.manage"))):
    _require_handoff_manage(user)
    new_kw = body.keyword.strip()
    if not new_kw:
        raise HTTPException(400, "关键词不能为空")
    if len(new_kw) > KEYWORD_MAX_LEN:
        raise HTTPException(400, f"关键词长度不能超过 {KEYWORD_MAX_LEN} 个字符")
    old = db_manager.get_keyword_by_id(keyword_id)
    if not old:
        raise HTTPException(404, "关键词不存在")
    if not db_manager.update_keyword(old["keyword"], new_kw):
        raise HTTPException(409, f"关键词「{new_kw}」已存在")
    audit(request, user, "update", "handoff_keyword", new_kw, detail={"old": old["keyword"], "new": new_kw})
    _reload_keyword_handler()
    return {"ok": True, "item": db_manager.get_keyword(new_kw)}


@router.delete("/api/handoff/keywords/{keyword_id}")
def delete_handoff_keyword(keyword_id: int, request: Request, user=Depends(require("settings.manage"))):
    _require_handoff_manage(user)
    old = db_manager.get_keyword_by_id(keyword_id)
    if not old:
        raise HTTPException(404, "关键词不存在")
    if not db_manager.delete_keyword(old["keyword"]):
        raise HTTPException(404, "关键词不存在")
    audit(request, user, "delete", "handoff_keyword", old["keyword"], detail={"keyword": old["keyword"]})
    _reload_keyword_handler()
    return {"ok": True}


@router.post("/api/handoff/keywords/import")
def import_handoff_keywords(body: KeywordImportBody, request: Request, user=Depends(require("settings.manage"))):
    """批量导入：换行 / 英文逗号 / 中文逗号切分，自动去空格去重。"""
    _require_handoff_manage(user)
    import re as _re
    parts = [p.strip() for p in _re.split(r"[\n,，]", body.text) if p.strip()]
    if not parts:
        raise HTTPException(400, "未解析到有效关键词")
    if len(parts) > KEYWORD_IMPORT_LIMIT:
        raise HTTPException(400, f"单次最多导入 {KEYWORD_IMPORT_LIMIT} 个关键词（当前 {len(parts)} 个）")
    existing = {item["keyword"] for item in db_manager.get_all_keywords()}
    added, skipped = 0, 0
    seen = set()
    for kw in parts:
        if len(kw) > KEYWORD_MAX_LEN:
            skipped += 1
            continue
        if kw in existing or kw in seen:
            skipped += 1
            continue
        if db_manager.add_keyword(kw):
            added += 1
            seen.add(kw)
        else:
            skipped += 1
    audit(request, user, "import", "handoff_keyword", detail={"added": added, "skipped": skipped})
    if added:
        _reload_keyword_handler()
    return {"ok": True, "added": added, "skipped_duplicate": skipped, "items": db_manager.get_all_keywords()}


# ============================================================================
# 敏感词/违规拦截规则管理
# ============================================================================

def _sensitive_rule_view(rule: dict) -> dict:
    """规则 dict -> 前端展示（兼容内置/自定义两种来源）。"""
    return {
        "id": rule.get("id"),
        "rule_id": rule["rule_id"],
        "category": rule["category"],
        "category_label": CATEGORY_LABELS.get(rule["category"], rule["category"]),
        "label": rule["label"],
        "kind": rule["kind"],
        "keyword": rule.get("keyword"),
        "pattern": rule.get("pattern"),
        "triggers": rule.get("triggers"),
        "enabled": bool(rule.get("enabled", True)),
        "builtin": bool(rule.get("builtin", True)),
    }


def _sensitive_rules_overview():
    """内置 + 自定义规则汇总（含分类统计，供前端模块头部展示）。"""
    from core.sensitive_word.detector import SensitiveWordDetector
    from core.sensitive_word.rules import BUILTIN_RULES, CATEGORY_LABELS

    custom_rows = db_manager.get_all_sensitive_rules() or []
    custom_by_id = {row["rule_id"]: row for row in custom_rows}

    items = []
    for rule in BUILTIN_RULES:
        row = custom_by_id.get(rule.rule_id)
        if row:
            # 自定义记录若与内置 rule_id 同名，视为管理员停用/覆盖了该内置规则
            item = dict(row)
            item["builtin"] = True
            item["enabled"] = bool(row.get("enabled", True))
            items.append(_sensitive_rule_view(item))
        else:
            items.append(_sensitive_rule_view(rule.__dict__ if hasattr(rule, "__dict__") else {
                "rule_id": rule.rule_id, "category": rule.category, "label": rule.label,
                "kind": rule.kind, "keyword": rule.keyword, "pattern": rule.pattern,
                "triggers": ",".join(rule.triggers) if rule.triggers else None,
            }))
    for row in custom_rows:
        if row["rule_id"] not in {r["rule_id"] for r in BUILTIN_RULES}:
            items.append(_sensitive_rule_view(row))

    by_category: Dict[str, int] = {}
    for item in items:
        if item["enabled"]:
            by_category[item["category"]] = by_category.get(item["category"], 0) + 1
    return {
        "items": items,
        "total": len(items),
        "enabled": sum(1 for i in items if i["enabled"]),
        "custom": len(custom_rows),
        "by_category": by_category,
        "categories": [
            {"key": key, "label": CATEGORY_LABELS.get(key, key)}
            for key in ("wechat", "qq", "phone", "qrcode", "offline", "contact")
        ],
    }


@router.get("/api/sensitive/rules")
def get_sensitive_rules(user=Depends(require("settings.manage"))):
    return _sensitive_rules_overview()


@router.post("/api/sensitive/rules")
def add_sensitive_rule(body: SensitiveRuleBody, request: Request, user=Depends(require("settings.manage"))):
    """新增自定义敏感词规则；写后热刷新检测器。"""
    _require_handoff_manage(user)
    from core.sensitive_word.rules import validate_custom_rule

    rule_id = body.rule_id.strip()
    category = body.category.strip()
    label = body.label.strip()
    pattern = body.pattern.strip()
    if not rule_id or not re.match(r"^[a-zA-Z0-9_\-]+$", rule_id):
        raise HTTPException(400, "rule_id 只能包含字母、数字、下划线和中划线")
    if db_manager.get_sensitive_rule(rule_id):
        raise HTTPException(409, f"规则「{rule_id}」已存在")
    err = validate_custom_rule(body.kind, pattern, body.triggers)
    if err:
        raise HTTPException(400, err)
    if db_manager.add_sensitive_rule(
        rule_id, category, label, body.kind, pattern,
        triggers=body.triggers, enabled=bool(body.enabled),
    ) is None:
        raise HTTPException(409, f"规则「{rule_id}」已存在")
    audit(request, user, "create", "sensitive_rule", rule_id, detail={
        "rule_id": rule_id, "category": category, "label": label,
        "kind": body.kind, "pattern": pattern, "triggers": body.triggers,
        "enabled": bool(body.enabled),
    })
    _reload_sensitive_rules()
    return {"ok": True, "item": db_manager.get_sensitive_rule(rule_id)}


@router.patch("/api/sensitive/rules/{rule_id}")
def update_sensitive_rule(rule_id: str, body: SensitiveRuleUpdateBody, request: Request, user=Depends(require("settings.manage"))):
    """更新自定义敏感词规则（内置规则可用 rule_id 覆盖/停用）；写后热刷新检测器。"""
    _require_handoff_manage(user)
    from core.sensitive_word.rules import validate_custom_rule

    old = db_manager.get_sensitive_rule(rule_id)
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(400, "未提供任何更新字段")
    if not old:
        # 内置规则：允许以同名自定义记录覆盖（用于停用/调整内置规则）
        builtin = next((r for r in BUILTIN_RULES if r.rule_id == rule_id), None)
        if builtin is None:
            raise HTTPException(404, "规则不存在")
        if "pattern" in fields and fields["pattern"] is not None:
            err = validate_custom_rule(
                fields.get("kind", builtin.kind),
                fields["pattern"],
                fields.get("triggers"),
            )
            if err:
                raise HTTPException(400, err)
        if db_manager.add_sensitive_rule(
            rule_id,
            fields.get("category", builtin.category),
            fields.get("label", builtin.label),
            fields.get("kind", builtin.kind),
            fields.get("pattern", builtin.keyword or builtin.pattern or ""),
            triggers=fields.get("triggers") if "triggers" in fields else (",".join(builtin.triggers) if builtin.triggers else None),
            enabled=bool(fields.get("enabled", True)),
        ) is None:
            raise HTTPException(409, f"规则「{rule_id}」已存在")
        updated = db_manager.get_sensitive_rule(rule_id)
    else:
        kind = fields.get("kind", old["kind"])
        pattern = fields.get("pattern", old.get("pattern") or old.get("keyword") or "")
        err = validate_custom_rule(kind, pattern, fields.get("triggers") if "triggers" in fields else old.get("triggers"))
        if err:
            raise HTTPException(400, err)
        if not db_manager.update_sensitive_rule(rule_id, **fields):
            raise HTTPException(404, "规则不存在")
        updated = db_manager.get_sensitive_rule(rule_id)
    audit(request, user, "update", "sensitive_rule", rule_id, detail={"old": old, "new": updated})
    _reload_sensitive_rules()
    return {"ok": True, "item": updated}


@router.delete("/api/sensitive/rules/{rule_id}")
def delete_sensitive_rule(rule_id: str, request: Request, user=Depends(require("settings.manage"))):
    """删除自定义规则；若为内置规则覆盖记录则回退为内置规则。"""
    _require_handoff_manage(user)
    old = db_manager.get_sensitive_rule(rule_id)
    if not old:
        raise HTTPException(404, "规则不存在")
    if not db_manager.delete_sensitive_rule(rule_id):
        raise HTTPException(404, "规则不存在")
    audit(request, user, "delete", "sensitive_rule", rule_id, detail={"rule_id": rule_id})
    _reload_sensitive_rules()
    return {"ok": True}


@router.post("/api/sensitive/rules/import")
def import_sensitive_rules(body: SensitiveRuleImportBody, request: Request, user=Depends(require("settings.manage"))):
    """批量导入：每行「关键词，可选 ||分类||标签」；重复/非法行跳过。"""
    _require_handoff_manage(user)
    from core.sensitive_word.rules import validate_custom_rule

    lines = [ln.strip() for ln in body.text.splitlines() if ln.strip()]
    if not lines:
        raise HTTPException(400, "未解析到有效规则")
    if len(lines) > SENSITIVE_IMPORT_LIMIT:
        raise HTTPException(400, f"单次最多导入 {SENSITIVE_IMPORT_LIMIT} 条规则（当前 {len(lines)} 条）")
    existing = {row["rule_id"] for row in (db_manager.get_all_sensitive_rules() or [])}
    added, skipped = 0, 0
    seen = set()
    for line in lines:
        parts = [p.strip() for p in line.split("||")]
        keyword = parts[0]
        category = parts[1] if len(parts) > 1 and parts[1] else "contact"
        label = parts[2] if len(parts) > 2 and parts[2] else keyword
        slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", keyword)[:48].strip("_")
        rule_id = f"c_{slug}" if slug else f"c_{added + 1}"
        if not keyword or len(keyword) > SENSITIVE_RULE_MAX_LEN:
            skipped += 1
            continue
        if rule_id in existing or rule_id in seen:
            skipped += 1
            continue
        if validate_custom_rule("keyword", keyword, None):
            skipped += 1
            continue
        if db_manager.add_sensitive_rule(rule_id, category, label, "keyword", keyword, enabled=True) is None:
            skipped += 1
            continue
        added += 1
        seen.add(rule_id)
    audit(request, user, "import", "sensitive_rule", detail={"added": added, "skipped": skipped})
    if added:
        _reload_sensitive_rules()
    return {"ok": True, "added": added, "skipped": skipped, "items": _sensitive_rules_overview()["items"]}


@router.post("/api/sensitive/rules/test")
def test_sensitive_rules(body: SensitiveRuleTestBody, request: Request, user=Depends(require("settings.manage"))):
    """在线评测：返回每条文本的命中/未命中明细（用于评估误报率/漏报率）。"""
    from core.sensitive_word.detector import DIRECTION_OUTBOUND, hits_to_dicts
    from core.sensitive_word.service import sensitive_word_service

    results = []
    for text in body.texts:
        hits = sensitive_word_service.check_outbound(text)
        results.append({
            "text": text,
            "hit": bool(hits),
            "hits": hits_to_dicts(hits),
        })
    hit_count = sum(1 for r in results if r["hit"])
    return {
        "ok": True,
        "total": len(results),
        "hit": hit_count,
        "miss": len(results) - hit_count,
        "results": results,
    }


def _reload_sensitive_rules():
    """敏感词规则变更后热刷新检测器（含 DB 自定义规则）。"""
    try:
        from core.sensitive_word.service import sensitive_word_service
        sensitive_word_service.reload_rules()
    except Exception:
        pass
