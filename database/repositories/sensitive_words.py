"""敏感词/违规拦截自定义规则持久化。

内置规则以代码形式存在于 core/sensitive_word/rules.py（builtin=True 不落库）；
本仓库只管理管理员追加/停用的自定义规则。
"""

from __future__ import annotations

from database.repositories.common import *


def _row_to_rule(row) -> Dict[str, Any]:
    """数据库行 -> 可序列化 dict。"""
    return {
        "id": row.id,
        "rule_id": row.rule_id,
        "category": row.category,
        "label": row.label,
        "kind": row.kind,
        "pattern": row.pattern,
        "triggers": row.triggers,
        "enabled": bool(row.enabled),
        "builtin": bool(row.builtin),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


class SensitiveWordRepositoryMixin:
    def add_sensitive_rule(
        self,
        rule_id: str,
        category: str,
        label: str,
        kind: str,
        pattern: str,
        triggers: Optional[str] = None,
        enabled: bool = True,
    ) -> Optional[int]:
        """写入自定义规则；rule_id 冲突时返回 None。"""
        with self.session_scope() as session:
            existing = session.query(SensitiveWordRule).filter(
                SensitiveWordRule.rule_id == rule_id
            ).first()
            if existing:
                self.logger.warning(f"敏感词规则 {rule_id} 已存在")
                return None
            row = SensitiveWordRule(
                rule_id=rule_id,
                category=category,
                label=label,
                kind=kind,
                pattern=pattern,
                triggers=triggers,
                enabled=enabled,
                builtin=False,
            )
            session.add(row)
            session.flush()
            return row.id

    def get_sensitive_rule(self, rule_id: str) -> Optional[Dict[str, Any]]:
        with self.session_scope() as session:
            row = session.query(SensitiveWordRule).filter(
                SensitiveWordRule.rule_id == rule_id
            ).first()
            if not row:
                return None
            return _row_to_rule(row)

    def get_all_sensitive_rules(self) -> List[Dict[str, Any]]:
        with self.session_scope() as session:
            rows = (
                session.query(SensitiveWordRule)
                .order_by(SensitiveWordRule.id.asc())
                .all()
            )
            return [_row_to_rule(r) for r in rows]

    def get_enabled_custom_sensitive_rules(self) -> List[Any]:
        """返回启用的自定义规则（SensitiveRule 对象），供检测器热刷新。"""
        from core.sensitive_word.rules import SensitiveRule

        with self.session_scope() as session:
            rows = (
                session.query(SensitiveWordRule)
                .filter(SensitiveWordRule.enabled == True)  # noqa: E712
                .order_by(SensitiveWordRule.id.asc())
                .all()
            )
            rules = []
            for row in rows:
                if row.kind == "contextual":
                    rule = SensitiveRule(
                        rule_id=row.rule_id,
                        category=row.category,
                        label=row.label,
                        kind=row.kind,
                        keyword=row.pattern,
                        triggers=tuple(
                            p.strip() for p in (row.triggers or "").split(",") if p.strip()
                        ),
                        enabled=True,
                        builtin=False,
                    )
                else:
                    rule = SensitiveRule(
                        rule_id=row.rule_id,
                        category=row.category,
                        label=row.label,
                        kind=row.kind,
                        keyword=row.pattern if row.kind == "keyword" else None,
                        pattern=row.pattern if row.kind == "regex" else None,
                        enabled=True,
                        builtin=False,
                    )
                rules.append(rule)
            return rules

    def update_sensitive_rule(self, rule_id: str, **fields) -> bool:
        """按字段更新；返回是否存在该规则。"""
        allowed = {"category", "label", "kind", "pattern", "triggers", "enabled"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        with self.session_scope() as session:
            row = session.query(SensitiveWordRule).filter(
                SensitiveWordRule.rule_id == rule_id
            ).first()
            if not row:
                return False
            for key, value in updates.items():
                setattr(row, key, value)
            return True

    def delete_sensitive_rule(self, rule_id: str) -> bool:
        with self.session_scope() as session:
            row = session.query(SensitiveWordRule).filter(
                SensitiveWordRule.rule_id == rule_id
            ).first()
            if not row:
                return False
            session.delete(row)
            return True
