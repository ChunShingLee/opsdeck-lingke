"""敏感词检测器（检测层）：纯函数实现，不依赖 DB / 消息系统。

与处置层解耦：本模块只回答"文本里有没有命中、命中哪些规则"，
不负责转人工、不发消息、不写库。处置由 core/sensitive_word/service.py 完成。

匹配顺序（对应"正则 + 语义"双重匹配）：
1. ``regex`` 结构化正则（手机号 / QQ 号 / 微信号强格式），在保留分隔符的归一化文本上匹配；
2. ``keyword`` 精确短语（含同音/近形变体），在"去分隔符"归一化文本上做子串匹配；
3. ``contextual`` 语义共现：核心词与触发词在 30 字符窗口内同时出现才算命中，
   用于区分"可以用微信支付吗"（正常）与"你有微信吗"（诱导加联系方式）。

PASSLIST 放行：命中片段若落在"微信支付 / 支付宝"等正常短语内则忽略。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from .rules import (
    BUILTIN_RULES,
    KIND_CONTEXTUAL,
    KIND_KEYWORD,
    KIND_REGEX,
    PASSLIST,
    SensitiveRule,
    generate_variants,
    normalize_keyword_text,
    normalize_regex_text,
)

DIRECTION_OUTBOUND = "outbound"  # AI 回复（发送前拦截）
DIRECTION_INBOUND = "inbound"    # 买家入站消息（识别记录）

# 语义共现触发词窗口（归一化后字符数）
CONTEXT_WINDOW = 30


@dataclass(frozen=True)
class SensitiveHit:
    """一次检测命中：命中规则 + 原文命中片段 + 命中的变体。"""

    rule: SensitiveRule
    matched_text: str
    variant: Optional[str] = None

    @property
    def rule_id(self) -> str:
        return self.rule.rule_id

    @property
    def category(self) -> str:
        return self.rule.category

    @property
    def label(self) -> str:
        return self.rule.label

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule.rule_id,
            "category": self.rule.category,
            "label": self.rule.label,
            "kind": self.rule.kind,
            "matched_text": self.matched_text,
            "variant": self.variant,
        }


class SensitiveWordDetector:
    """预编译规则集的检测器；detect() 为无副作用纯函数。"""

    def __init__(self, rules: Optional[Sequence[SensitiveRule]] = None):
        self._rules: Tuple[SensitiveRule, ...] = tuple(
            rules if rules is not None else BUILTIN_RULES
        )
        self._passlist: Tuple[str, ...] = tuple(
            normalize_keyword_text(p) for p in PASSLIST if p
        )
        self._compile()

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    def _compile(self) -> None:
        self._regex_rules: List[Tuple[SensitiveRule, "re.Pattern"]] = []
        self._keyword_rules: List[Tuple[SensitiveRule, Tuple[str, ...]]] = []
        self._contextual_rules: List[
            Tuple[SensitiveRule, Tuple[str, ...], Tuple[str, ...]]
        ] = []
        for rule in self._rules:
            if not rule.enabled:
                continue
            if rule.kind == KIND_REGEX and rule.pattern:
                try:
                    self._regex_rules.append((rule, re.compile(rule.pattern)))
                except re.error:
                    # 非法正则跳过（自定义规则已做校验，内置规则保证合法）
                    continue
            elif rule.kind == KIND_KEYWORD and rule.keyword:
                variants = tuple(
                    normalize_keyword_text(v) for v in generate_variants(rule.keyword)
                )
                self._keyword_rules.append((rule, variants))
            elif rule.kind == KIND_CONTEXTUAL and rule.keyword:
                kw_variants = tuple(
                    normalize_keyword_text(v) for v in generate_variants(rule.keyword)
                )
                trigger_variants = tuple(
                    normalize_keyword_text(t) for t in rule.triggers if t
                )
                if trigger_variants:
                    self._contextual_rules.append((rule, kw_variants, trigger_variants))

    def add_rules(self, rules: Sequence[SensitiveRule]) -> None:
        """追加规则并重新编译（用于合并 DB 自定义规则）。"""
        self._rules = self._rules + tuple(rules)
        self._compile()

    @property
    def rules(self) -> Tuple[SensitiveRule, ...]:
        return self._rules

    # ------------------------------------------------------------------
    # 检测
    # ------------------------------------------------------------------
    def detect(
        self, text: str, direction: str = DIRECTION_OUTBOUND
    ) -> List[SensitiveHit]:
        """检测文本，返回命中列表（已去重）。direction 仅用于语义标注，不影响匹配逻辑。"""
        if not text or not isinstance(text, str):
            return []
        norm_text = normalize_keyword_text(text)
        regex_text = normalize_regex_text(text)
        hits: List[SensitiveHit] = []
        seen = set()

        # 1) 结构化正则（强格式信息，如手机号/QQ号/微信号）
        for rule, pattern in self._regex_rules:
            for m in pattern.finditer(regex_text):
                matched = m.group(0)
                if not matched:
                    continue
                key = (rule.rule_id, matched)
                if key in seen:
                    continue
                seen.add(key)
                hits.append(SensitiveHit(rule=rule, matched_text=matched, variant=matched))

        # 2) 关键词精确短语（含变体）
        for rule, variants in self._keyword_rules:
            for variant in variants:
                if not variant or variant not in norm_text:
                    continue
                if self._passlist_blocks(variant, norm_text):
                    continue
                key = (rule.rule_id, variant)
                if key not in seen:
                    seen.add(key)
                    hits.append(SensitiveHit(rule=rule, matched_text=variant, variant=variant))
                break  # 每条规则只取首个命中的变体

        # 3) 语义共现（核心词 + 触发词窗口）
        for rule, kw_variants, trigger_variants in self._contextual_rules:
            kw_variant = self._find_contextual_hit(kw_variants, trigger_variants, norm_text)
            if kw_variant is None:
                continue
            key = (rule.rule_id, kw_variant)
            if key not in seen:
                seen.add(key)
                hits.append(SensitiveHit(rule=rule, matched_text=kw_variant, variant=kw_variant))

        return hits

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    def _passlist_blocks(self, variant: str, norm_text: str) -> bool:
        """命中变体若落在放行短语内（如"微信"落在"微信支付"里）则放行。"""
        for phrase in self._passlist:
            if phrase and variant and variant in phrase and phrase in norm_text:
                return True
        return False

    def _find_contextual_hit(
        self,
        kw_variants: Tuple[str, ...],
        trigger_variants: Tuple[str, ...],
        norm_text: str,
    ) -> Optional[str]:
        """找第一个满足"核心词出现 + 窗口内有触发词"的核心词变体。"""
        for kw in kw_variants:
            if not kw:
                continue
            start = 0
            while True:
                idx = norm_text.find(kw, start)
                if idx < 0:
                    break
                if not self._passlist_blocks(kw, norm_text):
                    if self._trigger_in_window(kw, idx, trigger_variants, norm_text):
                        return kw
                start = idx + len(kw)
        return None

    def _trigger_in_window(
        self,
        kw: str,
        kw_index: int,
        trigger_variants: Tuple[str, ...],
        norm_text: str,
    ) -> bool:
        left = max(0, kw_index - CONTEXT_WINDOW)
        right = min(len(norm_text), kw_index + len(kw) + CONTEXT_WINDOW)
        window = norm_text[left:right]
        for trigger in trigger_variants:
            if trigger and trigger in window:
                return True
        return False


def hits_to_dicts(hits: Sequence[SensitiveHit]) -> List[dict]:
    """命中列表转可 JSON 序列化的 dict 列表（供审计日志使用）。"""
    return [h.to_dict() for h in hits]
