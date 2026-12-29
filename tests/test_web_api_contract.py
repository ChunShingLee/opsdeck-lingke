"""Web 前端 ↔ FastAPI 后端的契约测试。

取代原 ``tests/test_client_parity.py``（1200 行、23 个用例，靠 grep 三端源码字符串
断言「功能一致」）。原做法有两个致命问题：

1. **抓不到真实缺陷**。断言的是 UI 文案和字段名出现在源码里，而不是接口真的存在。
   前端调一个后端根本没注册的路径，那套测试照样全绿。
2. **被任何重构打挂**。``web/app.js`` 拆成 ``web/js/*.js`` 之后，22 个用例集体
   ``FileNotFoundError``，而且长期无人发现（``pytest`` 当时都不在依赖里）。

本文件改为两条**机械可验证**的契约：

* 前端调用的每个 ``/api`` 路径，后端都真实注册了能匹配的路由（读 ``app.routes``，
  不是 grep 源码）。
* 前端每个导航目标，都在前端路由表 ``ROUTES`` 里真实注册 —— 这条正是为了防止
  「作战室点『售后工作台』静默跳回作战室」那类 ``data-arg`` 与路由名漂移。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple

from server.app import app


ROOT = Path(__file__).resolve().parents[1]
WEB_JS = ROOT / "web" / "js"

#: 变量段占位符：既代表前端拼进来的表达式，也代表后端的 ``{path_param}``
WILDCARD = "{}"

_API_CALL = re.compile(r"\bapi(?:Post|Patch|Put|Del)?\(")
#: 形如 ``(cond ? 'enable' : 'disable')`` —— 两个分支都是字面量，可以精确展开
_LITERAL_TERNARY = re.compile(r"^\([^?]*\?\s*'([^']*)'\s*:\s*'([^']*)'\s*\)$")


def _js_sources() -> List[Tuple[str, str]]:
    files = sorted(WEB_JS.glob("*.js"))
    assert files, f"未找到前端脚本：{WEB_JS}"
    return [(f.name, f.read_text(encoding="utf-8")) for f in files]


def _first_argument(src: str, open_paren: int) -> str:
    """截取调用的第一个实参原文；``open_paren`` 指向 ``(`` 的下标。

    需要真正跟踪括号与引号深度，否则 ``el.getAttribute('data-arg')`` 里的内层字符串
    会被误当成路径字面量。
    """
    depth = 0
    quote: Optional[str] = None
    start = open_paren + 1
    i = open_paren
    while i < len(src):
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return src[start:i]
        elif ch == "," and depth == 1:
            return src[start:i]
        i += 1
    return ""


def _expand(expr: str) -> List[str]:
    """把实参表达式展开成一组路径模板，变量段记为 ``{}``。

    ``'/agent/memories/'+mid+'/'+(t.checked?'enable':'disable')`` 会展开成
    ``/agent/memories/{}/enable`` 和 ``/agent/memories/{}/disable`` 两条。
    """
    segments: List[List[str]] = []
    i, n = 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch.isspace() or ch == "+":
            i += 1
            continue
        if ch in "\"'":
            quote, j, buf = ch, i + 1, []
            while j < n and expr[j] != quote:
                if expr[j] == "\\":
                    buf.append(expr[j + 1])
                    j += 2
                    continue
                buf.append(expr[j])
                j += 1
            segments.append(["".join(buf)])
            i = j + 1
            continue
        # 非字面量：吃到下一个顶层 '+'
        depth, quote, j = 0, None, i
        while j < n:
            c = expr[j]
            if quote:
                if c == "\\":
                    j += 2
                    continue
                if c == quote:
                    quote = None
            elif c in "\"'`":
                quote = c
            elif c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif c == "+" and depth == 0:
                break
            j += 1
        matched = _LITERAL_TERNARY.match(expr[i:j].strip())
        segments.append([matched.group(1), matched.group(2)] if matched else [WILDCARD])
        i = j

    templates = [""]
    for options in segments:
        templates = [prefix + option for prefix in templates for option in options]
    return templates


def _normalise(raw: str) -> Optional[str]:
    """规整成可比对的路径，查询串一律丢弃。

    查询串有两种形态：显式 ``?limit=30``，以及紧跟在非 ``/`` 字符后的变量段
    —— 后者是 ``+scopeQ(...)`` / ``+qs`` 这类拼接，例如 ``/dashboard'+scopeQ('days=7')``。
    """
    cut = raw.find("?")
    if cut != -1:
        raw = raw[:cut]
    search = 0
    while True:
        idx = raw.find(WILDCARD, search)
        if idx == -1:
            break
        if idx > 0 and raw[idx - 1] == "/":
            search = idx + len(WILDCARD)  # 真正的路径参数
            continue
        raw = raw[:idx]  # 变量段直接贴在字面量后 → 查询串拼接，从此截断
        break
    raw = raw.rstrip("&")
    if not raw.startswith("/"):
        return None
    if len(raw) > 1:
        raw = raw.rstrip("/")
    return raw or "/"


def _frontend_calls() -> List[Tuple[str, str]]:
    """返回 ``(路径模板, 来源文件)``，已去重。"""
    found: Set[Tuple[str, str]] = set()
    for name, src in _js_sources():
        for match in _API_CALL.finditer(src):
            argument = _first_argument(src, match.end() - 1)
            for template in _expand(argument):
                path = _normalise(template)
                if path:
                    found.add((path, name))
    return sorted(found)


def _backend_routes() -> Set[str]:
    routes = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/") or path == "/api":
            routes.add(re.sub(r"\{[^}]+\}", WILDCARD, path[len("/api") :]) or "/")
    return routes


def _matches(frontend: str, backend: str) -> bool:
    left = frontend.strip("/").split("/")
    right = backend.strip("/").split("/")
    if len(left) != len(right):
        return False
    return all(a == b or WILDCARD in (a, b) for a, b in zip(left, right))


def _route_table() -> Set[str]:
    """前端路由表里注册的视图名（``ROUTES.warroom={...}``）。"""
    names: Set[str] = set()
    for _, src in _js_sources():
        names.update(re.findall(r"\bROUTES\.([A-Za-z0-9_]+)\s*=", src))
    return names


def _navigation_targets() -> List[Tuple[str, str]]:
    """所有会喂给 ``go()`` 的视图名，返回 ``(视图名, 来源)``。

    覆盖两条路径：侧栏 ``NAVDEF`` 的 ``id``，以及模板里静态写死的
    ``data-act="goto" data-arg="..."``。
    """
    targets: Set[Tuple[str, str]] = set()
    for name, src in _js_sources():
        for view in re.findall(r'data-act="(?:nav|goto)"\s+data-arg="([A-Za-z0-9_-]+)"', src):
            targets.add((view, name))
        navdef = re.search(r"\bNAVDEF\s*=\s*\[(.*?)\n\]", src, re.S)
        if navdef:
            for view in re.findall(r"\{\s*id:\s*'([A-Za-z0-9_-]+)'", navdef.group(1)):
                targets.add((view, f"{name}:NAVDEF"))
    return sorted(targets)


class WebBackendAPIContractTests(unittest.TestCase):
    """前端调的每个接口，后端都得真的有。"""

    def test_extractor_understands_the_call_shapes_actually_used(self):
        """先自证提取器可信 —— 否则契约测试可能因为解析不出路径而假绿。"""
        cases = {
            "'/dashboard'+scopeQ('days=7')": ["/dashboard"],
            "'/agent/memories?limit=100'": ["/agent/memories"],
            "'/conversations/thread'+qs+'&limit=500'": ["/conversations/thread"],
            "'/conversations/thread?shop_id='+encodeURIComponent(t.shop_id)": [
                "/conversations/thread"
            ],
            "'/accounts/'+el.getAttribute('data-arg')+'/verify'": ["/accounts/{}/verify"],
            "'/agent/skills/'+id+'/'+(t.checked?'enable':'disable')": [
                "/agent/skills/{}/enable",
                "/agent/skills/{}/disable",
            ],
            "'/knowledge/'+encodeURIComponent(id)": ["/knowledge/{}"],
        }
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                got = [p for p in (_normalise(t) for t in _expand(expression)) if p]
                self.assertEqual(sorted(expected), sorted(got))

    def test_frontend_calls_are_actually_discovered(self):
        """守住提取器本身：前端确实在调接口，别因为正则失配而空跑通过。"""
        calls = _frontend_calls()
        self.assertGreater(len(calls), 40, "提取到的前端 API 调用过少，提取器可能已失效")
        paths = {path for path, _ in calls}
        for essential in ("/dashboard", "/conversations/reply", "/runtime", "/alerts"):
            self.assertIn(essential, paths)

    def test_every_frontend_call_hits_a_registered_backend_route(self):
        backend = _backend_routes()
        self.assertGreater(len(backend), 80, "后端路由表为空或过少，导入可能出错")
        unmatched = [
            (path, source)
            for path, source in _frontend_calls()
            if not any(_matches(path, route) for route in backend)
        ]
        self.assertEqual(
            [],
            unmatched,
            "前端调用了后端未注册的接口（格式：路径 ← 来源文件）：\n"
            + "\n".join(f"  {path}  ←  {source}" for path, source in unmatched),
        )


class WebNavigationContractTests(unittest.TestCase):
    """导航目标必须落在真实注册的路由上。

    历史缺陷：作战室主 CTA 写的是 ``data-arg="aftersales"``，而路由表注册的是
    ``ROUTES.aftersale``。``go()`` 找不到就静默回落作战室 —— 点「售后工作台」原地不动。
    """

    def test_route_table_is_discovered(self):
        routes = _route_table()
        self.assertGreater(len(routes), 8, "未解析到前端路由表，正则可能已失效")
        self.assertIn("warroom", routes)

    def test_every_navigation_target_resolves_to_a_registered_route(self):
        routes = _route_table()
        broken = [(view, source) for view, source in _navigation_targets() if view not in routes]
        self.assertEqual(
            [],
            broken,
            "导航目标在路由表中不存在，点击会静默回落到作战室：\n"
            + "\n".join(f"  {view}  ←  {source}" for view, source in broken)
            + f"\n已注册路由：{sorted(routes)}",
        )


if __name__ == "__main__":
    unittest.main()
