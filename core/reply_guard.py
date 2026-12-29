"""回复发送前守卫：剥离模型内部推理并兜底检测指令性措辞。

背景：模型偶尔会把「内部思考/系统指令」与「应输出给买家的话术」混写在同一条
回复里（例如 `<think>…</think>亲，这个表情我这边暂时看不清…`，或直接把
「请用温和口吻回复：'…'、不要沉默」这类指令原文发出）。这些内容绝不能发到买家端。

本模块是纯函数（无 DB / 无消息系统依赖），只回答：
1. 文本里有没有 `<think>…</think>`（含大小写/属性/未闭合变体）；
2. 剥离 think 后，还有没有残留的指令性措辞（"根据要求""应该…处理""请用…口吻"
   "不要沉默/报错/说模型故障""话术/内部指令"等）；
3. 剥离后的"干净文本"长什么样（供审计记录原始文本与剥离结果）。

由处置层（Message/handlers/ai_handler.py）决定：命中即拦截不发送、转人工并写审计。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Tuple

# ---------------------------------------------------------------------------
# 1) <think> 标签剥离（含 <THINK>、< think >、带属性、未闭合等变体）
# ---------------------------------------------------------------------------
_THINK_OPEN = re.compile(r"<\s*think\b[^>]*>", re.IGNORECASE)
_THINK_BLOCK = re.compile(r"<\s*think\b[^>]*>.*?</\s*think\s*>", re.DOTALL | re.IGNORECASE)


def strip_think_tags(text: str) -> str:
    """剥离成对的 <think>…</think>；若存在未闭合标签则从起始处剥离到结尾。"""
    cleaned = _THINK_BLOCK.sub("", text or "")
    if _THINK_OPEN.search(cleaned):
        cleaned = _THINK_OPEN.sub("", cleaned, count=1)  # 未闭合：去掉标签本身
        # 未闭合标签之后的内容都视为思考残留，一并剥离
        cleaned = re.sub(r"^.*?$", "", cleaned) if _THINK_OPEN.search(cleaned) else cleaned
    return cleaned.strip()


def has_think_tag(text: str) -> bool:
    """是否包含 think 标签（成对或未闭合）。"""
    return bool(_THINK_OPEN.search(text or ""))


# ---------------------------------------------------------------------------
# 2) 指令性措辞兜底检测（针对"模型把系统指令原文复述出来"的残留）
# ---------------------------------------------------------------------------
# 每条规则：短语名 + 正则。命中即视为"内部指令泄漏"，应当拦截。
_INSTRUCTION_PATTERNS: Tuple[Tuple[str, "re.Pattern"], ...] = (
    ("根据要求", re.compile(r"根据\s*要求")),
    ("按要求/按规则处理", re.compile(r"(?:按|按照)\s*(?:要求|指令|规定)\s*(?:处理|回复|来|办)")),
    # "无法识别表情/GIF 时要礼貌说明…" 这类"条件 → 指令"句式
    ("无法识别…时", re.compile(r"无法识别.{0,16}?(?:时要|时需要|时应|的时候要)")),
    # "请用温和、自然的客服口吻回复：'…'"
    ("请用…口吻回复", re.compile(r"(?:请\s*用|请\s*以|用|以).{0,14}(?:口吻|话术|语气)\s*(?:回复|说|回答)?")),
    # 指令动词 + 引号话术：回复："亲，…" / 说：'…'
    ("回复引号话术", re.compile(r'(?:回复|回答|说)\s*[：:]\s*[“"\'‘「『]')),
    ("请回复这句话", re.compile(r"请\s*(?:回复|发送|说)\s*(?:以下|这句话|这条|上面|这句)")),
    # 禁止性指令：不要沉默 / 不要报错 / 不要说模型故障
    ("禁止沉默/报错", re.compile(r"(?:不要|不得|请勿|切勿|不能|别)\s*(?:沉默|报错|出错)")),
    ("禁止提及模型/系统", re.compile(r"(?:不要|不得|请勿|切勿|不能|别)\s*(?:说|提|提到|告诉|告知).{0,10}(?:模型|系统|工具|AI)")),
    # "这里应该同样处理" 这类思考性措辞
    ("这里应该…处理", re.compile(r"(?:这里|此时|这种情况|此刻|这时|遇到这种情况|如果.{0,12}这种情况)\s*(?:应该|应当|需要)\s*(?:同样处理|处理|回复|按|按照|根据)")),
    ("应该回复/应该说", re.compile(r"(?:应该|应当)\s*(?:回复|回答|说|这样回复|这么回复)")),
    # 元指令词汇：直接暴露提示/话术/内部
    ("话术/内部指令", re.compile(r"话术|内部指令|内部规则|系统提示词|系统提示|Prompt\b", re.IGNORECASE)),
    ("示例参考", re.compile(r"(?:以上|下面|如上).{0,6}(?:示例|例子).{0,4}(?:参考|用于|供)")),
    ("模型内部思考", re.compile(r"根据内部|内部思考|推理过程|思考过程|思考如下")),
)


@dataclass(frozen=True)
class ReplyGuardResult:
    """一次守卫检测的结果。blocked=True 表示必须拦截该条回复。"""

    original: str
    stripped: str                        # 剥离 think 标签后的文本
    blocked: bool
    matched_phrases: Tuple[str, ...]     # 命中的指令措辞短语名
    has_think_tag: bool = False

    @property
    def reason(self) -> str:
        if self.has_think_tag:
            return "think_tag"
        if self.matched_phrases:
            return "instruction_phrase"
        return ""

    def to_audit_dict(self) -> dict:
        return {
            "has_think_tag": self.has_think_tag,
            "matched_phrases": list(self.matched_phrases),
            "reason": self.reason,
            "original_text": self.original,
            "stripped_text": self.stripped,
        }


def detect_internal_text(text: str) -> ReplyGuardResult:
    """检测回复中的内部推理/指令泄漏；返回命中结果（纯函数，无副作用）。"""
    original = str(text or "")
    if not original.strip():
        return ReplyGuardResult(
            original=original, stripped="", blocked=False, matched_phrases=()
        )

    has_think = has_think_tag(original)
    stripped = strip_think_tags(original)

    # 指令性措辞在原文（含 think 内部）上检测：命中即为"把内部指令复述出来"。
    matched: list[str] = []
    for phrase, pattern in _INSTRUCTION_PATTERNS:
        if pattern.search(original):
            matched.append(phrase)

    blocked = has_think or bool(matched)
    return ReplyGuardResult(
        original=original,
        stripped=stripped,
        blocked=blocked,
        matched_phrases=tuple(dict.fromkeys(matched)),
        has_think_tag=has_think,
    )


def guard_reply(text: str) -> ReplyGuardResult:
    """兼容命名：发送前守卫的入口（同 detect_internal_text）。"""
    return detect_internal_text(text)


__all__ = [
    "ReplyGuardResult",
    "detect_internal_text",
    "guard_reply",
    "has_think_tag",
    "strip_think_tags",
]
