"""微信公众号登录会话、账号绑定与动态 token 读取。

微信公众号后台的 token 属于会话级参数，每次登录都不同；发布前必须从当前会话
的后台首页 URL 重新读取，不能复用登录时保存的旧值。账号绑定只校验昵称，
避免把会变化的 token 当作账号身份。
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from patchright.async_api import Error as PlaywrightError, Page, TimeoutError as BrowserTimeoutError, async_playwright, expect

from utils.task_diagnostics import new_task_page
from utils.login_browser_view import start_login_view, web_login_launch_options
from conf import LOCAL_CHROME_PATH
try:
    from conf import BROWSER_LAUNCH_ARGS
except ImportError:  # 兼容尚未配置该可选项的旧 conf.py
    BROWSER_LAUNCH_ARGS = []
from uploader.wechat_uploader.constants import (
    WECHAT_COLLECTION_PATH, WECHAT_HOME_PATH, WECHAT_HOME_URL, WECHAT_LOGIN_HINTS,
)


def browser_launch_kwargs(headless: bool) -> dict:
    """统一的浏览器启动参数；可选项来自 conf，默认不改变平台行为。"""
    kwargs = {
        "executable_path": LOCAL_CHROME_PATH or None,
        "channel": "chrome",
        "headless": headless,
    }
    if BROWSER_LAUNCH_ARGS:
        kwargs["args"] = list(BROWSER_LAUNCH_ARGS)
    return web_login_launch_options(**kwargs)


# 后台首页右上角账号昵称；多个候选避免小程序/多账号后台的容器差异。
NICKNAME_SELECTORS = (
    ".weui-desktop-account__nickname",
    ".account_nickname",
    "#account_nickname",
    ".weui-desktop-account__name",
)


def wechat_is_login_url(url: str) -> bool:
    """后台首页之外的登录/扫码路径均视为未登录。"""
    target = urlsplit(url)
    path = target.path.lower()
    return any(hint in path for hint in WECHAT_LOGIN_HINTS) or path in {"/", ""}


def wechat_token_from_url(url: str) -> str | None:
    """从当前后台 URL 读取会话 token；缺失或格式异常返回 None。"""
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc != "mp.weixin.qq.com" or wechat_is_login_url(url):
        return None
    tokens = parse_qs(target.query, keep_blank_values=True).get("token", [])
    if len(tokens) == 1 and re.fullmatch(r"[0-9]{5,15}", tokens[0]):
        return tokens[0]
    return None


async def _read_wechat_nickname(page: Page) -> str:
    for selector in NICKNAME_SELECTORS:
        locator = page.locator(selector).filter(visible=True)
        if not await locator.count():
            continue
        try:
            name = (await locator.first.inner_text(timeout=1000)).strip()
        except PlaywrightError:
            continue
        if name:
            return name
    # The page's own account metadata can be present before the header renders.
    name = await page.evaluate("""() => {
        const data = window.wx?.cgiData;
        return [data?.nick_name, data?.nickname].find(value => typeof value === 'string' && value.trim()) || '';
    }""", isolated_context=False)
    if name.strip():
        return name.strip()
    # 部分后台把昵称放在 title 里，例如「公众号后台 - 昵称」。
    title = (await page.title()).strip()
    match = re.search(r"后台\s*[-－—]\s*(.+)$", title)
    return match.group(1).strip() if match else ""


async def read_wechat_identity(page: Page, timeout: float = 20) -> dict:
    """Wait for the signed-in account identity without binding a placeholder."""
    async def wait_for_nickname():
        while True:
            try:
                url = urlsplit(page.url)
                if url.scheme == "https" and url.hostname == "mp.weixin.qq.com" and not wechat_is_login_url(page.url):
                    nickname = await _read_wechat_nickname(page)
                    if nickname:
                        return {"nickname": nickname}
            except PlaywrightError:
                if page.is_closed():
                    raise
            await asyncio.sleep(0.5)

    try:
        return await asyncio.wait_for(wait_for_nickname(), timeout)
    except asyncio.TimeoutError as exc:
        raise RuntimeError(f"等待微信公众号后台显示账号昵称超时（{timeout:g} 秒），会话尚未绑定") from exc


def load_wechat_identity(account_file: str | Path) -> dict:
    """读取登录时绑定的账号昵称。"""
    path = Path(account_file).with_suffix(".identity.json")
    identity = json.loads(path.read_text(encoding="utf-8"))
    if not identity.get("nickname"):
        raise ValueError(f"微信公众号账号绑定不完整，请重新登录: {path}")
    return identity


async def login_wechat_account(account_file: str | Path, timeout: int = 600) -> dict:
    """在可见 Chrome 扫码登录，核对账号昵称后保存本地 storage state。"""
    if timeout <= 0:
        raise ValueError("登录期限必须大于 0 秒")
    account_file = Path(account_file).resolve()
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(**browser_launch_kwargs(False))
        try:
            context = await browser.new_context(timezone_id="Asia/Shanghai")
            page = await context.new_page()
            start_login_view(page, "wechat")
            await page.goto(WECHAT_HOME_URL, wait_until="domcontentloaded", timeout=45000)
            print("请在打开的 Chrome 中用管理员微信扫码登录公众号后台；账号密码与二维码都在网页上。", flush=True)
            # 登录完成后后台会带 token 跳到 /cgi-bin/home；只等昵称元素不足以证明会话可用。
            await expect(page).to_have_url(
                re.compile(rf"https://mp\.weixin\.qq\.com{re.escape(WECHAT_HOME_PATH)}.*token=\d+"),
                timeout=timeout * 1000,
            )
            token = wechat_token_from_url(page.url)
            if token is None:
                raise RuntimeError("微信公众号后台 URL 缺少有效 token，请重新登录")
            print("已进入微信公众号后台，正在确认当前公众号昵称。", flush=True)
            identity = await read_wechat_identity(page)
            binding = account_file.with_suffix(".identity.json")
            if binding.exists() and load_wechat_identity(account_file)["nickname"] != identity["nickname"]:
                raise RuntimeError("当前公众号账号与已绑定账号不同，请使用新的 --account")
            account_file.parent.mkdir(parents=True, exist_ok=True)
            await context.storage_state(path=str(account_file))
            binding.write_text(json.dumps(identity, ensure_ascii=False, indent=2), encoding="utf-8")
            return {"success": True, "account_file": str(account_file),
                    "identity": identity, "token_obtained": True}
        finally:
            await browser.close()


async def check_wechat_account(account_file: str | Path, headless: bool = True) -> bool:
    """仅明确回到登录页时返回失效；网络错误或昵称不一致直接报告。"""
    account_file = Path(account_file)
    if not account_file.is_file():
        return False
    expected = load_wechat_identity(account_file)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(**browser_launch_kwargs(headless))
        try:
            context = await browser.new_context(storage_state=str(account_file), timezone_id="Asia/Shanghai")
            page = await new_task_page(context)
            response = await page.goto(WECHAT_HOME_URL, wait_until="domcontentloaded", timeout=45000)
            if response is not None and response.status >= 400:
                raise RuntimeError(f"微信公众号后台访问失败，HTTP {response.status}")
            await page.wait_for_load_state("domcontentloaded")
            if wechat_is_login_url(page.url) or wechat_token_from_url(page.url) is None:
                return False
            actual = await read_wechat_identity(page)
            if actual["nickname"] != expected["nickname"]:
                raise RuntimeError("微信公众号当前账号与本地绑定不一致")
            return True
        finally:
            await browser.close()


async def read_wechat_token(page: Page) -> str:
    """打开后台首页并返回当前会话 token；失效则明确报错。"""
    response = await page.goto(WECHAT_HOME_URL, wait_until="domcontentloaded", timeout=45000)
    if response is not None and response.status >= 400:
        raise RuntimeError(f"微信公众号后台访问失败，HTTP {response.status}")
    if token := wechat_token_from_url(page.url):
        return token
    # The landing page can finish loading before its client-side login redirect.
    try:
        await page.wait_for_url(lambda url: wechat_token_from_url(url) is not None, timeout=8000)
    except BrowserTimeoutError:
        pass
    if token := wechat_token_from_url(page.url):
        return token
    if wechat_is_login_url(page.url):
        raise RuntimeError("微信公众号登录态已失效，请重新执行 sau wechat login")
    raise RuntimeError("微信公众号后台 URL 缺少有效 token，请重新登录")


async def wechat_collection_url(account_file: Path) -> str:
    """Resolve the collection manager using the selected account's current session."""
    expected = load_wechat_identity(account_file)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(**browser_launch_kwargs(True))
        try:
            context = await browser.new_context(storage_state=str(account_file), timezone_id="Asia/Shanghai")
            page = await context.new_page()
            await read_wechat_token(page)
            actual = await read_wechat_identity(page)
            if actual["nickname"] != expected["nickname"]:
                raise RuntimeError("微信公众号当前账号与本地绑定不一致")
            token = wechat_token_from_url(page.url)
            if token is None:
                raise RuntimeError("确认公众号账号后未找到当前会话 token，请重新登录")
            params = urlencode({"action": "list", "token": token, "lang": "zh_CN"})
            return f"{WECHAT_HOME_URL.rstrip('/')}{WECHAT_COLLECTION_PATH}?{params}"
        finally:
            await browser.close()
