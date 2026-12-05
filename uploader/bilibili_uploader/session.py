"""Read and check existing biliup sessions without refreshing them."""

import json
from contextlib import asynccontextmanager
from pathlib import Path
import re
from urllib.parse import urlsplit

import requests
from patchright.async_api import async_playwright

from conf import LOCAL_CHROME_PATH
from utils.login_browser_view import web_login_launch_options
from utils.task_diagnostics import capture_task_page, new_task_page

ACCOUNT_INFO_URL = "https://api.bilibili.com/x/web-interface/nav"
PROFILE_LINK = (
    '.header-avatar-wrap a.header-entry-mini[href]:visible, '
    '.header-avatar-wrap a.header-entry-avatar[href]:visible'
)


class BilibiliAccountCheckBlocked(RuntimeError):
    pass


class BilibiliLoginRequired(RuntimeError):
    pass


def read_biliup_cookies(account_file):
    try:
        stored = json.loads(Path(account_file).read_text(encoding="utf-8"))
        return {item["name"]: item["value"] for item in stored["cookie_info"]["cookies"]}
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("无法读取 B 站会话文件，请检查账号会话格式") from exc


def browser_cookies(cookies):
    return [
        {"name": name, "value": value, "domain": ".bilibili.com", "path": "/", "secure": True}
        for name, value in cookies.items()
    ]


@asynccontextmanager
async def open_biliup_page(cookies, *, headless=True):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(**web_login_launch_options(
            channel="chrome", executable_path=LOCAL_CHROME_PATH or None, headless=headless,
        ))
        page = None
        try:
            context = await browser.new_context()
            await context.add_cookies(cookies)
            page = await new_task_page(context)
            yield page
        except Exception:
            if page is not None:
                await capture_task_page(page)
            raise
        finally:
            await browser.close()


async def check_biliup_browser_session(account_file):
    cookies = read_biliup_cookies(account_file)
    if not cookies.get("SESSDATA"):
        return False
    async with open_biliup_page(browser_cookies(cookies)) as page:
        response = await page.goto("https://www.bilibili.com/", wait_until="domcontentloaded", timeout=25000)
        if response is not None and response.status >= 400:
            raise RuntimeError(f"B 站首页返回 HTTP {response.status}，无法确认登录状态")
        address = urlsplit(page.url)
        if address.hostname == "passport.bilibili.com":
            return False
        if address.scheme != "https" or address.netloc != "www.bilibili.com":
            raise RuntimeError("B 站首页跳转到其他页面，无法确认登录状态")
        avatar = page.locator(PROFILE_LINK)
        login = page.locator(".header-login-entry:visible").filter(has_text=re.compile(r"^\s*登录\s*$"))
        await avatar.or_(login).first.wait_for(state="visible", timeout=12000)
        if await avatar.count():
            link = await avatar.first.evaluate("link => link.href")
            profile = urlsplit(link)
            uid = re.fullmatch(r"/([1-9]\d*)/?", profile.path) if profile.hostname == "space.bilibili.com" else None
            if not uid:
                raise RuntimeError("B 站首页显示头像但未找到个人空间，无法确认登录状态")
            expected = cookies.get("DedeUserID")
            if expected and expected != uid[1]:
                raise RuntimeError("B 站首页显示的账号与保存的会话不一致")
            print("B 站首页已确认账号登录。", flush=True)
            return True
        if await login.count():
            return False
        raise RuntimeError("B 站首页未显示明确的登录状态")


def check_biliup_session(account_file):
    session_id = read_biliup_cookies(account_file).get("SESSDATA")
    if not session_id:
        return False

    try:
        response = requests.get(
            ACCOUNT_INFO_URL, cookies={"SESSDATA": session_id},
            headers={"Referer": "https://www.bilibili.com/"}, timeout=12, allow_redirects=False,
        )
    except requests.RequestException:
        raise RuntimeError("连接 B 站登录状态接口失败，请检查服务器网络后重试") from None
    if response.status_code == 412:
        raise BilibiliAccountCheckBlocked("B 站登录状态接口返回 HTTP 412")
    if response.status_code != 200:
        raise RuntimeError(f"B 站登录状态接口返回 HTTP {response.status_code}，无法确认会话状态")
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("B 站登录状态接口返回了无法识别的响应") from None
    if not isinstance(payload, dict):
        raise RuntimeError("B 站登录状态接口返回了无法识别的响应")
    code = payload.get("code")
    if code == -101:
        return False
    data = payload.get("data")
    if code == 0 and isinstance(data, dict) and isinstance(data.get("isLogin"), bool):
        return data["isLogin"]
    raise RuntimeError(f"B 站登录状态接口返回异常（状态码 {code}），无法确认会话状态")
