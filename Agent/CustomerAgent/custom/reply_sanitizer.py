"""Normalize model text before it is sent to a marketplace buyer."""
from __future__ import annotations

import re


_MARKDOWN_PATTERNS = (
    (re.compile(r"```[^\n]*\n?(.*?)```", re.DOTALL), r"\1"),
    (re.compile(r"!\[([^\]]*)\]\([^)]*\)"), r"\1"),
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),
    (re.compile(r"(\*\*|__)(.*?)\1"), r"\2"),
    (re.compile(r"(?<!\w)[*_~`]+|[*_~`]+(?!\w)"), ""),
    (re.compile(r"(?m)^\s*(?:[-+•]\s+|\d+[.)、]\s+)"), ""),
    (re.compile(r"(?m)^\s*>\s?"), ""),
)


def sanitize_customer_reply(text: str) -> str:
    """Remove Markdown-only decorations while retaining customer-facing wording."""
    cleaned = str(text or "")
    for pattern, replacement in _MARKDOWN_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\s*\n\s*", "", cleaned)
    return cleaned.strip()
