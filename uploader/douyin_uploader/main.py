# -*- coding: utf-8 -*-
from datetime import datetime

import asyncio
import base64
import inspect
import os
import re
import sys
from itertools import count
from pathlib import Path
from urllib.parse import urlsplit

from patchright.async_api import Error as PlaywrightError, Page
from patchright.async_api import Playwright
from patchright.async_api import TimeoutError as PlaywrightTimeoutError
from patchright.async_api import async_playwright

from utils.task_diagnostics import new_task_page
from utils.video_download_setting import set_video_download

from conf import BASE_DIR, DEBUG_MODE, LOCAL_CHROME_HEADLESS, LOCAL_CHROME_PATH
from uploader.base_video import BaseVideoUploader
from utils.base_social_media import set_init_script
from utils.login_browser_view import (
    DOUYIN_INPUT_OBSERVER, DOUYIN_WINDOW_CLASS, LOGIN_BROWSER_ENV,
    focused_douyin_window, start_login_view, web_login_launch_options, start_task_browser_view,
)
from utils.login_qrcode import WEB_LOGIN_QR_ENV, build_login_qrcode_path
from utils.login_qrcode import decode_qrcode_from_path
from utils.login_qrcode import print_terminal_qrcode
from utils.login_qrcode import remove_qrcode_file
from utils.login_qrcode import save_data_url_image
from utils.log import douyin_logger

DOUYIN_PUBLISH_STRATEGY_IMMEDIATE = "immediate"
DOUYIN_UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload"
DOUYIN_ACCOUNT_INFO_URL = "https://creator.douyin.com/web/api/media/user/info/"
DOUYIN_UPLOAD_INPUT = (
    'input[type="file"].upload-btn-input, input[type="file"].upload-input, '
    'input[type="file"][accept*="video" i], input[type="file"][accept*=".mp4" i], '
    'div[class^="container"] input[type="file"]'
)
DOUYIN_COOKIE_CHECK_TIMEOUT = 40
DOUYIN_LOGIN_POLL_SECONDS = 2
DOUYIN_LOGIN_TIMEOUT_SECONDS = 600
DOUYIN_VERIFICATION_GRACE_SECONDS = 600
DOUYIN_LOGIN_CENTER_SCRIPT = """() => {
    if (!(location.hostname === 'douyin.com' || location.hostname.endsWith('.douyin.com'))) return;
    document.addEventListener('DOMContentLoaded', () => {
        const viewport = document.scrollingElement;
        if (!viewport || !document.body) return;
        let centered = false;
        const center = () => {
            const overflow = viewport.scrollWidth - viewport.clientWidth;
            if (centered || overflow <= 0) return;
            centered = true;
            viewport.scrollLeft = overflow / 2;
            observer.disconnect();
        };
        const observer = new MutationObserver(center);
        observer.observe(document.body, {childList: true, subtree: true, attributes: true});
        window.addEventListener('load', center, {once: true});
        window.setTimeout(() => observer.disconnect(), 30000);
        center();
    }, {once: true});
}"""
DOUYIN_VIDEO_UPLOAD_TIMEOUT = 600
DOUYIN_VIDEO_UPLOAD_RETRIES = 1
DOUYIN_PUBLISH_CONFIRM_TIMEOUT = 120
DOUYIN_PUBLISH_RESULT_URL = re.compile(
    r"^https://creator\.douyin\.com/creator-micro/"
    r"(?:content/manage|work-management/work-detail/[^/?#]+)(?:$|[/?#])"
)
DOUYIN_PUBLISH_STRATEGY_SCHEDULED = "scheduled"


def _msg(emoji: str, text: str) -> str:
    return f"{emoji} {text}"


async def _read_verify_code(code_file: str) -> str:
    if os.path.exists(code_file):
        with open(code_file, encoding="utf-8") as file_obj:
            return file_obj.read().strip()

    if not sys.stdin or not sys.stdin.isatty():
        return ""

    try:
        return (await asyncio.to_thread(input, "请输入抖音短信验证码（直接回车可稍后重试）: ")).strip()
    except (EOFError, OSError):
        return ""


def _msg(emoji: str, text: str) -> str:
    return f"{emoji} {text}"


async def _native_click(page, locator) -> bool:
    """对元素做"真人级"点击：真实鼠标点中心 + 派发完整 pointer/mouse 事件序列。
    抖音身份验证组件（uc_verification_component）只认这整套事件，不认单纯 click。
    返回是否点击成功。"""
    try:
        await locator.scroll_into_view_if_needed(timeout=5000)
    except Exception:
        pass
    try:
        box = await locator.bounding_box(timeout=3000)
    except Exception:
        box = None
    if not box:
        try:
            await locator.click(timeout=8000)
            return True
        except Exception:
            return False
    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    try:
        await page.mouse.move(x, y)
        await asyncio.sleep(0.15)
        await page.mouse.click(x, y)
        await asyncio.sleep(0.2)
        await page.evaluate(
            """({x, y}) => {
                const el = document.elementFromPoint(x, y);
                if (!el) return;
                const opts = {bubbles:true,cancelable:true,composed:true,clientX:x,clientY:y,view:window,pointerId:1,pointerType:'mouse',isPrimary:true,button:0,buttons:1};
                for (const t of ['pointerover','pointerenter','pointerdown','mousedown','pointerup','mouseup','click']) {
                    const C = t.startsWith('pointer') ? PointerEvent : MouseEvent;
                    try { el.dispatchEvent(new C(t, opts)); } catch(e){ try{ el.dispatchEvent(new MouseEvent(t,opts)); }catch(_){} }
                }
            }""",
            {"x": x, "y": y},
        )
        return True
    except Exception:
        return False


async def _emit_qrcode_callback(qrcode_callback, payload: dict):
    if not qrcode_callback:
        return

    callback_result = qrcode_callback(payload)
    if inspect.isawaitable(callback_result):
        await callback_result


def _build_login_result(success: bool, status: str, message: str, account_file: str, qrcode: dict | None = None, current_url: str = "") -> dict:
    return {
        "success": success,
        "status": status,
        "message": message,
        "account_file": str(account_file),
        "qrcode": qrcode,
        "current_url": current_url,
    }


async def _douyin_form_diagnostics(page: Page):
    try:
        return await asyncio.wait_for(
            page.evaluate("""() => ({
                readyState: document.readyState,
                rootChildren: document.querySelector('#root')?.childElementCount ?? null,
                fields: [...document.querySelectorAll('input, textarea, [contenteditable="true"]')]
                    .filter(el => el.type === 'file' || !!el.getClientRects().length)
                    .slice(0, 16).map(el => ({
                        tag: el.tagName.toLowerCase(),
                        type: el.getAttribute('type'),
                        placeholder: el.getAttribute('placeholder') || el.getAttribute('data-placeholder'),
                        label: el.getAttribute('aria-label'),
                        accept: el.getAttribute('accept'),
                        editable: !el.readOnly && !el.disabled
                    }))
            })"""),
            timeout=3,
        )
    except (asyncio.TimeoutError, PlaywrightTimeoutError):
        return "无法在 3 秒内读取页面控件"


async def _open_douyin_upload_page(page: Page) -> bool:
    response = await page.goto(DOUYIN_UPLOAD_URL, wait_until="domcontentloaded", timeout=18000)
    if response is not None:
        if response.status == 401:
            return False
        if response.status >= 400:
            raise RuntimeError(f"抖音创作者中心返回 HTTP {response.status}，暂时无法验证登录状态")

    login_notice = page.get_by_text(re.compile(r"^(手机号登录|扫码登录)$")).filter(visible=True)
    upload_input = page.locator(DOUYIN_UPLOAD_INPUT)
    try:
        await upload_input.or_(login_notice).first.wait_for(state="attached", timeout=6000)
    except PlaywrightTimeoutError:
        pass
    if await login_notice.count():
        return False
    if page.url.split("?", 1)[0].rstrip("/") == DOUYIN_UPLOAD_URL and await upload_input.count():
        douyin_logger.success(_msg("🥳", "抖音创作者中心会话检查通过"))
        return True
    fields = await _douyin_form_diagnostics(page)
    raise RuntimeError(f"抖音页面未显示上传控件或登录提示，无法确认会话状态。页面输入控件：{fields}")


async def cookie_auth(account_file):
    if not os.path.exists(account_file):
        return False

    use_headless = os.environ.get("DOUYIN_COOKIE_AUTH_HEADLESS", "true").lower() in ("1", "true", "yes")
    stage = "启动浏览器"

    async def check() -> bool:
        nonlocal stage
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=use_headless, channel="chromium", timeout=12000)
            try:
                stage = "恢复登录会话"
                context = await browser.new_context(storage_state=account_file)
                if await _douyin_account_confirms_login(context):
                    return True
                await set_init_script(context)
                page = await new_task_page(context)
                stage = "加载抖音创作者中心"
                douyin_logger.info(_msg("🔍", "正在连接抖音创作者中心，验证已有会话"))
                return await _open_douyin_upload_page(page)
            finally:
                try:
                    await asyncio.wait_for(browser.close(), timeout=3)
                except Exception as exc:
                    douyin_logger.warning(_msg("⚠️", f"关闭抖音检查浏览器失败（{type(exc).__name__}）"))

    douyin_logger.info(_msg("🧭", "正在启动浏览器检查抖音会话"))
    try:
        return await asyncio.wait_for(check(), timeout=DOUYIN_COOKIE_CHECK_TIMEOUT)
    except (TimeoutError, asyncio.TimeoutError, PlaywrightTimeoutError) as exc:
        raise RuntimeError(
            f"抖音登录状态检查在「{stage}」阶段超时，请检查服务器浏览器和到创作者中心的网络"
        ) from exc


async def douyin_setup(account_file, handle=False, return_detail=False, qrcode_callback=None, headless: bool = LOCAL_CHROME_HEADLESS, cdp_url: str | None = None):
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            result = _build_login_result(False, "cookie_invalid", "cookie文件不存在或已失效", account_file)
            return result if return_detail else False
        douyin_logger.info(_msg("🥹", "cookie 失效了，准备打开浏览器重新登录"))
        result = await douyin_cookie_gen(account_file, qrcode_callback=qrcode_callback, headless=headless, cdp_url=cdp_url)
        return result if return_detail else result["success"]

    result = _build_login_result(True, "cookie_valid", "cookie有效", account_file)
    return result if return_detail else True


async def _extract_douyin_qrcode_src(page: Page) -> str:
    qrcode_img = page.locator(
        '#animate_qrcode_container :is(img[src], canvas), '
        '[class*="animate_qrcode_container"] :is(img[src], canvas), '
        '[class*="scan_qrcode_login_content"] :is(img[aria-label="二维码"], img[src^="data:image/"], canvas), '
        'img[aria-label="二维码"][src]'
    ).filter(visible=True).first
    await qrcode_img.wait_for(state="visible", timeout=25000)
    if os.environ.get(LOGIN_BROWSER_ENV):
        try:
            await qrcode_img.scroll_into_view_if_needed(timeout=1500)
        except (PlaywrightError, TimeoutError, asyncio.TimeoutError):
            pass
    src = await qrcode_img.get_attribute("src", timeout=2000)
    if src and src.startswith("data:image/"):
        return src
    png = await qrcode_img.screenshot(type="png", timeout=3000)
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


async def _save_douyin_qrcode(page: Page, account_file: str, previous_qrcode_path: Path | None = None,
                             qrcode_callback=None, *, qrcode_src=None) -> dict:
    # 提取二维码 src 仅为了保存/终端显示；定位不到时不致命——有头浏览器里二维码可见，直接扫码即可
    try:
        qrcode_src = qrcode_src or await _extract_douyin_qrcode_src(page)
    except (PlaywrightError, RuntimeError, TimeoutError, asyncio.TimeoutError) as exc:
        detail = str(exc).strip().partition("\n")[0] or type(exc).__name__
        location = "工作台的登录浏览器画面" if os.environ.get(LOGIN_BROWSER_ENV) else "登录浏览器"
        douyin_logger.warning(_msg("⚠️", f"读取抖音二维码失败（{detail}），可在{location}中扫码，任务继续等待登录"))
        return {"image_path": "", "image_data_url": ""}
    qrcode_path = save_data_url_image(qrcode_src, build_login_qrcode_path(account_file))
    if previous_qrcode_path and previous_qrcode_path != qrcode_path:
        if remove_qrcode_file(previous_qrcode_path):
            douyin_logger.info(_msg("🧹", f"临时二维码文件已清理: {previous_qrcode_path}"))
    douyin_logger.info(_msg("🖼️", f"二维码已经准备好啦，已保存到: {qrcode_path}"))
    qrcode_info = {
        "image_path": str(qrcode_path),
        "image_data_url": qrcode_src,
    }
    await _emit_qrcode_callback(qrcode_callback, qrcode_info)
    if qrcode_callback and os.getenv(WEB_LOGIN_QR_ENV):
        douyin_logger.info(_msg("📱", "请在工作台的任务记录中打开二维码图片扫码"))
        return qrcode_info

    qrcode_content = decode_qrcode_from_path(qrcode_path)
    if qrcode_content:
        print_terminal_qrcode(qrcode_content, qrcode_path, "抖音APP")
    else:
        douyin_logger.warning(_msg("😵", f"终端没法完整显示二维码，请打开 {qrcode_path} 扫码"))
    return qrcode_info


async def _refresh_expired_douyin_qrcode(page, expired, previous_src):
    await expired.locator("..").click(timeout=3000)
    await expired.wait_for(state="hidden", timeout=8000)
    src = await asyncio.wait_for(_extract_douyin_qrcode_src(page), timeout=5)
    return src if src != previous_src else None


async def _douyin_current_page_confirms_login(page: Page) -> bool:
    url = urlsplit(page.url)
    if url.scheme != "https" or url.hostname != "creator.douyin.com":
        return False
    try:
        if url.path.rstrip("/") == "/creator-micro/content/upload":
            return bool(await page.locator(DOUYIN_UPLOAD_INPUT).count())
        if url.path.rstrip("/") != "/creator-micro/home":
            return False
        upload = page.locator(
            '#douyin-creator-master-side-upload:visible, a[href^="/creator-micro/content/upload"]:visible'
        )
        manage = page.locator(
            '#douyin-creator-master-menu-nav-content:visible, a[href^="/creator-micro/content/manage"]:visible'
        )
        return bool(await upload.count() and await manage.count() and page.url == url.geturl())
    except PlaywrightError:
        return False


async def _douyin_account_confirms_login(context) -> bool:
    response = None
    try:
        response = await context.request.get(
            DOUYIN_ACCOUNT_INFO_URL, timeout=5000, max_redirects=0,
            headers={"Referer": "https://creator.douyin.com/"},
        )
        if not response.ok:
            return False
        payload = await response.json()
        user = payload.get("user") if isinstance(payload, dict) and payload.get("status_code") == 0 else None
        uid = user.get("uid") if isinstance(user, dict) else None
        return bool(type(uid) in {int, str} and re.fullmatch(r"[1-9]\d*", str(uid)))
    except (PlaywrightError, ValueError, asyncio.TimeoutError, TimeoutError):
        return False
    finally:
        if response is not None:
            try:
                await response.dispose()
            except PlaywrightError:
                pass


async def _verify_douyin_login_in_context(page: Page, *, has_session=False) -> bool:
    if has_session and await _douyin_account_confirms_login(page.context):
        return True
    probe = None
    try:
        probe = await asyncio.wait_for(page.context.new_page(), timeout=5)
        if os.environ.get(LOGIN_BROWSER_ENV):
            await asyncio.wait_for(page.bring_to_front(), timeout=3)
        response = await probe.goto(DOUYIN_UPLOAD_URL, wait_until="commit", timeout=15000 if has_session else 8000)
        if response is not None and response.status >= 400:
            douyin_logger.warning(_msg("⚠️", f"创作者中心返回 HTTP {response.status}"))
            return False
        if probe.url.split("?", 1)[0].rstrip("/") != DOUYIN_UPLOAD_URL:
            douyin_logger.info(_msg("⏳", "上传页请求已跳转，当前会话尚未通过验证"))
            return False
        await probe.locator(DOUYIN_UPLOAD_INPUT).first.wait_for(
            state="attached", timeout=20000 if has_session else 5000,
        )
        return probe.url.split("?", 1)[0].rstrip("/") == DOUYIN_UPLOAD_URL
    except Exception as exc:
        stage = "打开验证标签页" if probe is None else "加载创作者中心或等待上传控件"
        douyin_logger.warning(_msg("⚠️", f"{stage}失败（{type(exc).__name__}）"))
        return False
    finally:
        if probe is not None:
            try:
                await asyncio.wait_for(probe.close(), timeout=3)
            except Exception as exc:
                douyin_logger.warning(_msg("⚠️", f"关闭验证标签页失败（{type(exc).__name__}）"))


async def _has_douyin_login_challenge(page: Page) -> bool:
    challenge_heading = page.get_by_text(
        re.compile(r"^(安全验证|身份验证|短信验证|请完成安全验证|请完成身份验证)[！!。]?$")
    ).first
    if not await challenge_heading.is_visible():
        return False
    return bool(await page.locator(
        'input[placeholder*="验证码"]:visible, input[placeholder*="短信"]:visible, input[type="password"]:visible, '
        ':text-is("验证登录密码"):visible, :text-is("接收短信验证码"):visible'
    ).count())


async def _wait_for_douyin_login(
    page: Page, account_file: str, qrcode_info: dict, qrcode_callback=None,
    poll_interval: int = 3, max_checks: int = 100, *, headless: bool = False,
) -> dict:
    qrcode_path = Path(qrcode_info["image_path"]) if qrcode_info.get("image_path") else None
    web_browser = bool(os.environ.get(LOGIN_BROWSER_ENV))
    saw_2fa = False
    challenge_checks = 0
    saw_scan = False
    saw_session = False
    next_probe = 0
    started_at = asyncio.get_running_loop().time()
    deadline = started_at + poll_interval * max_checks
    refresh_attempted = False
    expired_qrcode_src = None
    next_auto_refresh_at = 0
    challenge_clear_polls = 0
    busy_page = False
    for attempt in count():
        now = asyncio.get_running_loop().time()
        if (poll_interval > 0 and now >= deadline) or (poll_interval == 0 and attempt >= max_checks):
            break

        try:
            if web_browser:
                busy = bool(await page.locator(
                    ':text-matches("系统繁忙.{0,30}(重启应用|刷新页面)"):visible'
                ).count())
                if busy:
                    if not busy_page:
                        douyin_logger.warning(_msg("⚠️", "抖音提示系统繁忙，已暂停自动刷新和后台检查，等待页面恢复"))
                    busy_page = True
                    await asyncio.sleep(poll_interval)
                    continue
                busy_page = False
            has_challenge = await _has_douyin_login_challenge(page)
        except (PlaywrightError, TimeoutError):
            if page.is_closed():
                raise
            await asyncio.sleep(poll_interval)
            continue
        if has_challenge:
            challenge_clear_polls = 0
            challenge_checks += 1
            if not saw_2fa:
                browser_location = "工作台的登录浏览器画面" if web_browser else "浏览器"
                douyin_logger.warning(_msg("⚠️", f"检测到抖音短信或安全验证，请在{browser_location}中完成确认"))
                saw_2fa = True
                if poll_interval > 0:
                    deadline = max(deadline, now + DOUYIN_VERIFICATION_GRACE_SECONDS)
                    douyin_logger.info("抖音安全验证可继续等待 600 秒")
            if web_browser:
                await asyncio.sleep(poll_interval)
                continue
            if headless and challenge_checks >= 2:
                return _build_login_result(
                    False, "manual_verification_required",
                    "抖音要求在网页完成安全验证。请在有图形界面的电脑上用 --headed 登录，再将会话文件复制到服务器 cookies/。",
                    account_file, qrcode_info, page.url,
                )
        else:
            challenge_checks = 0
            if web_browser and saw_2fa and challenge_clear_polls < 2:
                challenge_clear_polls += 1
                if challenge_clear_polls < 2:
                    await asyncio.sleep(poll_interval)
                    continue

        if not has_challenge and urlsplit(page.url).path.rstrip("/") == "/creator-micro/home":
            try:
                confirmed_here = await asyncio.wait_for(_douyin_current_page_confirms_login(page), timeout=3)
            except TimeoutError:
                confirmed_here = False
            if confirmed_here:
                douyin_logger.success(_msg("🥳", "已在当前抖音创作者中心页面确认登录"))
                return _build_login_result(True, "success", "抖音扫码登录成功", account_file, qrcode_info, page.url)

        if not saw_scan:
            try:
                saw_scan = await page.get_by_text(
                    re.compile(r"^(已扫码|扫码成功|请在手机上确认|请在抖音(?:APP| App)上确认登录)[！!。]?$")
                ).first.is_visible()
            except (PlaywrightError, TimeoutError):
                if page.is_closed():
                    raise
                douyin_logger.debug("暂时无法读取抖音扫码提示，继续等待")
                await asyncio.sleep(poll_interval)
                continue
            if saw_scan:
                douyin_logger.info(_msg("📱", "抖音登录页已收到扫码，请在手机上确认登录"))

        if attempt >= next_probe:
            try:
                cookies = await asyncio.wait_for(page.context.cookies([DOUYIN_UPLOAD_URL]), timeout=5)
            except (PlaywrightError, TimeoutError):
                if page.is_closed():
                    raise
                await asyncio.sleep(poll_interval)
                continue
            has_session = any(cookie["name"] in {"sessionid", "sessionid_ss"} and cookie["value"] for cookie in cookies)
            if has_session and not saw_session:
                douyin_logger.info(_msg("🔍", "已收到抖音登录会话"))
                saw_session = True
                if web_browser and poll_interval > 0:
                    deadline = max(deadline, now + DOUYIN_VERIFICATION_GRACE_SECONDS)
            if has_session:
                try:
                    confirmed_here = await asyncio.wait_for(_douyin_current_page_confirms_login(page), timeout=3)
                except TimeoutError:
                    confirmed_here = False
                if confirmed_here:
                    douyin_logger.success(_msg("🥳", "已在当前抖音创作者中心页面确认登录"))
                    return _build_login_result(True, "success", "抖音扫码登录成功", account_file, qrcode_info, page.url)
            if has_session or saw_scan or (web_browser and saw_2fa) or (not web_browser and attempt >= 7):
                next_probe = attempt + 7
                douyin_logger.info(_msg("🔍", "正在用当前会话验证抖音创作者中心"))
                if await _verify_douyin_login_in_context(page, has_session=has_session):
                    douyin_logger.success(_msg("🥳", "已确认抖音创作者中心登录成功"))
                    return _build_login_result(True, "success", "抖音扫码登录成功", account_file, qrcode_info, page.url)
                douyin_logger.info(_msg("⏳", "创作者中心尚未验证通过，继续等待登录"))

        expired = page.get_by_text("二维码失效", exact=True).first
        new_src = None
        try:
            qr_expired = await expired.is_visible()
        except (PlaywrightError, TimeoutError):
            if page.is_closed():
                raise
            await asyncio.sleep(poll_interval)
            continue
        if qr_expired:
            if not refresh_attempted:
                refresh_attempted = True
                expired_qrcode_src = qrcode_info.get("image_data_url", "")
                mirror = os.getenv(WEB_LOGIN_QR_ENV)
                if mirror:
                    Path(mirror).unlink(missing_ok=True)
                if now >= next_auto_refresh_at:
                    next_auto_refresh_at = now + 30
                    douyin_logger.warning(_msg("⚠️", "抖音提示二维码失效，正在等待新二维码"))
                    try:
                        new_src = await _refresh_expired_douyin_qrcode(page, expired, expired_qrcode_src)
                    except (TimeoutError, PlaywrightError, RuntimeError):
                        pass
                if not new_src:
                    douyin_logger.warning(_msg("⚠️", "未取得新二维码，请在登录窗口手动刷新"))
        elif refresh_attempted:
            try:
                candidate = await asyncio.wait_for(_extract_douyin_qrcode_src(page), timeout=3)
                if candidate != expired_qrcode_src:
                    new_src = candidate
            except (TimeoutError, PlaywrightError, RuntimeError):
                pass
        if new_src:
            qrcode_info = await _save_douyin_qrcode(
                page, account_file, qrcode_path, qrcode_callback=qrcode_callback, qrcode_src=new_src,
            )
            qrcode_path = Path(qrcode_info["image_path"]) if qrcode_info.get("image_path") else None
            refresh_attempted = False
            saw_scan = False

        await asyncio.sleep(poll_interval)

    if busy_page:
        message = "等待期间抖音持续提示系统繁忙，请稍后再试"
    elif saw_2fa:
        message = "等待抖音安全验证超时"
    elif saw_scan or saw_session:
        message = "抖音已收到扫码或会话信号，但创作者中心验证超时"
    else:
        message = "等待抖音扫码登录超时，网页登录页未报告扫码或登录会话"
    return _build_login_result(False, "timeout", message, account_file, qrcode_info, page.url)


async def _fit_douyin_login_window(page):
    def covers_screen(screen):
        return bool(screen and (screen.x, screen.y, screen.window_width, screen.window_height)
                    == (0, 0, screen.width, screen.height))

    await page.bring_to_front()
    session = await page.context.new_cdp_session(page)
    try:
        window = await session.send("Browser.getWindowForTarget")
        window_id = window["windowId"]
        await session.send("Browser.setWindowBounds", {
            "windowId": window_id, "bounds": {"windowState": "fullscreen"},
        })
        await asyncio.sleep(0.25)
        screen = await focused_douyin_window()
        if covers_screen(screen):
            return True
        if screen is None:
            return False
        # Some X11 windows report fullscreen before the window manager applies
        # the dimensions. Give the client the actual desktop bounds explicitly.
        for bounds in (
            {"windowState": "normal"},
            {"left": 0, "top": 0, "width": screen.width, "height": screen.height},
            {"windowState": "fullscreen"},
        ):
            await session.send("Browser.setWindowBounds", {"windowId": window_id, "bounds": bounds})
        await asyncio.sleep(0.5)
        return covers_screen(await focused_douyin_window())
    finally:
        await session.detach()


async def douyin_cookie_gen(
    account_file,
    qrcode_callback=None,
    poll_interval: int = DOUYIN_LOGIN_POLL_SECONDS,
    max_checks: int = DOUYIN_LOGIN_TIMEOUT_SECONDS // DOUYIN_LOGIN_POLL_SECONDS,
    headless: bool = LOCAL_CHROME_HEADLESS,
    cdp_url: str | None = None,
):
    async with async_playwright() as playwright:
        browser = context = page = qrcode_path = None
        native_window = False
        should_close_context = not cdp_url
        result = _build_login_result(False, "failed", "抖音登录失败", account_file)
        stage = "启动登录浏览器"
        try:
            if cdp_url:
                browser = await playwright.chromium.connect_over_cdp(cdp_url)
            else:
                options = web_login_launch_options(
                    use_container_display=True, headless=headless, channel="chromium",
                )
                native_window = bool(os.environ.get(LOGIN_BROWSER_ENV) and not options["headless"])
                if native_window:
                    options["args"] = ["--kiosk", "--force-device-scale-factor=1", f"--class={DOUYIN_WINDOW_CLASS}"]
                if os.environ.get(LOGIN_BROWSER_ENV):
                    mode = "无头" if options["headless"] else "有头"
                    douyin_logger.info(_msg("🌐", f"抖音登录正在使用{mode} Chromium"))
                browser = await playwright.chromium.launch(**options)
            stage = "创建登录页面"
            if cdp_url and browser.contexts:
                context = browser.contexts[0]
            else:
                context = await browser.new_context(no_viewport=True) if native_window else await browser.new_context()
            context = await set_init_script(context)
            if os.environ.get(LOGIN_BROWSER_ENV):
                await context.add_init_script(f"({DOUYIN_INPUT_OBSERVER})();")
                await context.add_init_script(f"({DOUYIN_LOGIN_CENTER_SCRIPT})();")
            page = await new_task_page(context)
            if native_window:
                fitted = False
                try:
                    fitted = await asyncio.wait_for(_fit_douyin_login_window(page), timeout=5)
                except (OSError, PlaywrightError, TimeoutError, asyncio.TimeoutError):
                    pass
                if not fitted:
                    douyin_logger.warning(_msg("⚠️", "抖音登录窗口未能切换全屏，将继续捕获虚拟屏幕"))
            start_login_view(page, "douyin")

            stage = "打开抖音创作者中心登录页"
            douyin_logger.info(_msg("🌐", f"正在{stage}"))
            try:
                response = await page.goto("https://creator.douyin.com/", wait_until="commit", timeout=25000)
            except (PlaywrightTimeoutError, TimeoutError, asyncio.TimeoutError):
                if page.is_closed():
                    raise
                douyin_logger.warning(_msg("⚠️", "抖音登录页首次连接超时，正在重试一次"))
                response = await page.goto("https://creator.douyin.com/", wait_until="commit", timeout=25000)
            if response is not None and response.status >= 400:
                raise RuntimeError(f"创作者中心返回 HTTP {response.status}")
            stage = "读取登录二维码"
            douyin_logger.info(_msg("🔍", "登录页已响应，正在等待二维码"))
            qrcode_info = await _save_douyin_qrcode(page, account_file, qrcode_callback=qrcode_callback)
            qrcode_path = Path(qrcode_info["image_path"]) if qrcode_info.get("image_path") else None
            douyin_logger.info(_msg("🧍", f"请扫码，正在等待登录完成（扫码等待时间 {poll_interval * max_checks} 秒）"))
            stage = "等待扫码并验证登录"
            result = await _wait_for_douyin_login(
                page,
                account_file,
                qrcode_info,
                qrcode_callback=qrcode_callback,
                poll_interval=poll_interval,
                max_checks=max_checks,
                headless=headless,
            )
            if result["qrcode"] and result["qrcode"].get("image_path"):
                qrcode_path = Path(result["qrcode"]["image_path"])
            if result["success"]:
                stage = "保存登录会话"
                await context.storage_state(path=account_file)
                douyin_logger.success(_msg("✅", "已保存抖音登录会话"))
        except (PlaywrightTimeoutError, TimeoutError, asyncio.TimeoutError):
            result = _build_login_result(False, "timeout", f"抖音登录在「{stage}」阶段超时", account_file,
                                         current_url=page.url if page is not None else "")
        except Exception as exc:
            detail = str(exc).strip() or type(exc).__name__
            result = _build_login_result(False, "failed", f"抖音登录在「{stage}」阶段失败：{detail}", account_file,
                                         current_url=page.url if page is not None else "")
        finally:
            if remove_qrcode_file(qrcode_path):
                douyin_logger.info(_msg("🧹", f"临时二维码文件已清理: {qrcode_path}"))
            if not result["success"]:
                douyin_logger.error(_msg("😢", f"登录失败: {result['message']}"))
            for resource in (context if should_close_context else None, browser):
                if resource is not None:
                    try:
                        await asyncio.wait_for(resource.close(), timeout=5)
                    except (PlaywrightError, TimeoutError, asyncio.TimeoutError) as exc:
                        douyin_logger.warning(_msg("⚠️", f"关闭抖音登录浏览器资源失败（{type(exc).__name__}）"))
        return result


class DouYinBaseUploader(BaseVideoUploader):
    def __init__(
        self,
        publish_date: datetime | int,
        account_file,
        publish_strategy: str = DOUYIN_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
    ):
        self.publish_date = publish_date
        self.account_file = account_file
        self.publish_strategy = publish_strategy
        self.debug = debug
        self.date_format = "%Y年%m月%d日 %H:%M"
        self.local_executable_path = LOCAL_CHROME_PATH
        self.headless = headless

    async def validate_base_args(self):
        if not os.path.exists(self.account_file):
            raise RuntimeError(f"cookie文件不存在，请先完成抖音登录: {self.account_file}")
        if self.publish_strategy not in {DOUYIN_PUBLISH_STRATEGY_IMMEDIATE, DOUYIN_PUBLISH_STRATEGY_SCHEDULED}:
            raise ValueError(f"不支持的发布策略: {self.publish_strategy}")

        if self.publish_strategy == DOUYIN_PUBLISH_STRATEGY_SCHEDULED:
            self.publish_date = self.validate_publish_date(self.publish_date)
        else:
            self.publish_date = 0

    async def _clear_blocking_overlays(self, page: Page) -> None:
        """清理发布表单中遮挡控件的残留浮层，并让当前输入框失焦。"""
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        try:
            await page.evaluate(
                """() => {
                    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
                    document.querySelectorAll('.shepherd-element,.shepherd-modal-overlay-container').forEach(e=>e.remove());
                    document.querySelectorAll('[class*="mention-wrapper"]').forEach(e=>{ const p=e.closest('.semi-portal'); (p||e).remove(); });
                    // Keep modal portals such as the declaration picker; remove stale non-modal popovers.
                    document.querySelectorAll('.semi-portal').forEach(e=>{ if(!e.querySelector('.semi-modal, .semi-modal-content')) e.remove(); });
                }"""
            )
        except Exception:
            pass
        await page.wait_for_timeout(400)

    async def open_upload_page(self, context) -> Page:
        page = await context.new_page()
        start_task_browser_view(page, "douyin")
        douyin_logger.info(_msg("🔍", "使用当前上传浏览器验证抖音会话"))
        try:
            logged_in = await _open_douyin_upload_page(page)
        except PlaywrightTimeoutError as exc:
            raise RuntimeError("抖音上传页加载超时，请检查服务器浏览器和网络") from exc
        if not logged_in:
            raise RuntimeError(f"cookie文件已失效，请先完成抖音登录: {self.account_file}")
        return page

    async def set_schedule_time_douyin(self, page, publish_date):
        label_element = page.locator("[class^='radio']:has-text('定时发布')")
        await label_element.click()
        await asyncio.sleep(1)
        publish_date_hour = publish_date.strftime("%Y-%m-%d %H:%M")

        await asyncio.sleep(1)
        await page.locator('.semi-input[placeholder="日期和时间"]').click()
        await page.keyboard.press("Control+KeyA")
        await page.keyboard.type(str(publish_date_hour))
        await page.keyboard.press("Enter")
        await asyncio.sleep(1)

    async def fill_title_and_description(self, page: Page, title: str, description: str, tags: list[str] | None = None):
        title_name = re.compile(r"^(?:(?:请)?(?:填写|输入|添加))?(?:(?:作品|视频|图文)\s*)?标题(?:$|[\s（(：:，,])|^为作品添加标题")
        editable = page.locator(
            'input:not([type="hidden"]):not(:disabled):not([readonly]), '
            'textarea:not(:disabled):not([readonly]), [contenteditable="true"]:not([aria-disabled="true"])'
        )
        editor_title = page.locator(
            '[contenteditable="true"][data-placeholder*="作品标题"], '
            '[contenteditable="true"][data-placeholder*="视频标题"], '
            '[contenteditable="true"]:is([data-placeholder="标题"], [data-placeholder="请输入标题"], '
            '[data-placeholder="填写标题"], [data-placeholder="添加标题"])'
        )
        title_input = (
            page.get_by_placeholder(title_name)
            .or_(page.get_by_role("textbox", name=title_name))
            .or_(page.get_by_label(title_name))
            .or_(editor_title)
            .and_(editable)
            .filter(visible=True)
            .first
        )
        # The video editor can mount the title only after the upload completes.
        douyin_logger.info(_msg("✍️", "正在等待并填写作品标题，最多等待 120 秒"))
        try:
            await title_input.fill(title[:30], timeout=120000)
        except PlaywrightTimeoutError:
            fields = await _douyin_form_diagnostics(page)
            raise RuntimeError(f"等待可填写的抖音作品标题超时，未点击发布。页面输入控件：{fields}") from None
        douyin_logger.info(_msg("✅", "抖音作品标题已填写"))

        description_name = re.compile(r"^(?:(?:请)?(?:填写|输入|添加))?(?:(?:作品|视频|图文)\s*)?(?:描述|简介|正文)(?:$|[\s（(：:，,])")
        description_editor = (
            page.locator('div.zone-container[contenteditable="true"]')
            .or_(page.get_by_placeholder(description_name))
            .or_(page.get_by_role("textbox", name=description_name))
            .or_(page.get_by_label(description_name))
            .or_(page.locator(
                '[contenteditable="true"]:is([data-placeholder*="作品描述"], '
                '[data-placeholder*="视频简介"], [data-placeholder="请输入描述"], [data-placeholder="正文"])'
            ))
            .and_(editable)
            .filter(visible=True)
            .first
        )
        text = (description or "").strip()
        if not text and not tags and not await description_editor.count():
            return

        douyin_logger.info(_msg("✍️", "正在等待并填写正文编辑器，最多等待 25 秒"))
        try:
            await description_editor.fill(text, timeout=25000)
        except PlaywrightTimeoutError as exc:
            fields = await _douyin_form_diagnostics(page)
            raise RuntimeError(f"等待可填写的抖音正文编辑器超时，标题已填写，未点击发布。页面输入控件：{fields}") from exc
        douyin_logger.info(_msg("✅", "抖音正文已填写"))

        if tags:
            douyin_logger.info(_msg("🏷️", f"正在填写 {len(tags)} 个话题，最多等待 25 秒"))

            async def fill_tags():
                for tag in tags:
                    await page.keyboard.type(" #" + tag)
                    await page.keyboard.press("Space")
                await page.keyboard.press("Escape")

            try:
                await asyncio.wait_for(fill_tags(), timeout=25)
            except asyncio.TimeoutError as exc:
                raise RuntimeError("填写抖音话题超时，未点击发布") from exc

    async def set_location(self, page: Page, location: str = ""):
        if not location:
            return
        await page.locator('div.semi-select span:has-text("输入地理位置")').click()
        await page.keyboard.press("Backspace")
        await page.wait_for_timeout(2000)
        await page.keyboard.type(location)
        await page.wait_for_selector('div[role="listbox"] [role="option"]', timeout=5000)
        await page.locator('div[role="listbox"] [role="option"]').first.click()

    async def handle_product_dialog(self, page: Page, product_title: str):
        await page.wait_for_timeout(2000)
        await page.wait_for_selector('input[placeholder="请输入商品短标题"]', timeout=10000)
        short_title_input = page.locator('input[placeholder="请输入商品短标题"]')
        if not await short_title_input.count():
            douyin_logger.error(_msg("😵", "没找到商品短标题输入框"))
            return False

        product_title = product_title[:10]
        await short_title_input.fill(product_title)
        await page.wait_for_timeout(1000)

        finish_button = page.locator('button:has-text("完成编辑")')
        if "disabled" not in await finish_button.get_attribute("class"):
            await finish_button.click()
            douyin_logger.debug(_msg("🥳", "已点击“完成编辑”按钮"))
            await page.wait_for_selector(".semi-modal-content", state="hidden", timeout=5000)
            return True

        douyin_logger.error(_msg("😵", "“完成编辑”按钮是灰的，先把弹窗关掉"))
        cancel_button = page.locator('button:has-text("取消")')
        if await cancel_button.count():
            await cancel_button.click()
        else:
            close_button = page.locator(".semi-modal-close")
            await close_button.click()
        await page.wait_for_selector(".semi-modal-content", state="hidden", timeout=5000)
        return False

    async def set_product_link(self, page: Page, product_link: str, product_title: str):
        await page.wait_for_timeout(2000)
        try:
            await page.wait_for_selector("text=添加标签", timeout=10000)
            dropdown = page.get_by_text("添加标签").locator("..").locator("..").locator("..").locator(".semi-select").first
            if not await dropdown.count():
                douyin_logger.error(_msg("😵", "没找到标签下拉框"))
                return False
            douyin_logger.debug(_msg("🧍", "找到标签下拉框，准备选择“购物车”"))
            await dropdown.click()
            await page.wait_for_selector('[role="listbox"]', timeout=5000)
            await page.locator('[role="option"]:has-text("购物车")').click()
            douyin_logger.debug(_msg("🥳", "已经选中“购物车”"))

            await page.wait_for_selector('input[placeholder="粘贴商品链接"]', timeout=5000)
            input_field = page.locator('input[placeholder="粘贴商品链接"]')
            await input_field.fill(product_link)
            douyin_logger.debug(_msg("🔗", f"商品链接已经填好了: {product_link}"))

            add_button = page.locator('span:has-text("添加链接")')
            button_class = await add_button.get_attribute("class")
            if "disable" in button_class:
                douyin_logger.error(_msg("😵", "“添加链接”按钮现在点不了"))
                return False
            await add_button.click()
            douyin_logger.debug(_msg("🥳", "已点击“添加链接”按钮"))

            await page.wait_for_timeout(2000)
            error_modal = page.locator("text=未搜索到对应商品")
            if await error_modal.count():
                confirm_button = page.locator('button:has-text("确定")')
                await confirm_button.click()
                douyin_logger.error(_msg("😢", "这个商品链接无效"))
                return False

            if not await self.handle_product_dialog(page, product_title):
                return False

            douyin_logger.debug(_msg("🥳", "商品链接设置好了"))
            return True
        except Exception as e:
            douyin_logger.error(_msg("😢", f"设置商品链接时出错: {str(e)}"))
            return False

    async def set_self_declaration(self, page: Page, declaration: str) -> bool:
        """抖音「自主声明」：打开声明弹窗 → 单选声明类型 → 确定。

        真实弹窗（用户 F12 实测）：header「请选择声明类型（单选）」，选项为
        label.semi-radio 内 span.semi-radio-addon 文本，「内容由AI生成」与
        「内容为转载信息」「内容为个人观点或见解」等并列；底部 footer 的
        semi-button-primary =「确定」。

        入口/弹窗异步渲染；且填完话题后残留的 mention-wrapper/semi-portal 浮层会盖住入口，
        必须先清浮层再点。失败返回 False。

        Args:
            declaration: 声明类型文本（调用方显式传入）
        """
        try:
            # 清掉会遮挡入口的浮层（话题下拉/引导层），并让输入框失焦
            await self._clear_blocking_overlays(page)

            # 入口：点开声明弹窗（多个候选文案，native 仅作兜底）
            entry = None
            for etext in ["请选择自主声明", "请选择声明类型", "添加自主声明", "自主声明", "作品声明"]:
                cand = page.get_by_text(etext).first
                if await cand.count():
                    entry = cand
                    break
            if entry is not None:
                try:
                    await entry.scroll_into_view_if_needed(timeout=3000)
                except Exception:
                    pass
                try:
                    await entry.click(timeout=6000)
                except Exception:
                    await _native_click(page, entry)
                await page.wait_for_timeout(1200)

            # 弹窗：header「请选择声明类型（单选）」
            dialog = page.locator(".semi-modal-content").filter(has_text="请选择声明类型").first
            if await dialog.count() == 0:
                dialog = page.locator(".semi-modal-body").filter(has_text="请选择声明类型").first
            if await dialog.count() == 0:
                douyin_logger.warning(_msg("🧾", "自主声明弹窗未打开，声明未设置"))
                return False
            await dialog.first.wait_for(state="visible", timeout=6000)

            # 选项：label.semi-radio 内 span.semi-radio-addon 精确匹配
            option = dialog.locator("label.semi-radio").filter(
                has=page.locator(f'.semi-radio-addon:text-is("{declaration}")')
            ).first
            if await option.count() == 0:
                option = dialog.locator("label.semi-radio").filter(has_text=declaration).first
            if await option.count():
                radio = option.locator('input[type="radio"]')
                if not await radio.is_checked():
                    try:
                        await option.click(timeout=6000)
                    except Exception:
                        await _native_click(page, option)
                if not await radio.is_checked():
                    raise RuntimeError(f"声明选项「{declaration}」未成功选中")
            else:
                await dialog.get_by_text(declaration, exact=True).first.click(timeout=6000, force=True)
            await page.wait_for_timeout(400)

            # 确定：footer 的 primary 按钮
            confirm_btn = dialog.locator("button.semi-button-primary").filter(has_text="确定").first
            if await confirm_btn.count() == 0:
                confirm_btn = dialog.get_by_role("button", name="确定").first
            if await confirm_btn.count() == 0:
                confirm_btn = page.get_by_role("button", name="确定").first
            try:
                await confirm_btn.click(timeout=6000)
            except Exception:
                await _native_click(page, confirm_btn)
            try:
                await dialog.first.wait_for(state="hidden", timeout=6000)
            except Exception:
                pass
            douyin_logger.success(_msg("🧾", f"自主声明已选择「{declaration}」"))
            return True
        except Exception as exc:
            douyin_logger.warning(_msg("🧾", f"自主声明设置失败：{exc}"))
            return False

    async def select_bgm(self, page: Page, bgm_name: str) -> bool:
        """为图文发布选择 BGM：可选增强功能，搜索无结果或异常均跳过不中断发布。"""
        try:
            # 点击「选择音乐」按钮
            music_entry = page.locator('text="选择音乐"').nth(1)
            if not await music_entry.count():
                music_entry = page.locator('text="选择音乐"').first
            await music_entry.wait_for(state="visible", timeout=10000)
            await music_entry.click()

            # 等待侧边栏出现并搜索
            sidesheet = page.locator(".semi-sidesheet-content").first
            await sidesheet.wait_for(state="visible", timeout=8000)
            search_input = sidesheet.locator('input.semi-input[placeholder="搜索音乐"]').first
            await search_input.wait_for(state="visible", timeout=5000)
            await search_input.fill(bgm_name)
            await search_input.press("Enter")

            # 等待搜索结果
            await asyncio.sleep(2)
            first_card = sidesheet.locator(".card-container-tmocjc").first
            try:
                await first_card.wait_for(state="visible", timeout=8000)
            except Exception:
                douyin_logger.warning(_msg("🎵", f"音乐「{bgm_name}」搜索结果为空，跳过"))
                await self._close_music_sidesheet(page)
                return False

            # 打印找到的音乐名称
            try:
                song_name_el = first_card.locator(".song-name-oRge4d").first
                if await song_name_el.count():
                    song_name = await song_name_el.inner_text()
                    douyin_logger.info(_msg("🎵", f"找到了: {song_name}"))
            except Exception:
                pass

            # JS 点击「使用」（按钮 visibility:hidden，普通 click 无效）
            apply_btn = first_card.locator(".apply-btn-LUPP0D").first
            await apply_btn.evaluate("el => el.click()")
            douyin_logger.info(_msg("🥳", f"BGM「{bgm_name}」已应用"))

            # 等待侧边栏关闭，超时则手动关闭
            try:
                await sidesheet.wait_for(state="hidden", timeout=5000)
            except Exception:
                await self._close_music_sidesheet(page)

            return True
        except Exception as exc:
            douyin_logger.warning(_msg("🎵", f"添加 BGM 时出错，跳过该步骤继续发布：{exc}"))
            try:
                await self._close_music_sidesheet(page)
            except Exception:
                pass
            return False

    async def _close_music_sidesheet(self, page: Page) -> None:
        try:
            close_btn = page.locator(".semi-sidesheet-close").first
            if await close_btn.count() and await close_btn.is_visible():
                await close_btn.click()
                await asyncio.sleep(1)
        except Exception:
            pass


class DouYinVideo(DouYinBaseUploader):
    def __init__(
        self,
        title,
        file_path,
        tags,
        publish_date: datetime | int,
        account_file,
        thumbnail_landscape_path=None,
        productLink="",
        productTitle="",
        thumbnail_portrait_path=None,
        desc: str | None = None,
        collection_name: str | None = None,
        publish_strategy: str = DOUYIN_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        declaration: str | None = None,
        allow_download: str | None = None,
    ):
        super().__init__(
            publish_date=publish_date,
            account_file=account_file,
            publish_strategy=publish_strategy,
            debug=debug,
            headless=headless,
        )
        self.title = title
        self.file_path = file_path
        self.tags = tags
        self.thumbnail_landscape_path = thumbnail_landscape_path
        self.thumbnail_portrait_path = thumbnail_portrait_path
        self.productLink = productLink
        self.productTitle = productTitle
        self.desc = desc or ""
        self.collection_name = collection_name
        self.allow_download = allow_download
        self.declaration = declaration.strip() if declaration and declaration.strip() else None

    async def apply_self_declaration(self, page: Page) -> None:
        if not self.declaration:
            return
        if not await self.set_self_declaration(page, self.declaration):
            raise RuntimeError(f"自主声明「{self.declaration}」设置失败，拒绝继续发布")

    async def apply_collection(self, page: Page) -> None:
        """在发布表单页"添加合集"区选择目标合集（Semi Design select，字节组件库）。

        结构与快手（Ant Design）不同：合集名是纯文本 span.option-title-*，无 label 属性，
        用文本精确匹配。触发器用专属 class .select-collection-* 定位（页面唯一，第一级
        "合集/系列"类型下拉与此无关，不会误选）。找不到匹配合集时按 Escape 收起下拉，
        保持未选状态直接发布（界面允许留空，不阻断主发布流程）。
        """
        if not self.collection_name:
            return
        try:
            # 关键修复：填完话题后残留的话题/@提及下拉(publish-mention-wrapper)及 semi-portal
            # 浮层盖在"添加合集"下拉上，普通 click 全点在遮罩上→超时→归集被跳过。先清浮层再点。
            await self._clear_blocking_overlays(page)

            trigger = page.locator('[class*="select-collection-"]').first
            if await trigger.count() == 0:
                douyin_logger.warning(_msg("😵", "未找到\"添加合集\"下拉框，跳过归集"))
                return
            selection = trigger.locator(".semi-select-selection")
            try:
                await selection.click(timeout=5000)
            except Exception:
                await self._clear_blocking_overlays(page)
                await _native_click(page, selection)
            await page.wait_for_timeout(800)

            option = page.locator(".semi-select-option.collection-option").filter(
                has=page.locator(f'[class*="option-title-"]:text-is("{self.collection_name}")')
            )
            if await option.count() == 0:
                douyin_logger.warning(
                    _msg("😵", f"合集下拉框未找到「{self.collection_name}」，跳过归集，保持未选状态")
                )
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
                return

            try:
                await option.first.click(timeout=5000)
            except Exception:
                await _native_click(page, option.first)
            await page.wait_for_timeout(500)
            douyin_logger.success(_msg("🥳", f"已选择合集：{self.collection_name}"))
        except Exception as exc:
            douyin_logger.warning(_msg("😵", f"选择合集失败，跳过归集继续发布: {exc}"))
            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass

    async def _submit_sms_verify_code(self, page: Page, sms_input, code: str, code_file: str) -> bool:
        douyin_logger.info(_msg("✍️", f"已获取验证码，准备填入: {code}"))
        await sms_input.click()
        await sms_input.fill(code)
        douyin_logger.info(_msg("✅", "验证码已填入输入框"))
        await page.wait_for_timeout(500)

        verify_btn = page.locator('div.uc-ui-verify_sms-verify_button:has-text("验证")').first
        if await verify_btn.count() and await verify_btn.is_visible():
            try:
                await verify_btn.click(force=True)
                douyin_logger.success(_msg("✅", "已点击「验证」按钮(force)"))
            except Exception:
                await page.eval_on_selector('div.uc-ui-verify_sms-verify_button', 'el => el.click()')
                douyin_logger.success(_msg("✅", "已点击「验证」按钮(JS)"))
        else:
            verify_by_text = page.get_by_text("验证", exact=True).first
            if await verify_by_text.count():
                await verify_by_text.click(force=True)
                douyin_logger.success(_msg("✅", "已点击「验证」按钮(text)"))
            else:
                douyin_logger.warning(_msg("⚠️", "未找到验证按钮，尝试按Enter"))
                await page.keyboard.press("Enter")

        if os.path.exists(code_file):
            os.remove(code_file)
            douyin_logger.info(_msg("🧹", "验证码文件已清理"))

        await page.wait_for_timeout(3000)
        douyin_logger.info(_msg("🔄", "验证码处理完成，继续发布流程"))
        return True

    async def validate_upload_args(self):
        await self.validate_base_args()
        if not self.title or not str(self.title).strip():
            raise ValueError("视频模式下，title 是必须的")

        self.file_path = str(self.validate_video_file(self.file_path))
        if self.thumbnail_landscape_path:
            self.thumbnail_landscape_path = str(self.validate_image_file(self.thumbnail_landscape_path))
        if self.thumbnail_portrait_path:
            self.thumbnail_portrait_path = str(self.validate_image_file(self.thumbnail_portrait_path))

    async def handle_upload_error(self, page):
        upload_input = page.locator('div.progress-div [class^="upload-btn-input"]').first
        if not await upload_input.count():
            raise RuntimeError("抖音显示上传失败，但页面中未找到重选视频的文件控件")
        douyin_logger.info(_msg("🔁", f"正在重新选择本地视频：{Path(self.file_path).name}"))
        await upload_input.set_input_files(self.file_path, timeout=15000)
        douyin_logger.info(_msg("🔁", "已将本地视频重新交给抖音上传控件"))

    @staticmethod
    def _upload_request_host(request):
        url = urlsplit(request.url)
        host = url.hostname or ""
        if request.method in {"POST", "PUT", "PATCH"} and re.search(
            r"upload|(?:^|[.\-/])tos(?:[.\-/]|$)", host + url.path, re.I,
        ):
            return host
        return None

    def _log_upload_request_failure(self, request):
        host = self._upload_request_host(request)
        if host:
            error = re.search(r"net::ERR_[A-Z_]+", request.failure or "")
            douyin_logger.warning(_msg("⚠️", f"上传请求失败（{host}）：{error.group() if error else '网络请求中断'}"))

    def _log_upload_response(self, response):
        host = self._upload_request_host(response.request)
        if not host:
            return
        seen = getattr(self, "_logged_upload_responses", set())
        response_key = (host, response.status)
        if response_key in seen:
            return
        seen.add(response_key)
        self._logged_upload_responses = seen
        if response.status >= 400:
            douyin_logger.warning(_msg("⚠️", f"上传服务 {host} 返回 HTTP {response.status}"))
        else:
            douyin_logger.info(_msg("📡", f"上传服务 {host} 首次响应 HTTP {response.status}"))

    @staticmethod
    async def _read_upload_progress(page: Page) -> str:
        indicators = page.locator('div.progress-div, progress, [role="progressbar"]').filter(visible=True)
        try:
            statuses = await asyncio.wait_for(
                indicators.evaluate_all(r"""elements => elements.slice(0, 8).flatMap(el => {
                    const percent = el.matches('progress') && el.hasAttribute('value')
                        ? Math.round(el.value / el.max * 100) : el.getAttribute('aria-valuenow');
                    const parts = (el.innerText || '').match(
                        /\d{1,3}(?:\.\d+)?\s*%|正在上传|上传中|上传失败|上传超时|上传完成|转码中|处理中/g
                    ) || [];
                    if (percent !== null && /^\d{1,3}(\.\d+)?$/.test(String(percent))) {
                        parts.push(percent + '%');
                    }
                    return parts;
                })"""),
                timeout=3,
            )
        except asyncio.TimeoutError:
            return "浏览器未能及时返回页面进度"
        return "、".join(dict.fromkeys(statuses)) or "页面未显示可读取的百分比或处理状态"

    async def wait_for_video_upload(self, page: Page) -> None:
        complete = (
            page.locator('[class^="long-card"] div:has-text("重新上传")')
            .or_(page.get_by_text("视频上传成功", exact=True))
            .or_(page.locator("div.progress-div").get_by_text("上传完成", exact=True))
            .filter(visible=True).first
        )
        failure = page.locator('div.progress-div > div:has-text("上传失败")').filter(visible=True).first
        retries = 0
        clock = asyncio.get_running_loop().time
        started = last_log = clock()
        deadline = started + DOUYIN_VIDEO_UPLOAD_TIMEOUT
        while clock() < deadline:
            try:
                failed = await asyncio.wait_for(failure.is_visible(), timeout=5)
            except asyncio.TimeoutError:
                # 页面仍可能在上传大文件或浏览器暂时繁忙；一次状态查询超时
                # 不代表上传失败，继续使用总上传期限轮询。
                failed = False
                finished = False
            else:
                if failed:
                    finished = False
                else:
                    try:
                        finished = await asyncio.wait_for(complete.is_visible(), timeout=5)
                    except asyncio.TimeoutError:
                        finished = False
            if failed:
                reason = " ".join((await failure.inner_text(timeout=3000)).split())[:240] or "上传失败"
                if retries >= DOUYIN_VIDEO_UPLOAD_RETRIES:
                    raise RuntimeError(f"抖音视频上传重试后仍失败，未点击发布。平台提示：{reason}")
                retries += 1
                douyin_logger.warning(_msg("⚠️", f"抖音提示：{reason}，开始第 {retries} 次上传重试"))
                await self.handle_upload_error(page)
                # Wait for the old error to clear before judging the new attempt.
                try:
                    await failure.wait_for(state="hidden", timeout=8000)
                except PlaywrightTimeoutError:
                    raise RuntimeError(f"抖音重新上传后仍显示错误，未点击发布。平台提示：{reason}") from None
            elif finished:
                douyin_logger.success(_msg("🥳", "视频已经传完啦"))
                return

            now = clock()
            if now - last_log >= 15:
                progress = await self._read_upload_progress(page)
                douyin_logger.info(_msg("⏳", f"已等候 {int(now - started)} 秒，上传状态：{progress}"))
                last_log = now
            await asyncio.sleep(min(2, max(0, deadline - now)))
        progress = await self._read_upload_progress(page)
        raise TimeoutError(f"等待抖音视频上传超过 {DOUYIN_VIDEO_UPLOAD_TIMEOUT} 秒，未点击发布。页面状态：{progress}")

    async def handle_auto_video_cover(self, page):
        if await page.get_by_text("请设置封面后再发布").first.is_visible():
            douyin_logger.info(_msg("🧍", "发布前还得先把封面弄好"))
            recommend_cover = page.locator('[class^="recommendCover-"]').first
            if await recommend_cover.count():
                douyin_logger.info(_msg("🏃", "去选第一个推荐封面"))
                try:
                    await recommend_cover.click()
                    await asyncio.sleep(1)
                    confirm_text = "是否确认应用此封面？"
                    if await page.get_by_text(confirm_text).first.is_visible():
                        douyin_logger.info(_msg("🪟", f"弹出确认框了: {confirm_text}"))
                        await page.get_by_role("button", name="确定").click()
                        douyin_logger.info(_msg("🥳", "推荐封面已经应用"))
                        await asyncio.sleep(1)
                    douyin_logger.info(_msg("🥳", "封面选择流程完成"))
                    return True
                except Exception as e:
                    douyin_logger.warning(_msg("😵", f"推荐封面没选成功: {e}"))
        return False

    async def set_thumbnail(self, page: Page):
        if not self.thumbnail_landscape_path and not self.thumbnail_portrait_path:
            return

        douyin_logger.info(_msg("🏃", "正在设置视频封面"))
        # 先清掉 shepherd 新手引导浮层，否则它会拦截封面点击导致弹窗打不开
        await page.evaluate(
            "() => document.querySelectorAll('.shepherd-element,.shepherd-modal-overlay-container').forEach(e=>e.remove())"
        )

        cover_area = page.locator('[class*="cover-"]').filter(has=page.locator("img")).first
        if not await cover_area.count():
            cover_area = page.locator('[class*="cover"]').first

        # 打开封面弹窗：抖音组件对普通/force click 常静默无效（和"完成"按钮同病），
        # 统一用 _native_click 派发完整原生事件序列；点后校验弹窗是否出现，没出现就重试。
        cover_locator_str = 'div.dy-creator-content-modal'
        cover_locator = page.locator(cover_locator_str).first
        opened = False
        # 刚上传完页面还在过渡，先等封面区渲染稳定，去掉"页面没稳就点空"这个诱因
        try:
            await cover_area.wait_for(state="visible", timeout=8000)
        except Exception:
            pass
        await page.wait_for_timeout(1500)
        for attempt in range(5):
            # hover 若干次，等「编辑封面/选择封面」入口真正浮现，避免回退到封面区中心点空
            trigger = None
            trigger_txt = "封面区域"
            for _ in range(3):
                try:
                    await cover_area.hover(force=True)
                    await page.wait_for_timeout(600)
                except Exception:
                    pass
                for txt in ["编辑封面", "选择封面", "设置封面"]:
                    t = page.get_by_text(txt, exact=True).first
                    if await t.count() and await t.is_visible():
                        trigger, trigger_txt = t, txt
                        break
                if trigger is not None:
                    break
            if trigger is None:
                trigger = cover_area
            # 每轮都用 _native_click（force click 对抖音自定义组件常静默失效，白耗时间）
            await _native_click(page, trigger)
            douyin_logger.info(_msg("🖼️", f"已点「{trigger_txt}」尝试打开封面弹窗(第{attempt + 1}次)"))
            try:
                await page.wait_for_selector(cover_locator_str, timeout=5000)
                opened = True
                break
            except Exception:
                continue
        if not opened:
            douyin_logger.warning(_msg("⚠️", "封面弹窗打不开，跳过自定义封面继续发布（交给推荐封面兜底）"))
            return

        await page.wait_for_timeout(1500)

        # 封面弹窗内有两个 input.semi-upload-hidden-input（各自还带一个 -replace 兄弟）：
        #   ① 左侧「生成参考图」(AI封面参考图)——drag 区是 semi-upload-drag-area-custom，只有个 + 图标；
        #   ② 帧选择区「上传封面」——drag 区含 .semi-upload-drag-area-main-text「点击上传文件或拖拽…」。
        # 旧代码用 .first 取到了①，封面被塞进 AI 参考图槽→真封面没设上、检测/AI生成一直转，
        # 「完成」永远关不掉弹窗→挡住发布→超时（用户 F12 实测的真根因）。
        # 改为按 main-text 拖拽区精确定位②的上传 input，取不到再 .last 兜底。
        cover_upload = cover_locator.locator(
            '.semi-upload:has(.semi-upload-drag-area-main-text) input.semi-upload-hidden-input'
        ).first
        if await cover_upload.count() == 0:
            cover_upload = cover_locator.locator("input.semi-upload-hidden-input").last

        if self.thumbnail_portrait_path:
            # 弹窗默认就在“设置竖封面”页；防御性点一下 tab（已激活则忽略）
            try:
                await cover_locator.get_by_text("设置竖封面", exact=True).first.click(timeout=3000)
                await page.wait_for_timeout(800)
            except Exception:
                pass
            await cover_upload.set_input_files(self.thumbnail_portrait_path)
            await page.wait_for_timeout(3000)
            douyin_logger.info(_msg("🖼️", "竖版封面已上传到预览"))
        elif self.thumbnail_landscape_path:
            try:
                await cover_locator.get_by_text("设置横封面", exact=True).first.click(timeout=3000)
                await page.wait_for_timeout(800)
            except Exception:
                pass
            await cover_upload.set_input_files(self.thumbnail_landscape_path)
            await page.wait_for_timeout(3000)
            douyin_logger.info(_msg("🖼️", "横版封面已上传到预览"))

        # ── 等"完成"按钮解禁：封面图处理完成前，"完成"是 semi-button-disabled，点了无效 ──
        def _finish_btn():
            return cover_locator.get_by_role("button", name="完成", exact=True).first

        for _ in range(30):  # 最多 ~15s 等图片处理、按钮解禁
            try:
                b = _finish_btn()
                if await b.count():
                    cls = await b.get_attribute("class") or ""
                    if "semi-button-disabled" not in cls:
                        break
            except Exception:
                pass
            await page.wait_for_timeout(500)

        # ── 点"完成"并验证弹窗真正 detach ──
        # 抖音自定义组件普通 click 可能不抛异常也不生效，所以每轮点后都校验弹窗是否消失：
        # 消失才算成功；否则升级 _native_click、处理可能的二次确认、最后 Esc 兜底。
        closed = False
        for attempt in range(4):
            btn = _finish_btn()
            if not await btn.count():
                btn = cover_locator.locator("button.semi-button").filter(has_text="完成").first
            if await btn.count() and await btn.is_visible():
                try:
                    await btn.click(timeout=4000)
                except Exception:
                    pass
                await page.wait_for_timeout(1500)
                if await cover_locator.count() == 0:
                    closed = True
                    break
                # 普通点没关掉 → 派发完整原生事件序列
                await _native_click(page, btn)
                await page.wait_for_timeout(1500)
                if await cover_locator.count() == 0:
                    closed = True
                    break

            # 点"完成"后抖音可能弹二次确认（如未设横封面时问"确定完成？"）→ 点确认类按钮
            for cname in ["确定", "确认", "仍然完成", "仍要完成", "继续"]:
                confirm = page.locator(".semi-modal-content").get_by_role("button", name=cname, exact=True).first
                if await confirm.count() and await confirm.is_visible():
                    await _native_click(page, confirm)
                    await page.wait_for_timeout(1500)
                    break
            if await cover_locator.count() == 0:
                closed = True
                break

            # 仍没关掉：Esc 兜底后再验证一次
            douyin_logger.debug(_msg("🖼️", f"封面「完成」后弹窗未关，重试(第{attempt + 1}次)"))
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(1000)
            if await cover_locator.count() == 0:
                closed = True
                break

        if closed:
            douyin_logger.info(_msg("🥳", "视频封面设置完成，弹窗已关闭"))
        else:
            douyin_logger.warning(_msg("⚠️", "封面弹窗未能关闭，可能挡住自主声明/发布"))


    async def upload(self, playwright: Playwright) -> None:
        douyin_logger.info(_msg("🧍", "先检查 cookie、视频文件、封面和发布时间"))
        await self.validate_upload_args()
        douyin_logger.info(_msg("🥳", "上传前检查通过"))

        browser = await playwright.chromium.launch(headless=self.headless, channel="chromium", timeout=12000, args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        try:
            await self._upload_video_in_browser(browser)
        finally:
            close_task = asyncio.create_task(browser.close())
            try:
                done, _ = await asyncio.wait({close_task}, timeout=12)
                if not done:
                    # Do not cancel Playwright's close RPC: cancellation can
                    # leave its protocol future unobserved during shutdown.
                    close_task.add_done_callback(
                        lambda task: task.exception() if not task.cancelled() else None
                    )
                    douyin_logger.warning(_msg("⚠️", "关闭抖音上传浏览器超过 12 秒，后台继续清理"))
                else:
                    close_task.result()
            except Exception as exc:
                douyin_logger.warning(_msg("⚠️", f"关闭抖音上传浏览器失败（{type(exc).__name__}）"))

    async def _upload_video_in_browser(self, browser):
        context = await browser.new_context(
            storage_state=f"{self.account_file}",
            permissions=["geolocation"],
        )
        context = await set_init_script(context)

        page = await self.open_upload_page(context)
        video_path = Path(self.file_path)
        size_mib = video_path.stat().st_size / 1024 ** 2
        douyin_logger.info(_msg("🏃", f"开始上传视频：{video_path.name}（{size_mib:.1f} MiB）"))
        upload_input = page.locator(DOUYIN_UPLOAD_INPUT).first
        page.on("requestfailed", self._log_upload_request_failure)
        page.on("response", self._log_upload_response)
        await upload_input.set_input_files(self.file_path)

        try:
            await page.wait_for_url(
                re.compile(r"^https://creator\.douyin\.com/creator-micro/content/(?:publish|post/video)(?:$|[/?#])"),
                timeout=120000,
            )
        except PlaywrightTimeoutError as exc:
            raise RuntimeError("选中文件后 120 秒内未进入抖音发布页，未点击发布") from exc
        douyin_logger.info(_msg("⏳", "已进入抖音视频发布地址，等待页面渲染和视频上传"))
        try:
            await page.locator("#root > *").first.wait_for(state="attached", timeout=30000)
        except PlaywrightTimeoutError as exc:
            fields = await _douyin_form_diagnostics(page)
            raise RuntimeError(f"抖音发布页进入后 30 秒仍未渲染，未点击发布。页面输入控件：{fields}") from exc

        douyin_logger.info(_msg("⏳", "发布页已渲染，正在等待抖音确认视频上传完成"))
        await self.wait_for_video_upload(page)
        page.remove_listener("requestfailed", self._log_upload_request_failure)
        page.remove_listener("response", self._log_upload_response)

        douyin_logger.info(_msg("✍️", "开始填标题、描述和话题"))
        await self.fill_title_and_description(page, self.title, self.desc, self.tags)
        douyin_logger.info(_msg("🏷️", f"一共贴了 {len(self.tags)} 个话题"))

        if self.productLink and self.productTitle:
            douyin_logger.info(_msg("🛒", "正在设置商品链接"))
            await self.set_product_link(page, self.productLink, self.productTitle)
            douyin_logger.info(_msg("🥳", "商品链接设置完成"))

        clock = asyncio.get_running_loop().time

        async def run_stage(name, operation, timeout):
            started = clock()
            douyin_logger.info(_msg("⏳", f"正在{name}，最多等待 {timeout} 秒"))
            try:
                await asyncio.wait_for(operation, timeout=timeout)
            except (asyncio.TimeoutError, PlaywrightTimeoutError) as exc:
                raise RuntimeError(f"{name}超时，未点击发布") from exc
            douyin_logger.info(_msg("✅", f"{name}完成，耗时 {clock() - started:.1f} 秒"))

        if self.declaration:
            await run_stage("设置自主声明", self.apply_self_declaration(page), 60)
        if self.allow_download is not None:
            await run_stage("设置下载权限", set_video_download(page, self.allow_download, douyin_logger), 30)

        # 先归集：此时尚未打开封面弹窗，避免 dy-creator-content-portal 封面浮层拦截合集下拉
        # （实测：封面弹窗在 headless 下常滞留"检测中"未关闭，会盖住"添加合集"下拉）
        if self.collection_name:
            await run_stage("设置合集", self.apply_collection(page), 45)

        # 再设封面（放最后，关掉弹窗，避免残留浮层挡住发布按钮）
        if self.thumbnail_landscape_path or self.thumbnail_portrait_path:
            await run_stage("设置视频封面", self.set_thumbnail(page), 120)

        async def set_distribution_switch():
            third_part_element = '[class^="info"] > [class^="first-part"] div div.semi-switch'
            switch = page.locator(third_part_element).first
            if await switch.count() and "semi-switch-checked" not in (await switch.get_attribute("class") or ""):
                await switch.locator("input.semi-switch-native-control").click(timeout=8000)

        await run_stage("检查分发开关", set_distribution_switch(), 15)

        if self.publish_strategy == DOUYIN_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
            await run_stage("设置定时发布时间", self.set_schedule_time_douyin(page, self.publish_date), 30)

        try:
            await asyncio.wait_for(self._submit_video(page), timeout=DOUYIN_PUBLISH_CONFIRM_TIMEOUT)
        except asyncio.TimeoutError as exc:
            path = urlsplit(page.url).path
            raise RuntimeError(
                f"抖音发布确认超过 {DOUYIN_PUBLISH_CONFIRM_TIMEOUT} 秒（页面路径：{path}）。"
                "请先在作品管理核对，再决定是否重试"
            ) from exc

        await context.storage_state(path=self.account_file)
        douyin_logger.success(_msg("🥳", "cookie 更新完毕"))
        await asyncio.sleep(2)
        await context.close()

    async def _submit_video(self, page: Page) -> None:
        sms_prompt_logged = False
        publish_clicked = False
        clock = asyncio.get_running_loop().time
        started = clock()
        douyin_logger.info(_msg("⏳", f"正在等待抖音发布按钮，确认限时 {DOUYIN_PUBLISH_CONFIRM_TIMEOUT} 秒"))
        while True:
            try:
                # 移除会拦截发布按钮点击的新手引导/话题下拉浮层
                await page.evaluate(
                    "() => { document.querySelectorAll('.shepherd-element, .shepherd-modal-overlay-container, [class*=\"mention-wrapper\"]').forEach(e => e.remove()); }"
                )
                # 检测并处理短信验证码弹窗
                sms_input = page.locator('input[placeholder*="验证码"], input[type="tel"], input[placeholder*="短信"], input[placeholder*="手机号"]').first
                if await sms_input.count() and await sms_input.is_visible():
                    douyin_logger.warning(_msg("📱", "检测到短信验证码弹窗"))
                    # 点击「获取验证码」按钮（仅首次）
                    get_code_btn = page.get_by_text("获取验证码").first
                    if await get_code_btn.count() and await get_code_btn.is_visible():
                        await get_code_btn.click()
                        douyin_logger.info(_msg("📤", "已点击「获取验证码」，请查看手机短信"))
                    code_file = os.path.join(BASE_DIR, "verify_code.txt")
                    code = await _read_verify_code(code_file)
                    if code:
                        sms_prompt_logged = False
                        await self._submit_sms_verify_code(page, sms_input, code, code_file)
                    elif not sms_prompt_logged:
                        douyin_logger.warning(_msg("⏳", f"等待验证码输入；可在交互终端直接输入，或写入文件: {code_file}"))
                        sms_prompt_logged = True

                # ── 正常发布流程 ──
                publish_button = page.get_by_role("button", name="发布", exact=True)
                if not publish_clicked and await publish_button.count():
                    douyin_logger.info(_msg("📤", "正在点击抖音发布按钮"))
                    await publish_button.click(force=True, timeout=8000)
                    publish_clicked = True
                    douyin_logger.info(_msg("📤", f"已点击发布，耗时 {clock() - started:.1f} 秒，正在等待抖音确认"))
                await page.wait_for_url(
                    DOUYIN_PUBLISH_RESULT_URL, wait_until="commit", timeout=3000,
                )
                douyin_logger.success(_msg("🥳", f"视频发布成功，发布阶段耗时 {clock() - started:.1f} 秒"))
                return
            except PlaywrightTimeoutError:
                if await self.handle_auto_video_cover(page):
                    publish_clicked = False
                    douyin_logger.info(_msg("🖼️", "抖音要求设置封面，已应用封面后继续"))
                await asyncio.sleep(0.5)

    async def douyin_upload_video(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)

    async def main(self):
        await self.douyin_upload_video()


class DouYinNote(DouYinBaseUploader):
    def __init__(
        self,
        image_paths,
        note,
        tags,
        publish_date: datetime | int,
        account_file,
        title: str | None = None,
        publish_strategy: str = DOUYIN_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        bgm: str = "",
        declaration: str | None = None,
    ):
        super().__init__(
            publish_date=publish_date,
            account_file=account_file,
            publish_strategy=publish_strategy,
            debug=debug,
            headless=headless,
        )
        self.image_paths = image_paths
        self.note = note or ""
        self.title = title or (self.note[:30] if self.note else "")
        self.tags = tags or []
        self.bgm = bgm or ""
        self.declaration = declaration.strip() if declaration and declaration.strip() else None

    async def apply_self_declaration(self, page: Page) -> None:
        if not self.declaration:
            return
        if not await self.set_self_declaration(page, self.declaration):
            raise RuntimeError(f"自主声明「{self.declaration}」设置失败，拒绝继续发布")

    async def validate_upload_args(self):
        await self.validate_base_args()
        if not self.title or not str(self.title).strip():
            raise ValueError("图文模式下，title 是必须的")

        if len(self.title) > 20:
            raise ValueError(f"标题不能超过20字符，当前: {len(self.title)}字符")

        if not self.image_paths:
            raise ValueError("图文模式下，图片是必须的")

        if isinstance(self.image_paths, (str, Path)):
            self.image_paths = [self.image_paths]

        if len(self.image_paths) > 35:
            raise ValueError("图文模式下最多只支持上传 35 张图片")

        note_len = len(self.note) if self.note else 0
        if note_len > 1000:
            raise ValueError(f"正文不能超过1000字符，当前: {note_len}字符")

        normalized_image_paths = []
        for image_path in self.image_paths:
            normalized_image_paths.append(str(self.validate_image_file(image_path)))
        self.image_paths = normalized_image_paths

    async def upload_note_content(self, page: Page) -> None:
        douyin_logger.info(_msg("🏃", f"开始上传图文，共 {len(self.image_paths)} 张图片"))
        douyin_logger.info(_msg("🔀", "正在切换到图文发布"))
        await page.get_by_text("发布图文", exact=True).click()
        await page.wait_for_timeout(1000)

        douyin_logger.info(_msg("📤", "正在上传图片"))
        await page.locator("div[class^='container'] input[accept*='image']").set_input_files(self.image_paths)

        while True:
            try:
                await page.wait_for_url(
                    "**/creator-micro/content/post/image?**",
                    timeout=3000,
                )
                douyin_logger.info(_msg("🥳", "已经进入图文发布页面"))
                break
            except Exception:
                douyin_logger.debug(_msg("🧍", "还在等图片上传完成"))
                await asyncio.sleep(0.5)

        await asyncio.sleep(1)
        douyin_logger.info(_msg("✍️", "开始填标题、描述和话题"))
        await self.fill_title_and_description(page, self.title, self.note, self.tags)
        title_len = len(self.title) if self.title else 0
        tags_text = " ".join(f"#{t}" for t in self.tags) if self.tags else ""
        desc_and_tags_len = len(self.note or "") + (len(tags_text) + 2 if self.tags else 0)
        douyin_logger.info(_msg("📝", f"标题总字数: {title_len}，描述+话题总字数: {desc_and_tags_len}"))
        douyin_logger.info(_msg("🏷️", f"一共贴了 {len(self.tags)} 个话题"))

        if self.bgm:
            await self.select_bgm(page, self.bgm)

        if self.declaration:
            douyin_logger.info(_msg("🧾", f"正在设置图文自主声明：{self.declaration}"))
            await self.apply_self_declaration(page)

        if self.publish_strategy == DOUYIN_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
            await self.set_schedule_time_douyin(page, self.publish_date)

        while True:
            try:
                publish_button = page.get_by_role("button", name="发布", exact=True)
                if await publish_button.count():
                    await publish_button.click()
                await page.wait_for_url(
                    "**/creator-micro/content/manage?enter_from=publish**",
                    timeout=3000,
                )
                douyin_logger.success(_msg("🥳", "图文发布成功"))
                break
            except Exception:
                douyin_logger.info(_msg("🏃", "正在确认发布结果图文"))
                await asyncio.sleep(0.5)

    async def upload(self, playwright: Playwright) -> None:
        douyin_logger.info(_msg("🧍", "先检查 cookie、图片和发布时间"))
        await self.validate_upload_args()
        douyin_logger.info(_msg("🥳", "图文上传前检查通过"))

        browser = await playwright.chromium.launch(headless=self.headless, channel="chromium", timeout=12000, args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
        try:
            context = await browser.new_context(
                storage_state=f"{self.account_file}",
                permissions=["geolocation"],
            )
            context = await set_init_script(context)
            page = await self.open_upload_page(context)
            await self.upload_note_content(page)
            await context.storage_state(path=self.account_file)
            douyin_logger.success(_msg("🥳", "cookie 更新完毕"))
        finally:
            try:
                await asyncio.wait_for(browser.close(), timeout=5)
            except Exception as exc:
                douyin_logger.warning(_msg("⚠️", f"关闭抖音图文浏览器失败（{type(exc).__name__}）"))

    async def douyin_upload_note(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)
