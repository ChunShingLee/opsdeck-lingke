"""
拼多多账号异步登录认证
macOS / Linux / Windows 通用：Playwright 路径与浏览器启动参数已做跨平台适配。
"""
import os
# 必须在导入 playwright 之前设置浏览器路径
from pathlib import Path
from utils.path_utils import get_app_dir
from utils.logger_loguru import get_logger
from utils.playwright_env import chromium_launch_args, resolve_playwright_browsers_path

# 设置 Playwright 浏览器路径（优先项目 .browsers，否则系统缓存目录）
app_dir = get_app_dir()
browsers_path = resolve_playwright_browsers_path(app_dir)
logger_temp = get_logger("Pdd_login_init")
logger_temp.info(f"Playwright 浏览器路径: {browsers_path}")

from http import cookies
import requests
import json
import hashlib
import asyncio
from typing import Optional, Dict, Any, Tuple
import sys
from database import db_manager
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError
from Channel.pinduoduo.utils.API.get_shop_info import GetShopInfo
from Channel.pinduoduo.utils.API.get_user_info import GetUserInfo


class PDDLoginError(Exception):
    """拼多多登录失败（携带可直接展示给用户的中文原因）。

    上层（FastAPI 端点）应捕获此异常并以 502 返回 str(exc)，
    而不是笼统的 401「登录失败」——401 仅用于运营台会话失效。
    """


def _friendly_login_error(e: Exception) -> str:
    """把 Playwright / 网络原始异常归因为用户可读的中文提示。"""
    msg = str(e) or type(e).__name__
    if "Executable doesn't exist" in msg or "playwright install" in msg:
        return "Playwright 浏览器未安装或版本不匹配；请在项目目录执行 .venv/bin/python scripts/install_playwright.py 后重试"
    if isinstance(e, PlaywrightTimeoutError) or "Timeout" in msg or "timeout" in msg:
        return "登录等待超时（120 秒）：请在弹出的浏览器窗口中完成验证码/滑块后重试"
    if "net::ERR_" in msg or "NS_ERROR" in msg or "Connection refused" in msg or "getaddrinfo" in msg:
        return "无法连接拼多多商家后台，请检查本机网络后重试"
    if "Target page, context or browser has been closed" in msg:
        return "浏览器窗口被提前关闭，请重新发起登录"
    return f"浏览器登录过程异常：{msg[:200]}"


class PDDLogin():
    def __init__(self,name,password):
        self.logger = get_logger("Pdd_login")
        self.channel_name = "pinduoduo"  # 渠道名称固定为"pinduoduo"
        self.base_url = "https://mms.pinduoduo.com/login"
        self.name = name
        self.password = password

    def _user_data_dir(self) -> str:
        path = app_dir / "user_data" / self.name
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    async def login(self, headless=False):
        """使用账号密码登录

        Args:
            headless: 是否使用无头模式（自动回退时使用 True，避免弹出浏览器窗口）

        """
        playwright = None
        context = None
        try:
            # 启动Playwright
            playwright = await async_playwright().start()

            # 创建独立的用户数据目录，避免多实例冲突
            user_data_dir = self._user_data_dir()
            self.logger.debug("使用账号专属浏览器数据目录")

            # 使用持久化上下文，自动处理用户数据目录
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir,
                headless=headless,
                args=chromium_launch_args(),
                locale="zh-CN",
            )
            
            page = await context.new_page()
            
            # 访问登录页面
            await page.goto(self.base_url, wait_until="domcontentloaded")
            
            # 点击账号密码登录（选择器兼容旧版 class 与文案）
            login_tab = page.locator("text=账号登录").first
            if await login_tab.count() > 0:
                await login_tab.click()
            else:
                await page.click("div.Common_item__3diIn:has-text('账号登录')")
            
            # 等待页面加载
            await page.wait_for_selector("input[type='text']")
            
            # 输入店铺名
            await page.fill("input[type='text']", self.name)
            
            # 输入密码
            await page.fill("input[type='password']", self.password)
            
            # 点击登录按钮
            await page.click("button:has-text('登录')")
            
            # 等待页面 title等于 拼多多 商家后台，首页或者订单查询
            # macOS 上验证码/滑块更常见：超时拉长，便于人工完成
            await page.wait_for_function(
                "() => ['拼多多 商家后台', '首页', '订单查询'].includes(document.title) || location.href.includes('/home')",
                timeout=120000,
            )
            
            # 获取cookies并转换为字典格式
            cookies_list = await context.cookies()
            # 将playwright格式的cookies列表转换为字典格式，使用安全的get方法
            cookies_dict = {cookie.get('name', ''): cookie.get('value', '') for cookie in cookies_list if cookie.get('name')}
            cookies_json = json.dumps(cookies_dict)
            return cookies_json
            
        except Exception as e:
            self.logger.error(f"登录失败: {str(e)}")
            raise PDDLoginError(_friendly_login_error(e)) from e
        finally:
            if context:
                try:
                    await context.close()
                except Exception:
                    pass
            if playwright:
                try:
                    await playwright.stop()
                except Exception:
                    pass
        
    async def refresh_cookies(self):
        """重新获取cookies，使用已保存的用户数据，无需再次登录

        Returns:
            str: cookies的JSON字符串，如果失败返回False
        """
        playwright = None
        context = None
        try:
            # 启动Playwright
            playwright = await async_playwright().start()

            # 使用相同的用户数据目录（与login保持一致）
            user_data_dir = self._user_data_dir()
            self.logger.debug("使用账号专属浏览器数据目录刷新 Cookie")

            # 检查用户数据目录是否存在
            if not os.path.exists(user_data_dir):
                self.logger.error("账号浏览器数据目录不存在，请先登录")
                return False

            # 使用持久化上下文，自动加载用户数据
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir,
                headless=True,  # 刷新cookies时可以使用无头模式
                args=chromium_launch_args(),
                locale="zh-CN",
            )

            page = await context.new_page()

            # 访问拼多多商家后台首页，验证登录状态
            await page.goto("https://mms.pinduoduo.com/home/")

            # 等待页面加载，检查是否需要重新登录
            try:
                # 如果页面跳转到登录页面，说明登录状态已失效
                await page.wait_for_url("**/login**", timeout=5000)
                self.logger.warning("登录状态已失效，需要重新登录")
                return False
            except (asyncio.TimeoutError, PlaywrightTimeoutError):
                # 没有跳转到登录页面，说明登录状态有效
                pass

            # 获取最新的cookies
            cookies_list = await context.cookies()
            cookies_dict = {cookie.get('name', ''): cookie.get('value', '') for cookie in cookies_list if cookie.get('name')}
            cookies_json = json.dumps(cookies_dict)

            self.logger.info("成功刷新账号 Cookie")
            return cookies_json

        except Exception as e:
            self.logger.error(f"刷新cookies失败: {str(e)}")
            return False
        finally:
            if context:
                await context.close()
            if playwright:
                try:
                    await playwright.stop()
                except Exception:
                    pass

    def Set_user_info(self,cookies_json):
        user_info = GetUserInfo(cookies_json)
        result = user_info.get_user_info()
        if result is False:
            self.logger.error("获取用户信息失败")
            return None, None, None
        user_id, user_name, mall_id = result
        return user_id, user_name, mall_id

    def Set_shop_info(self,cookies_json):
        shop_info = GetShopInfo(cookies_json)
        result = shop_info.get_shop_info()
        if result is False:
            self.logger.error("获取店铺信息失败")
            return None, None, None
        shop_id, shop_name, mallLogo = result
        return shop_id, shop_name, mallLogo
    
async def capture_merchant_api_response(
    profile_name: str,
    endpoint_path: str,
    referer_path: str,
    *,
    request_payload: Optional[Dict[str, Any]] = None,
    timeout_ms: int = 45000,
) -> Dict[str, Any]:
    """Capture one read-only API response generated by the authenticated merchant page.

    The platform page creates any dynamic anti-abuse headers itself. The raw response is
    returned only to the in-process normalizer and must never be logged or persisted.
    """
    if not profile_name or not endpoint_path.startswith("/") or not referer_path.startswith("/"):
        raise ValueError("浏览器只读请求参数无效")

    playwright = None
    context = None
    try:
        playwright = await async_playwright().start()
        user_data_dir = app_dir / "user_data" / profile_name
        if not user_data_dir.exists():
            raise RuntimeError("账号浏览器会话不存在，请先重新验证登录")
        context = await playwright.chromium.launch_persistent_context(
            str(user_data_dir),
            headless=True,
            args=chromium_launch_args(),
            locale="zh-CN",
        )
        page = context.pages[0] if context.pages else await context.new_page()
        target = f"https://mms.pinduoduo.com{referer_path}"

        # Let the merchant SPA create the request, current schema and dynamic
        # risk-control headers. Merge only controlled pagination/filter overrides into
        # the page's own JSON body. Replacing the whole body would reintroduce stale
        # fields when PDD changes the merchant API contract.
        if request_payload is not None:
            async def replace_read_only_body(route):
                request = route.request
                if endpoint_path in request.url and request.method.upper() == "POST":
                    try:
                        page_payload = request.post_data_json
                    except Exception:
                        page_payload = None
                    merged_payload = dict(page_payload) if isinstance(page_payload, dict) else {}
                    merged_payload.update(request_payload)
                    merged_text = json.dumps(merged_payload, ensure_ascii=False, separators=(",", ":"))
                    await route.continue_(post_data=merged_text)
                else:
                    await route.continue_()

            await page.route(f"**{endpoint_path}*", replace_read_only_body)

        try:
            async with page.expect_response(
                lambda response: endpoint_path in response.url and response.request.method.upper() in {"GET", "POST"},
                timeout=timeout_ms,
            ) as response_info:
                await page.goto(target, wait_until="domcontentloaded", timeout=timeout_ms)
            response = await response_info.value
        except PlaywrightTimeoutError as exc:
            if "/login" in page.url:
                raise RuntimeError("拼多多登录状态已失效，请重新验证账号") from exc
            raise RuntimeError("商家后台页面未产生预期只读接口，请稍后重试或在官方页面手动刷新") from exc
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"商家后台只读接口返回 HTTP {response.status}")
        payload = await response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("商家后台只读接口未返回有效 JSON")
        return payload
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass
        if playwright:
            try:
                await playwright.stop()
            except Exception:
                pass


async def fetch_merchant_api_in_session(
    profile_name: str,
    endpoint_path: str,
    referer_path: str,
    *,
    method: str = "POST",
    request_payload: Optional[Dict[str, Any]] = None,
    timeout_ms: int = 45000,
) -> Dict[str, Any]:
    """在已登录商家后台页面上下文中 fetch 只读接口（带上页面 cookie）。"""
    if not profile_name or not endpoint_path.startswith("/") or not referer_path.startswith("/"):
        raise ValueError("浏览器只读请求参数无效")

    method_u = str(method or "POST").upper()
    if method_u not in {"GET", "POST"}:
        raise ValueError(f"不支持的 method: {method}")

    playwright = None
    context = None
    try:
        playwright = await async_playwright().start()
        user_data_dir = app_dir / "user_data" / profile_name
        if not user_data_dir.exists():
            raise RuntimeError("账号浏览器会话不存在，请先重新验证登录")
        context = await playwright.chromium.launch_persistent_context(
            str(user_data_dir),
            headless=True,
            args=chromium_launch_args(),
            locale="zh-CN",
        )
        page = context.pages[0] if context.pages else await context.new_page()
        target = f"https://mms.pinduoduo.com{referer_path}"
        try:
            await page.goto(target, wait_until="domcontentloaded", timeout=timeout_ms)
            await page.wait_for_timeout(800)
        except PlaywrightTimeoutError as exc:
            if "/login" in (page.url or ""):
                raise RuntimeError("拼多多登录状态已失效，请重新验证账号") from exc
            raise RuntimeError("商家后台页面加载超时") from exc
        if "/login" in (page.url or ""):
            raise RuntimeError("拼多多登录状态已失效，请重新验证账号")

        body = request_payload if isinstance(request_payload, dict) else ({} if method_u == "POST" else None)
        result = await page.evaluate(
            """async ({ path, method, body }) => {
                const opts = {
                  method,
                  credentials: 'include',
                  headers: {
                    'accept': 'application/json, text/plain, */*',
                    'content-type': 'application/json;charset=UTF-8',
                  },
                };
                if (method !== 'GET' && body !== null && body !== undefined) {
                  opts.body = JSON.stringify(body);
                }
                const resp = await fetch(path, opts);
                const ct = resp.headers.get('content-type') || '';
                if (!ct.includes('json') && !ct.includes('javascript') && !ct.includes('text')) {
                  const text = await resp.text();
                  return { ok: resp.ok, status: resp.status, text: text.slice(0, 200), json: null };
                }
                let json = null;
                try { json = await resp.json(); } catch (e) {
                  const text = await resp.text();
                  return { ok: resp.ok, status: resp.status, text: text.slice(0, 200), json: null, error: String(e) };
                }
                return { ok: resp.ok, status: resp.status, json };
            }""",
            {"path": endpoint_path, "method": method_u, "body": body},
        )
        if not isinstance(result, dict):
            raise RuntimeError("商家后台 fetch 未返回有效结果")
        payload = result.get("json")
        if not isinstance(payload, dict):
            raise RuntimeError(
                f"商家后台只读接口未返回 JSON status={result.get('status')} text={str(result.get('text') or '')[:120]}"
            )
        return payload
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass
        if playwright:
            try:
                await playwright.stop()
            except Exception:
                pass


async def login_pdd(name, password, headless=False):
    """
    使用账号密码登录并返回账号、店铺信息，不直接操作数据库。
    登录成功返回包含详细信息的字典；失败抛出 PDDLoginError（携带中文原因）。

    :param name: 用户名
    :param password: 密码
    :param headless: 是否使用无头模式（默认 False，自动回退时传 True）
    :return: dict
    :raises PDDLoginError: 浏览器登录失败或登录后信息校验失败
    """
    pdd_login = PDDLogin(name=name, password=password)
    cookies_json = await pdd_login.login(headless=headless)
    if not cookies_json:
        pdd_login.logger.error("拼多多账号登录失败，未能获取 Cookie")
        raise PDDLoginError("拼多多登录失败：未能获取 Cookie，请重试")

    try:
        # 获取用户信息和店铺信息
        user_id, user_name, mall_id = pdd_login.Set_user_info(cookies_json)
        shop_id, shop_name, mallLogo = pdd_login.Set_shop_info(cookies_json)
        
        # 检查是否成功获取到必要信息
        if user_id is None or shop_id is None:
            pdd_login.logger.error("拼多多账号已登录，但获取用户或店铺信息失败")
            raise PDDLoginError("拼多多账号已登录，但获取用户/店铺信息失败（页面结构可能已变更），请重试")

        pdd_login.logger.info("拼多多账号登录并完成店铺信息校验")

        # 登录成功，返回包含所有信息的字典
        return {
            "channel_name": pdd_login.channel_name,
            "shop_id": shop_id,
            "shop_name": shop_name,
            "shop_logo": mallLogo,
            "user_id": user_id,
            "username": name,  # 使用传入的登录名
            "password": password, # 使用传入的密码
            "cookies": cookies_json,
        }
    except PDDLoginError:
        raise
    except Exception as e:
        pdd_login.logger.error(f"拼多多账号登录后的信息处理失败: {type(e).__name__}")
        raise PDDLoginError(f"拼多多登录后信息处理失败：{type(e).__name__}，请重试") from e

async def refresh_pdd_cookies(name, password=None):
    """
    刷新拼多多账号的cookies，使用已保存的用户数据，无需再次输入账号密码。
    如果刷新成功，返回包含最新cookies的字典。
    如果刷新失败（如登录状态已失效），返回 False。

    :param name: 用户名
    :param password: 密码（可选，仅用于创建PDDLogin实例）
    :return: dict or bool
    """
    pdd_login = PDDLogin(name=name, password=password or "")
    cookies_json = await pdd_login.refresh_cookies()
    
    if not cookies_json:
        pdd_login.logger.error("拼多多账号 Cookie 刷新失败")
        return False

    try:
        # 获取用户信息和店铺信息
        user_id, user_name, mall_id = pdd_login.Set_user_info(cookies_json)
        shop_id, shop_name, mallLogo = pdd_login.Set_shop_info(cookies_json)
        
        # 检查是否成功获取到必要信息
        if user_id is None or shop_id is None:
            pdd_login.logger.error("Cookie 已刷新，但获取用户或店铺信息失败")
            return False

        pdd_login.logger.info("Cookie 已刷新并完成店铺信息校验")

        # 刷新成功，返回包含最新信息的字典
        return {
            "channel_name": pdd_login.channel_name,
            "shop_id": shop_id,
            "shop_name": shop_name,
            "shop_logo": mallLogo,
            "user_id": user_id,
            "username": name,
            "password": password or "",
            "cookies": cookies_json,
        }
    except Exception as e:
        pdd_login.logger.error(f"Cookie 刷新后的信息处理失败: {type(e).__name__}")
        return False


async def collect_merchant_json_responses(
    profile_name: str,
    referer_path: str,
    *,
    timeout_ms: int = 45000,
    settle_ms: int = 2500,
    max_responses: int = 40,
) -> list:
    """Open one authenticated merchant page and collect same-origin JSON responses.

    Used for read-only DSR discovery when the exact endpoint is unknown. Responses are
    only returned in-process for field normalization and must never be logged whole.
    """
    if not profile_name or not referer_path.startswith("/"):
        raise ValueError("浏览器只读发现参数无效")

    playwright = None
    context = None
    try:
        playwright = await async_playwright().start()
        user_data_dir = app_dir / "user_data" / profile_name
        if not user_data_dir.exists():
            raise RuntimeError("账号浏览器会话不存在，请先重新验证登录")
        context = await playwright.chromium.launch_persistent_context(
            str(user_data_dir),
            headless=True,
            args=chromium_launch_args(),
            locale="zh-CN",
        )
        page = context.pages[0] if context.pages else await context.new_page()
        target = f"https://mms.pinduoduo.com{referer_path}"
        collected: list = []

        async def on_response(response):
            if len(collected) >= max_responses:
                return
            try:
                url = response.url or ""
                if "mms.pinduoduo.com" not in url:
                    return
                if response.request.method.upper() not in {"GET", "POST"}:
                    return
                if response.status < 200 or response.status >= 300:
                    return
                content_type = (response.headers or {}).get("content-type", "")
                if "json" not in content_type and "javascript" not in content_type:
                    # still try JSON parse for APIs without content-type
                    pass
                payload = await response.json()
                if isinstance(payload, dict):
                    from urllib.parse import urlparse
                    path = urlparse(url).path or url
                    collected.append({"path": path, "url": url, "payload": payload})
            except Exception:
                return

        page.on("response", on_response)
        try:
            await page.goto(target, wait_until="domcontentloaded", timeout=timeout_ms)
            await page.wait_for_timeout(max(0, int(settle_ms)))
        except PlaywrightTimeoutError as exc:
            if "/login" in (page.url or ""):
                raise RuntimeError("拼多多登录状态已失效，请重新验证账号") from exc
            raise RuntimeError("商家后台页面加载超时，无法发现只读评分接口") from exc
        if "/login" in (page.url or ""):
            raise RuntimeError("拼多多登录状态已失效，请重新验证账号")
        return collected
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass
        if playwright:
            try:
                await playwright.stop()
            except Exception:
                pass


async def collect_merchant_quality_snapshot(
    profile_name: str,
    page_paths: list,
    *,
    timeout_ms: int = 25000,
    settle_ms: int = 1800,
    max_responses: int = 80,
    known_endpoints: Optional[list] = None,
    extract_dom_metrics: bool = True,
) -> list:
    """Open multiple merchant pages in one browser session and collect JSON.

    Used for shop-quality / DSR discovery. Keeps one persistent context so we do
    not relaunch Chromium for every candidate path.

    Optionally actively fetch known endpoints via page.fetch and parse homepage
    DOM quality cards (evaluation rank / inquiry conversion, etc.).
    """
    if not profile_name:
        raise ValueError("浏览器只读发现参数无效")
    paths = []
    seen = set()
    for raw in page_paths or []:
        path = str(raw or "").strip()
        if not path.startswith("/") or path in seen:
            continue
        seen.add(path)
        paths.append(path)
    if not paths:
        raise ValueError("浏览器只读发现页面列表为空")

    playwright = None
    context = None
    try:
        playwright = await async_playwright().start()
        user_data_dir = app_dir / "user_data" / profile_name
        if not user_data_dir.exists():
            raise RuntimeError("账号浏览器会话不存在，请先重新验证登录")
        context = await playwright.chromium.launch_persistent_context(
            str(user_data_dir),
            headless=True,
            args=chromium_launch_args(),
            locale="zh-CN",
        )
        page = context.pages[0] if context.pages else await context.new_page()
        collected: list = []

        async def on_response(response):
            if len(collected) >= max_responses:
                return
            try:
                url = response.url or ""
                if "mms.pinduoduo.com" not in url:
                    return
                if response.request.method.upper() not in {"GET", "POST"}:
                    return
                if response.status < 200 or response.status >= 300:
                    return
                payload = await response.json()
                if isinstance(payload, dict):
                    from urllib.parse import urlparse
                    path = urlparse(url).path or url
                    collected.append({
                        "path": path,
                        "url": url,
                        "payload": payload,
                        "referer_path": current_referer[0],
                    })
            except Exception:
                return

        current_referer = [paths[0]]
        page.on("response", on_response)
        for referer_path in paths:
            if len(collected) >= max_responses:
                break
            current_referer[0] = referer_path
            target = f"https://mms.pinduoduo.com{referer_path}"
            try:
                await page.goto(target, wait_until="domcontentloaded", timeout=timeout_ms)
                await page.wait_for_timeout(max(0, int(settle_ms)))
            except PlaywrightTimeoutError:
                if "/login" in (page.url or ""):
                    raise RuntimeError("拼多多登录状态已失效，请重新验证账号")
                continue
            if "/login" in (page.url or ""):
                raise RuntimeError("拼多多登录状态已失效，请重新验证账号")

            # 首页 DOM 质量卡片
            if extract_dom_metrics and (
                referer_path.rstrip("/").endswith("home")
                or referer_path in {"/home/", "/home", "/"}
            ):
                try:
                    await page.wait_for_timeout(1200)
                    body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
                    from Channel.pinduoduo.utils.API.dsr_manager import extract_metrics_from_dom_text
                    metrics = extract_metrics_from_dom_text(body_text or "")
                    if int(metrics.get("hit_count") or 0) >= 1:
                        collected.append({
                            "kind": "dom_metrics",
                            "path": "dom:/home/",
                            "referer_path": referer_path,
                            "metrics": metrics,
                            "snippet": str(body_text or "")[:500],
                        })
                except Exception:
                    pass

        # 主动 fetch 已知接口（同一会话）
        endpoints = known_endpoints or []
        for item in endpoints:
            if len(collected) >= max_responses:
                break
            try:
                if isinstance(item, (list, tuple)) and len(item) >= 3:
                    method, endpoint_path, referer_path = item[0], item[1], item[2]
                elif isinstance(item, (list, tuple)) and len(item) == 2:
                    method, endpoint_path, referer_path = "POST", item[0], item[1]
                else:
                    continue
                method_u = str(method or "POST").upper()
                if not str(endpoint_path).startswith("/"):
                    continue
                # ensure on a merchant origin page
                if "mms.pinduoduo.com" not in (page.url or ""):
                    await page.goto(
                        f"https://mms.pinduoduo.com{referer_path or '/home/'}",
                        wait_until="domcontentloaded",
                        timeout=timeout_ms,
                    )
                    await page.wait_for_timeout(500)
                body = {} if method_u == "POST" else None
                result = await page.evaluate(
                    """async ({ path, method, body }) => {
                        const opts = {
                          method,
                          credentials: 'include',
                          headers: {
                            'accept': 'application/json, text/plain, */*',
                            'content-type': 'application/json;charset=UTF-8',
                          },
                        };
                        if (method !== 'GET' && body !== null && body !== undefined) {
                          opts.body = JSON.stringify(body);
                        }
                        const resp = await fetch(path, opts);
                        let json = null;
                        try { json = await resp.json(); } catch (e) { return { ok:false, status: resp.status }; }
                        return { ok: resp.ok, status: resp.status, json };
                    }""",
                    {"path": endpoint_path, "method": method_u, "body": body},
                )
                if isinstance(result, dict) and isinstance(result.get("json"), dict):
                    collected.append({
                        "path": endpoint_path,
                        "payload": result["json"],
                        "referer_path": referer_path,
                        "kind": "active_fetch",
                        "status": result.get("status"),
                    })
            except Exception:
                continue

        return collected
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass
        if playwright:
            try:
                await playwright.stop()
            except Exception:
                pass
