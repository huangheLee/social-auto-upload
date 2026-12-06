# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import base64
import inspect
import os
import re
import time
from datetime import datetime
from pathlib import Path
from tempfile import mkstemp
from urllib.parse import urlsplit

from patchright.async_api import Page
from patchright.async_api import Playwright
from patchright.async_api import TimeoutError as BrowserTimeoutError
from patchright.async_api import async_playwright

from conf import BASE_DIR, DEBUG_MODE, LOCAL_CHROME_HEADLESS, LOCAL_CHROME_PATH
from uploader.base_video import BaseVideoUploader
from utils.task_diagnostics import new_task_page
from utils.base_social_media import set_init_script
from utils.log import tencent_logger
from utils.publish_rules import format_tencent_short_title as format_str_for_short_title
from utils.login_browser_view import LOGIN_BROWSER_ENV, serve_login_view, start_task_browser_view

TENCENT_LOGIN_URL = "https://channels.weixin.qq.com"
TENCENT_HOME_URL = "https://channels.weixin.qq.com/platform"
TENCENT_UPLOAD_URL = "https://channels.weixin.qq.com/platform/post/create"
TENCENT_MANAGE_URL = "https://channels.weixin.qq.com/platform/post/list"
TENCENT_PUBLISH_STRATEGY_IMMEDIATE = "immediate"
TENCENT_PUBLISH_STRATEGY_SCHEDULED = "scheduled"
TENCENT_LOGIN_TIMEOUTS = (TimeoutError, asyncio.TimeoutError, BrowserTimeoutError)


def _msg(emoji: str, text: str) -> str:
    return f"{emoji} {text}"


def _resolve_account_file(account_file: str | Path) -> str:
    path = Path(account_file).expanduser()
    if path.is_absolute():
        return str(path)

    if len(path.parts) == 1:
        return str((Path(BASE_DIR) / "cookies" / "tencent_uploader" / path).resolve())

    return str(path.resolve())


async def _emit_qrcode_callback(qrcode_callback, payload: dict):
    if not qrcode_callback:
        return

    callback_result = qrcode_callback(payload)
    if inspect.isawaitable(callback_result):
        await callback_result


def _build_login_result(
    success: bool,
    status: str,
    message: str,
    account_file: str,
    qrcode: dict | None = None,
    current_url: str = "",
) -> dict:
    return {
        "success": success,
        "status": status,
        "message": message,
        "account_file": str(account_file),
        "qrcode": qrcode,
        "current_url": current_url,
    }


def _build_launch_kwargs(headless: bool) -> dict:
    launch_kwargs = {"headless": headless}
    if LOCAL_CHROME_PATH:
        launch_kwargs["executable_path"] = LOCAL_CHROME_PATH
    else:
        launch_kwargs["channel"] = "chromium" if os.getenv("SAU_WEB_CONTAINER") == "1" else "chrome"
    return launch_kwargs


def _get_qrcode_utils():
    from utils.login_qrcode import build_login_qrcode_path
    from utils.login_qrcode import decode_qrcode_from_path
    from utils.login_qrcode import print_terminal_qrcode
    from utils.login_qrcode import remove_qrcode_file
    from utils.login_qrcode import save_data_url_image

    return {
        "build_login_qrcode_path": build_login_qrcode_path,
        "decode_qrcode_from_path": decode_qrcode_from_path,
        "print_terminal_qrcode": print_terminal_qrcode,
        "remove_qrcode_file": remove_qrcode_file,
        "save_data_url_image": save_data_url_image,
    }


async def cookie_auth(account_file):
    account_file = _resolve_account_file(account_file)
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(**_build_launch_kwargs(headless=True))
        try:
            context = await browser.new_context(storage_state=account_file)
            context = await set_init_script(context)
            page = await new_task_page(context)
            if not await _verify_tencent_creator_page(page):
                tencent_logger.warning(_msg("⚠️", "未能确认视频号会话，创作者首页未出现发表视频入口"))
                return False

            tencent_logger.success(_msg("🥳", "cookie 有效"))
            return True
        except Exception as exc:
            tencent_logger.warning(_msg("😵", f"cookie 校验时出错，按失效处理: {exc}"))
            return False
        finally:
            await browser.close()


async def _rendered_tencent_qrcode(image) -> str:
    await image.wait_for(state="visible", timeout=8000)
    source = await image.get_attribute("src", timeout=3000)
    if source and source.startswith("data:image/"):
        return source
    await asyncio.wait_for(image.evaluate("img => img.decode()", timeout=4000), timeout=5)
    png = await image.screenshot(type="png", timeout=5000)
    return f"data:image/png;base64,{base64.b64encode(png).decode()}"


async def _extract_tencent_qrcode_src(page: Page) -> str:
    if hasattr(page, "frame_locator"):
        try:
            iframe_locator = page.frame_locator('[src*="login-for-iframe"]')
            qr_code_img = iframe_locator.locator('div#app img.qrcode').first
            return await _rendered_tencent_qrcode(qr_code_img)
        except Exception:
            pass

    # 捕获微信 iframe 实际显示的二维码，避免重新请求图片地址。
    for frame in page.frames:
        if "open.weixin.qq.com/connect/qrconnect" not in frame.url:
            continue
        try:
            return await _rendered_tencent_qrcode(frame.locator("img.qrcode").first)
        except Exception:
            continue

    selector_candidates = [
        "div.login-qrcode-wrap img.qrcode",
        "div.qrcode-wrap img.qrcode",
        "img.qrcode",
        'img[src^="data:image/"]',
    ]
    for selector in selector_candidates:
        qr_code_img = page.locator(selector).first
        try:
            if not await qr_code_img.count() or not await qr_code_img.is_visible():
                continue
            return await _rendered_tencent_qrcode(qr_code_img)
        except Exception:
            continue

    raise RuntimeError("未获取到视频号登录二维码地址")


async def _save_tencent_qrcode(page: Page, account_file: str, previous_qrcode_path: Path | None = None, qrcode_callback=None) -> dict:
    qrcode_utils = _get_qrcode_utils()
    qrcode_src = await _extract_tencent_qrcode_src(page)
    qrcode_path = qrcode_utils["save_data_url_image"](
        qrcode_src,
        qrcode_utils["build_login_qrcode_path"](account_file, suffix="tencent_login_qrcode"),
    )
    if previous_qrcode_path and previous_qrcode_path != qrcode_path:
        if qrcode_utils["remove_qrcode_file"](previous_qrcode_path):
            tencent_logger.info(_msg("🧹", f"临时二维码文件已清理: {previous_qrcode_path}"))

    tencent_logger.info(_msg("🖼️", f"二维码已经准备好啦，已保存到: {qrcode_path}"))
    qrcode_info = {
        "image_path": str(qrcode_path),
        "image_data_url": qrcode_src,
    }
    await _emit_qrcode_callback(qrcode_callback, qrcode_info)

    qrcode_content = qrcode_utils["decode_qrcode_from_path"](qrcode_path)
    if qrcode_content:
        qrcode_utils["print_terminal_qrcode"](qrcode_content, qrcode_path, "微信")
    else:
        tencent_logger.warning(
            _msg(
                "😵",
                f"没能从二维码图片里解析出可打印内容，所以这次没法在终端重绘二维码；请直接打开 {qrcode_path} 扫码",
            )
        )

    return qrcode_info


async def _is_tencent_login_completed(page: Page) -> bool:
    url = urlsplit(page.url)
    if url.scheme != "https" or url.hostname != "channels.weixin.qq.com":
        return False
    path = url.path.rstrip("/")
    if path not in {"/platform", "/platform/post/create", "/platform/post/list"}:
        return False
    names = ("发表视频",) if path == "/platform" else ("发表视频", "发表", "保存草稿")
    for name in names:
        if await page.get_by_role("button", name=name, exact=True).first.is_visible():
            return True
    return False


async def _verify_tencent_creator_page(page: Page) -> bool:
    stage = "等待创作者首页响应"
    started = time.monotonic()

    async def verify():
        nonlocal stage
        url = urlsplit(page.url)
        if not (url.scheme == "https" and url.hostname == "channels.weixin.qq.com"
                and url.path.rstrip("/") in {"/platform", "/platform/post/create", "/platform/post/list"}):
            response = await page.goto(TENCENT_HOME_URL, wait_until="commit", timeout=20000)
            if response is not None and response.status >= 400:
                tencent_logger.warning(f"视频号创作者首页返回 HTTP {response.status}")
                return False
        stage = "等待创作者页面显示登录后的操作入口"
        if await _is_tencent_login_completed(page):
            return True
        await page.get_by_role("button", name="发表视频", exact=True).first.wait_for(
            state="visible", timeout=20000,
        )
        return await _is_tencent_login_completed(page)

    try:
        return await asyncio.wait_for(verify(), timeout=42)
    except Exception as exc:
        url = urlsplit(page.url)
        login_page = url.hostname == "channels.weixin.qq.com" and (
            url.path in {"", "/"} or url.path.endswith("/login.html")
        )
        landing = "，网页停在登录入口" if login_page else ""
        tencent_logger.warning(
            f"视频号会话验证未通过：{stage}（{type(exc).__name__}，耗时 {time.monotonic() - started:.1f} 秒）{landing}"
        )
        return False


async def _tencent_login_cookies(page: Page):
    cookies = await page.context.cookies([TENCENT_UPLOAD_URL])
    return {(cookie["domain"], cookie["path"], cookie["name"], cookie["value"]) for cookie in cookies}


async def _probe_tencent_login_without_leaving_qr(page: Page) -> bool:
    probe = None
    try:
        probe = await asyncio.wait_for(page.context.new_page(), timeout=5)
        return await _verify_tencent_creator_page(probe)
    except TENCENT_LOGIN_TIMEOUTS:
        tencent_logger.warning("打开视频号验证页超时，继续保留原扫码页")
        return False
    finally:
        if probe is not None and not probe.is_closed():
            await _close_tencent_login_resource(probe.close(), "关闭验证标签页")


async def _read_tencent_login_signal(operation, label, timeout=8):
    try:
        return await asyncio.wait_for(operation, timeout=timeout)
    except TENCENT_LOGIN_TIMEOUTS:
        tencent_logger.warning(f"视频号{label}超时（{timeout} 秒），保留二维码并继续等待")
        return None


async def _is_tencent_qrcode_expired(page: Page) -> bool:
    return await page.locator(
        'p.refresh-tip:visible:has-text("二维码已过期，点击刷新"), '
        'p.refresh-tip:visible:has-text("网络不可用，点击刷新")'
    ).first.is_visible()


async def _is_tencent_qrcode_scanned(page: Page) -> bool:
    selector = ('div.qr-tip div:visible:has-text("已扫码"), '
                'div.qr-tip div:visible:has-text("需在手机上进行确认")')
    for frame in page.frames:
        if frame != page.main_frame and not any(
            marker in frame.url for marker in ("/connect/qrconnect", "login-for-iframe")
        ):
            continue
        try:
            if await frame.locator(selector).first.is_visible():
                return True
        except TENCENT_LOGIN_TIMEOUTS:
            raise
        except Exception:
            continue
    return False


async def _refresh_tencent_qrcode(page: Page) -> None:
    visible_refresh_selectors = [
        "div.login-qrcode-wrap div.mask.show div.refresh-wrap",
        "div.login-qrcode-wrap div.mask.show .refresh-wrap",
    ]
    for selector in visible_refresh_selectors:
        refresh_wrap = page.locator(selector).first
        try:
            if not await refresh_wrap.count() or not await refresh_wrap.is_visible():
                continue
            await refresh_wrap.click()
            return
        except Exception:
            continue

    tip_selectors = [
        'div.mask.show p.refresh-tip:has-text("二维码已过期，点击刷新")',
        'div.mask.show p.refresh-tip:has-text("网络不可用，点击刷新")',
        'p.refresh-tip:has-text("二维码已过期，点击刷新")',
        'p.refresh-tip:has-text("网络不可用，点击刷新")',
    ]
    for selector in tip_selectors:
        tip = page.locator(selector).first
        try:
            if not await tip.count() or not await tip.is_visible():
                continue
            refresh_wrap = tip.locator("xpath=ancestor::div[contains(@class, 'refresh-wrap')]").first
            if await refresh_wrap.count():
                await refresh_wrap.click()
            else:
                await tip.click()
            return
        except Exception:
            continue

    fallback_refresh = page.locator("div.login-qrcode-wrap div.refresh-wrap").first
    if await fallback_refresh.count():
        await fallback_refresh.click()
        return

    raise RuntimeError("未找到可点击的视频号二维码刷新区域")


async def _wait_for_tencent_login(
    page: Page,
    account_file: str,
    qrcode_info: dict | None,
    qrcode_callback=None,
    poll_interval: int = 3,
    max_checks: int = 100,
    initial_cookies=None,
) -> dict:
    qrcode_path = Path(qrcode_info["image_path"]) if qrcode_info else None
    scanned_logged = False
    if initial_cookies is None:
        initial_cookies = await _read_tencent_login_signal(_tencent_login_cookies(page), "读取浏览器会话")
    verify_after = None
    next_qr_check = 0
    clock = asyncio.get_running_loop().time
    started = clock()
    next_status = started + 15
    next_fallback = started + 30
    scan_seen_at = None
    for attempt in range(max_checks):
        if await _read_tencent_login_signal(_is_tencent_login_completed(page), "检查登录页面"):
            tencent_logger.success("已确认视频号创作者页面登录成功")
            return _build_login_result(True, "success", "视频号扫码登录成功", account_file, qrcode_info, page.url)

        current_cookies = await _read_tencent_login_signal(_tencent_login_cookies(page), "读取浏览器会话")
        if initial_cookies is None:
            initial_cookies = current_cookies
        if current_cookies is not None and current_cookies != initial_cookies and verify_after is None:
            # 让扫码页先处理授权回跳，再用同一个标签页验证。
            verify_after = time.monotonic() + 6
        if scan_seen_at is not None and clock() - scan_seen_at >= 30 and verify_after is None:
            tencent_logger.info("扫码页长时间未跳转，将使用原标签页检查网页会话")
            verify_after = time.monotonic()
        if verify_after is not None and time.monotonic() >= verify_after:
            tencent_logger.info("正在使用原标签页验证视频号网页会话")
            if await _verify_tencent_creator_page(page):
                tencent_logger.success("已确认视频号创作者中心登录成功")
                return _build_login_result(True, "success", "视频号扫码登录成功", account_file, qrcode_info, page.url)
            tencent_logger.info("暂未验证到创作者页面，保留当前浏览器会话，稍后复查")
            verify_after = time.monotonic() + 20

        if clock() >= next_status:
            stage = "等待创作者页面验证" if verify_after is not None else "等待网页收到扫码授权"
            tencent_logger.info(f"视频号登录进行中：{stage}，已等待 {int(clock() - started)} 秒")
            next_status = clock() + 15
        if verify_after is None and clock() >= next_fallback:
            tencent_logger.info("扫码页尚未回跳，正在使用当前会话主动验证创作者首页")
            if await _probe_tencent_login_without_leaving_qr(page):
                return _build_login_result(True, "success", "视频号扫码登录成功", account_file, qrcode_info, page.url)
            next_fallback = clock() + 45
        if attempt < next_qr_check:
            await asyncio.sleep(poll_interval)
            continue
        scanned = False if scanned_logged else await _read_tencent_login_signal(
            _is_tencent_qrcode_scanned(page), "检查扫码状态", timeout=2,
        )
        if scanned:
            tencent_logger.info("检测到微信扫码，正在等网页接收授权结果")
            scanned_logged = True
            scan_seen_at = clock()
        expired = await _read_tencent_login_signal(_is_tencent_qrcode_expired(page), "检查二维码有效期", timeout=2)
        if scanned is None or expired is None:
            next_qr_check = attempt + 4
        if expired:
            tencent_logger.warning(_msg("😵", "二维码失效了，马上去刷新"))
            try:
                await asyncio.wait_for(_refresh_tencent_qrcode(page), timeout=8)
                scanned_logged = False
                scan_seen_at = None
                verify_after = None
                await asyncio.sleep(1)
                qrcode_info = await asyncio.wait_for(
                    _save_tencent_qrcode(
                        page,
                        account_file,
                        previous_qrcode_path=qrcode_path,
                        qrcode_callback=qrcode_callback,
                    ),
                    timeout=25,
                )
                qrcode_path = Path(qrcode_info["image_path"])
            except Exception as exc:
                tencent_logger.warning(f"视频号二维码刷新未完成（{type(exc).__name__}），继续检查当前页面")
            initial_cookies = await _read_tencent_login_signal(_tencent_login_cookies(page), "读取浏览器会话")

        await asyncio.sleep(poll_interval)

    return _build_login_result(False, "timeout", "等待视频号网页会话超时。若手机已确认，服务器浏览器仍未收到可验证的授权结果", account_file, qrcode_info, page.url)


async def tencent_cookie_gen(
    account_file,
    qrcode_callback=None,
    poll_interval: int = 3,
    max_checks: int = 100,
    headless: bool = LOCAL_CHROME_HEADLESS,
):
    account_file = _resolve_account_file(account_file)
    Path(account_file).parent.mkdir(parents=True, exist_ok=True)

    playwright = await async_playwright().start()
    browser = None
    browser_view = None
    try:
        qrcode_path = None
        result = _build_login_result(False, "failed", "视频号登录失败", account_file)
        try:
            browser = await playwright.chromium.launch(**_build_launch_kwargs(headless=headless))
            context = await browser.new_context()
            page = await new_task_page(context)
            view_directory = os.environ.get(LOGIN_BROWSER_ENV)
            if view_directory:
                browser_view = asyncio.create_task(serve_login_view(page, Path(view_directory)))
            failed_hosts = set()

            def log_failed_request(request):
                host = urlsplit(request.url).hostname
                failure = request.failure
                if (host and host.endswith(".weixin.qq.com") and failure
                        and failure.startswith("net::ERR_") and failure != "net::ERR_ABORTED"
                        and request.resource_type in {"document", "script", "xhr", "fetch"}
                        and host not in failed_hosts):
                    failed_hosts.add(host)
                    tencent_logger.warning(f"视频号浏览器请求失败：{host}（{request.resource_type}，{failure}）")

            page.on("requestfailed", log_failed_request)
            await page.goto(TENCENT_LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
            initial_cookies = await _read_tencent_login_signal(_tencent_login_cookies(page), "读取扫码前会话")
            try:
                qrcode_info = await _save_tencent_qrcode(page, account_file, qrcode_callback=qrcode_callback)
                qrcode_path = Path(qrcode_info["image_path"])
            except Exception as exc:
                tencent_logger.warning(
                    _msg("⚠️", f"提取二维码图片失败({exc})，请直接在弹出的浏览器窗口中扫码，登录流程不受影响")
                )
                qrcode_info = None
                qrcode_path = None
            tencent_logger.info(_msg("🧍", "请扫码，正在等待登录完成"))
            result = await _wait_for_tencent_login(
                page,
                account_file,
                qrcode_info,
                qrcode_callback=qrcode_callback,
                poll_interval=poll_interval,
                max_checks=max_checks,
                initial_cookies=initial_cookies,
            )
            if result["success"]:
                tencent_logger.info("正在保存视频号登录会话，最多等待 20 秒")
                await _save_tencent_login_state(context, Path(account_file))
                tencent_logger.success(_msg("✅", "视频号登录会话已保存"))
            return result
        except Exception as exc:
            result = _build_login_result(
                False,
                "failed",
                str(exc) or type(exc).__name__,
                account_file,
                current_url=page.url if "page" in locals() else "",
            )
            return result
        finally:
            qrcode_utils = _get_qrcode_utils()
            if result["qrcode"]:
                qrcode_path = Path(result["qrcode"]["image_path"])
            if qrcode_utils["remove_qrcode_file"](qrcode_path):
                tencent_logger.info(_msg("🧹", f"临时二维码文件已清理: {qrcode_path}"))
            if not result["success"]:
                tencent_logger.error(_msg("😢", f"登录失败: {result['message']}"))
    finally:
        if browser_view is not None:
            browser_view.cancel()
            await asyncio.gather(browser_view, return_exceptions=True)
        if browser is not None:
            tencent_logger.info("正在关闭视频号登录浏览器")
            await _close_tencent_login_resource(browser.close(), "关闭 Chromium")
        await _close_tencent_login_resource(playwright.stop(), "停止浏览器驱动")
        tencent_logger.info("视频号登录流程已结束")


async def _save_tencent_login_state(context, target: Path):
    fd, name = mkstemp(prefix=".tencent-session-", dir=target.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        await asyncio.wait_for(context.storage_state(path=temporary), timeout=20)
        temporary.replace(target)
    except TENCENT_LOGIN_TIMEOUTS as exc:
        raise RuntimeError("视频号网页已登录，但保存会话超过 20 秒") from exc
    finally:
        temporary.unlink(missing_ok=True)


async def _close_tencent_login_resource(operation, label):
    try:
        await asyncio.wait_for(operation, timeout=5)
    except Exception as exc:
        tencent_logger.warning(f"视频号{label}未完成（{type(exc).__name__}）")


async def tencent_setup(
    account_file,
    handle=False,
    return_detail=False,
    qrcode_callback=None,
    headless: bool = LOCAL_CHROME_HEADLESS,
):
    account_file = _resolve_account_file(account_file)
    if not os.path.exists(account_file) or not await cookie_auth(account_file):
        if not handle:
            result = _build_login_result(False, "cookie_invalid", "cookie文件不存在或已失效", account_file)
            return result if return_detail else False

        tencent_logger.info(_msg("🥹", "cookie 失效了，准备打开浏览器重新登录"))
        result = await tencent_cookie_gen(account_file, qrcode_callback=qrcode_callback, headless=headless)
        return result if return_detail else result["success"]

    result = _build_login_result(True, "cookie_valid", "cookie有效", account_file)
    return result if return_detail else True


async def get_tencent_cookie(account_file, qrcode_callback=None, headless: bool = LOCAL_CHROME_HEADLESS):
    return await tencent_cookie_gen(account_file, qrcode_callback=qrcode_callback, headless=headless)


async def weixin_setup(
    account_file,
    handle=False,
    return_detail=False,
    qrcode_callback=None,
    headless: bool = LOCAL_CHROME_HEADLESS,
):
    return await tencent_setup(
        account_file,
        handle=handle,
        return_detail=return_detail,
        qrcode_callback=qrcode_callback,
        headless=headless,
    )


class TencentBaseUploader(BaseVideoUploader):
    def __init__(
        self,
        publish_date: datetime | int,
        account_file,
        publish_strategy: str = TENCENT_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        collection_name: str | None = None,
    ):
        self.publish_date = publish_date
        self.account_file = _resolve_account_file(account_file)
        self.publish_strategy = publish_strategy
        self.debug = debug
        self.headless = headless
        self.collection_name = collection_name
        self.local_executable_path = LOCAL_CHROME_PATH

    async def validate_base_args(self):
        if not os.path.exists(self.account_file):
            raise RuntimeError(f"cookie文件不存在，请先完成视频号登录: {self.account_file}")
        if not await cookie_auth(self.account_file):
            raise RuntimeError(f"cookie文件已失效，请先完成视频号登录: {self.account_file}")
        if self.publish_strategy not in {TENCENT_PUBLISH_STRATEGY_IMMEDIATE, TENCENT_PUBLISH_STRATEGY_SCHEDULED}:
            raise ValueError(f"不支持的发布策略: {self.publish_strategy}")

        if self.publish_strategy == TENCENT_PUBLISH_STRATEGY_SCHEDULED:
            self.publish_date = self.validate_publish_date(self.publish_date)
        else:
            self.publish_date = 0

    async def wait_for_realtime_verification(
        self,
        page: Page,
        qr_path: str | Path | None = None,
        timeout_seconds: float = 10 * 60,
        poll_interval_seconds: float = 2,
    ) -> Path | None:
        dialog = page.locator("div.weui-desktop-dialog__wrp:visible").filter(has_text="实名验证").first
        if not await dialog.count() or not await dialog.is_visible():
            return None

        output_path = Path(qr_path) if qr_path else Path(self.account_file).with_name(
            f"{Path(self.account_file).stem}_verification_qr.png"
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        await dialog.screenshot(path=str(output_path))
        tencent_logger.warning(_msg("📱", f"需要管理员微信扫码完成实名验证: {output_path}"))

        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while await dialog.count() and await dialog.is_visible():
            if asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError("等待视频号管理员实名验证超时")
            await asyncio.sleep(poll_interval_seconds)

        tencent_logger.success(_msg("🥳", "管理员实名验证已完成，继续发表"))
        return output_path

    async def set_schedule_time_tencent(self, page: Page, publish_date: datetime):
        label_element = page.locator("label").filter(has_text="定时").nth(1)
        await label_element.click()
        await page.click('input[placeholder="请选择发表时间"]')

        current_month = publish_date.strftime("%m月")
        page_month = await page.inner_text('span.weui-desktop-picker__panel__label:has-text("月")')
        if page_month != current_month:
            await page.click("button.weui-desktop-btn__icon__right")

        elements = await page.query_selector_all("table.weui-desktop-picker__table a")
        for element in elements:
            if "weui-desktop-picker__disabled" in await element.evaluate("el => el.className"):
                continue
            text = await element.inner_text()
            if text.strip() == str(publish_date.day):
                await element.click()
                break

        await page.click('input[placeholder="请选择时间"]')
        await page.keyboard.press("Control+KeyA")
        await page.keyboard.type(publish_date.strftime("%H"))
        await page.keyboard.press("Enter")  # 确认小时并关闭时间下拉
        await page.wait_for_timeout(500)
        # 收起时间选择浮层：直接点描述区可能被 weui-desktop-dialog 遮挡，做容错
        try:
            await page.locator("div.input-editor").click(timeout=5000)
        except Exception:
            await page.keyboard.press("Escape")

    async def open_upload_page(self, page: Page) -> None:
        # 视频号已改版：直接全页加载 /platform/post/create 会被跳回 /platform 首页，
        # 发布表单 iframe 只加载空壳（Vue 不挂载），页面上没有任何 input[type=file]。
        # 正确入口：先进首页，再点可见的「发表视频」按钮做客户端跳转，表单才会真正挂载。
        await page.goto(TENCENT_HOME_URL, timeout=120000, wait_until="domcontentloaded")
        # cookie 失效时前端 JS 会跳转到登录页, 提前发现并报明确的错误
        try:
            await page.wait_for_url("**/login.html**", timeout=8000)
            raise RuntimeError("视频号 cookie 已失效（被跳转到登录页），请重新扫码登录后再发布")
        except TimeoutError:
            pass  # 8 秒内未跳转, 正常
        except RuntimeError:
            raise
        except Exception:
            pass
        if any("open.weixin.qq.com/connect/qrconnect" in fr.url for fr in page.frames):
            raise RuntimeError("视频号 cookie 已失效（被跳转到登录页），请重新扫码登录后再发布")
        try:
            await page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        # 注意：get_by_text("发表视频") 会命中一个隐藏的说明 <p>（不可点）；
        # 首页真正可点的入口是 button.weui-desktop-btn。
        publish_entry = page.locator("button.weui-desktop-btn", has_text="发表视频").first
        try:
            await publish_entry.wait_for(state="visible", timeout=30000)
            await publish_entry.click()
        except Exception:
            # 兜底：按钮没点到时退回老逻辑直接跳转（可能仍是空壳，但保持向后兼容）
            await page.goto(TENCENT_UPLOAD_URL, timeout=120000, wait_until="domcontentloaded")
        try:
            await page.wait_for_url("**/platform/post/create", timeout=120000)
        except Exception:
            pass

        # 上传表单在 micro/content/post/create 这个 iframe 里，domcontentloaded 时它还是空的。
        # 不等网络静默就去找 input[type=file]，会误报「未找到视频号文件上传框」——
        # 失败截图上左栏渲染正常、主内容区一片空白，看起来完全不像加载没完成。
        try:
            await page.wait_for_load_state("networkidle", timeout=30000)
        except Exception:
            pass  # 静默不了就算了，下面还有重试兜底

    async def upload_video_file(self, page: Page, file_path: str) -> None:
        async def find_file_input():
            for fr in page.frames:  # 主 frame + 所有 iframe（视频号编辑器可能在 iframe 内）
                try:
                    fi = fr.locator('input[type="file"]')
                    if await fi.count():
                        return fi.first
                except Exception:
                    continue
            return None

        fi = await find_file_input()
        clicked_publish = False
        for _ in range(60):
            if fi is not None:
                break
            if not clicked_publish:
                # 新版视频号助手可能先落在首页，且「发表视频」按钮异步出现。
                # 持续轮询所有可访问 button；Patchright 在当前页面上按名称精确匹配不稳定。
                try:
                    publish_buttons = await page.get_by_role("button").all()
                except Exception:
                    publish_buttons = []
                for candidate in publish_buttons:
                    try:
                        button_text = (await candidate.inner_text()).strip()
                        is_visible = await candidate.is_visible()
                    except Exception:
                        continue
                    if "发表视频" in button_text and is_visible:
                        await candidate.click(force=True)
                        clicked_publish = True
                        break
            fi = await find_file_input()
            if fi is None:
                await asyncio.sleep(1)
        if fi is None:
            # 留现场：这个错误的可能原因太多（没登录 / 落到首页 / iframe 没加载完 /
            # 平台改版），只看错误字符串没法区分，截图能一眼看出是哪种。
            try:
                shot = Path(BASE_DIR) / "debug_tencent_no_file_input.png"
                await page.screenshot(path=str(shot), full_page=True)
                tencent_logger.info(_msg(
                    "📸",
                    f"失败现场已截图 {shot}; url={page.url}; "
                    f"frames={[fr.url[:80] for fr in page.frames]}",
                ))
            except Exception:
                pass
            raise RuntimeError("未找到视频号文件上传框")
        await fi.set_input_files(file_path)

    async def set_short_title(self, page: Page, title: str, short_title: str | None = None) -> None:
        # 视频号「短标题」即界面上要求填写的“标题”（那个大编辑区其实是“视频描述”）。
        # 自动生成的短标题统一清理符号，手填短标题拒绝未知符号。
        value = format_str_for_short_title(short_title or title, explicit=bool(short_title))
        # 优先用 placeholder 定位（已 dump 验证更稳），兜底旧的“短标题”相邻 input。
        field = page.locator('input[placeholder="填写短标题有机会获得更多流量"]').first
        if not await field.count():
            field = (
                page.get_by_text("短标题", exact=True)
                .locator("..")
                .locator("xpath=following-sibling::div")
                .locator('span input[type="text"]')
            )
        if await field.count():
            await field.fill(value)
            tencent_logger.info(_msg("🏷️", f"短标题已填写（{len(value)}字）：{value}"))
        else:
            tencent_logger.info(_msg("🧾", "未找到短标题输入框，跳过短标题"))

    async def _dismiss_switch_account_dialog(self, page: Page) -> None:
        # 视频号上传后偶发弹出「切换视频号」对话框(.changeAccount-dialog / .common-dialog)遮挡发布表单。
        # 它带「取消」按钮、非强制，点「取消」/ 右上角 × / Esc 跳过即可，用当前账号继续发布。
        cancel = page.locator('.changeAccount-dialog button:has-text("取消")').first
        closeb = page.locator('.changeAccount-dialog .weui-desktop-dialog__close-btn').first
        for cand in (cancel, closeb):
            try:
                if await cand.count() and await cand.is_visible():
                    await cand.click(timeout=2000)
                    await page.wait_for_timeout(600)
                    return
            except Exception:
                continue
        try:
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(600)
        except Exception:
            pass

    async def fill_title_and_tags(self, page: Page) -> None:
        # 上传后偶发「切换视频号」弹窗遮挡描述框，点不动就关弹窗重试（以能点中描述框为成功标志）。
        for _ in range(4):
            try:
                await page.locator("div.input-editor").click(timeout=5000)
                break
            except Exception:
                await self._dismiss_switch_account_dialog(page)
                await page.wait_for_timeout(500)
        else:
            await page.locator("div.input-editor").click(timeout=8000)
        await page.keyboard.type(self.title)
        await page.keyboard.press("Enter")
        for tag in self.tags:
            await page.keyboard.type("#" + tag)
            await page.keyboard.press("Space")
        tencent_logger.info(_msg("🏷️", f"成功添加 hashtag: {len(self.tags)}"))

    async def fill_description(self, page: Page) -> None:
        await page.keyboard.press("Enter")
        await page.keyboard.type(self.desc)
        tencent_logger.info(_msg("🏷️", f"成功添加 desc: {len(self.desc)}"))

    async def apply_collection(self, page: Page) -> None:
        """在发布表单页"添加到合集"下拉框按合集名精确选中（页面结构：option-item > .item > .name/.desc）。

        找不到匹配名字的合集时不展开/不选（保持未选状态直接发布，界面允许留空，
        不阻断主发布流程）。旧实现是"下拉项数>1就选第一项"，等价于随机选，已改为精确匹配。
        """
        if not self.collection_name:
            return
        try:
            trigger = page.get_by_text("添加到合集").first
            if await trigger.count() == 0:
                tencent_logger.info(_msg("🧾", "当前页面未发现「添加到合集」入口，跳过归集"))
                return
            dropdown = trigger.locator("xpath=following-sibling::div").first
            await dropdown.click(timeout=8000)
            await page.wait_for_timeout(800)

            option = dropdown.locator(".option-list-wrap .option-item").filter(
                has=page.locator(f'.name:text-is("{self.collection_name}")')
            )
            if await option.count() == 0:
                tencent_logger.warning(
                    _msg("😵", f"合集下拉框未找到「{self.collection_name}」，跳过归集，保持未选状态")
                )
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
                return

            # headless 下 option 常报 "element is not visible"：下拉列表开在视口外/
            # 在 .option-list-wrap 滚动容器内，headful（大窗口）时在视野里能直接点中，
            # headless 默认视口小就点不中。先把目标 option 滚进视野再点；普通 click
            # 仍被判不可见时 → force 点击（跳过可见性 actionability）→ 派发原生 click 兜底。
            target = option.first
            try:
                await target.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass
            try:
                await target.click(timeout=4000)
            except Exception:
                try:
                    await target.click(force=True, timeout=4000)
                except Exception:
                    await target.dispatch_event("click")
            await page.wait_for_timeout(500)
            tencent_logger.success(_msg("🥳", f"已选择合集：{self.collection_name}"))
        except Exception as exc:
            tencent_logger.warning(_msg("😵", f"选择合集失败，跳过归集继续发布: {exc}"))
            try:
                await page.keyboard.press("Escape")
            except Exception:
                pass

    async def apply_original_statement(self, page: Page) -> None:
        # 视频号「视频标注」下拉：本项目成片经 AI 处理（TTS 配音、AI 字幕、AI 前贴片），
        # 依平台合规要求如实选「含AI生成内容」（与「内容为转载」等并列，选定即可、无需填写来源）。
        # 视频标注与独立的「声明原创」复选框分别处理。
        label_text = getattr(self, "content_label", None) or "含AI生成内容"
        if label_text == "none":
            return
        try:
            entry = page.get_by_text("选择视频标注", exact=True).first
            if not await entry.count():
                tencent_logger.info(_msg("🧾", "当前页面未发现「视频标注」入口，跳过标注继续发布"))
                return
            await entry.click()
            await page.wait_for_timeout(800)
            option = page.get_by_text(label_text, exact=True).first
            await option.wait_for(state="visible", timeout=5000)
            await option.click()
            await page.wait_for_timeout(500)
            tencent_logger.success(_msg("🏷️", f"视频标注已选择：{label_text}"))
        except Exception as exc:
            tencent_logger.warning(_msg("😵", f"设置视频标注「{label_text}」失败，跳过继续发布：{exc}"))

    @staticmethod
    async def _read_video_upload_status(page: Page) -> str:
        selector = (
            '.media-status-content, .status-msg, progress, [role="progressbar"], '
            '.weui-desktop-progress, .weui-desktop-progress__inner-bar'
        )

        async def read_frames():
            statuses = []
            for frame in page.frames:
                try:
                    statuses.extend(await frame.locator(selector).filter(visible=True).evaluate_all(r"""elements => {
                        const statuses = [];
                        for (const el of elements) {
                            const text = el.innerText || '';
                            statuses.push(...(text.match(
                                /\b(?:100|[1-9]?\d)(?:\.\d+)?\s*[%％]|(?:视频)?上传(?:成功|完成|失败|超时|中)|正在(?:上传|转码|处理)|转码(?:中|失败)|处理中|已上传/g
                            ) || []));
                            let percent = null;
                            if (el.matches('progress') && el.hasAttribute('value')) {
                                percent = el.value / el.max * 100;
                            } else if (el.hasAttribute('aria-valuenow')) {
                                const min = Number(el.getAttribute('aria-valuemin') || 0);
                                const max = Number(el.getAttribute('aria-valuemax') || 100);
                                percent = (Number(el.getAttribute('aria-valuenow')) - min) / (max - min) * 100;
                            } else if (el.matches('.weui-desktop-progress__inner-bar') && el.style.width.endsWith('%')) {
                                percent = Number.parseFloat(el.style.width);
                            }
                            if (percent !== null && Number.isFinite(percent) && percent >= 0 && percent <= 100) {
                                statuses.push(Math.round(percent * 10) / 10 + '%');
                            }
                        }
                        return statuses;
                    }"""))
                except Exception:
                    # The editor iframe can be replaced while the page transitions between stages.
                    continue
            return '、'.join(dict.fromkeys(status.replace('％', '%').replace(' ', '') for status in statuses))

        try:
            return await asyncio.wait_for(read_frames(), timeout=3) or "页面暂未显示可读取的上传进度"
        except asyncio.TimeoutError:
            return "浏览器未及时返回上传进度"

    async def _publish_control(self, page: Page, *, draft=False):
        names = ("保存草稿",) if draft else ("发表", "发布")
        for frame in page.frames:
            actions = frame.locator(".form-btns")
            for name in names:
                button = actions.get_by_role("button", name=name, exact=True).filter(visible=True).first
                if await button.count():
                    class_name = await button.get_attribute("class", timeout=2000) or ""
                    disabled = await button.is_disabled(timeout=2000) or "weui-desktop-btn_disabled" in class_name
                    return button, frame, disabled
        return None, None, False

    @staticmethod
    async def _publish_feedback(page: Page) -> str:
        selector = '[role="alert"], .status-msg.error, .weui-desktop-form__tips_error, .weui-desktop-toast'
        for frame in page.frames:
            try:
                messages = await asyncio.wait_for(
                    frame.locator(selector).filter(visible=True).all_inner_texts(), timeout=2,
                )
            except (asyncio.TimeoutError, BrowserTimeoutError):
                continue
            for message in messages:
                message = " ".join(message.split())
                if message.strip("。.!！ 	") not in {"", "发布", "发表"}:
                    return message[:180]
        return ""

    async def wait_for_upload_complete(
        self, page: Page, timeout_seconds: int = 3600, max_retries: int = 3
    ) -> None:
        """等待发表按钮可用，并持续报告平台显示的上传状态。"""
        started = time.monotonic()
        deadline = started + timeout_seconds
        last_report_at = float("-inf")
        last_status = "尚未读取到平台上传状态"
        retries = 0
        while True:
            if time.monotonic() > deadline:
                try:
                    shot = Path(BASE_DIR) / "debug_tencent_upload_timeout.png"
                    await page.screenshot(path=str(shot), full_page=True)
                    tencent_logger.error(_msg("📸", f"上传超时现场已截图 {shot}"))
                except Exception:
                    pass
                raise RuntimeError(
                    f"等待视频号发表按钮可用超过 {timeout_seconds} 秒。最后一次读取：{last_status}。未点击发表"
                )
            try:
                publish_button, _, disabled = await self._publish_control(page)
                if publish_button is not None and not disabled:
                    tencent_logger.info(_msg("🥳", "视频上传完毕"))
                    break

                status = await self._read_video_upload_status(page)
                if disabled:
                    status += "；发表按钮暂不可用"
                now = time.monotonic()
                elapsed_since_report = now - last_report_at
                if elapsed_since_report >= 20 or (status != last_status and elapsed_since_report >= 5):
                    waited = int(now - started)
                    tencent_logger.info(_msg("⏳", f"视频号上传状态：{status}（已等 {waited} 秒）"))
                    last_status = status
                    last_report_at = now
                await asyncio.sleep(2)

                upload_failed = await page.locator("div.status-msg.error").count()
                delete_button = await page.locator('div.media-status-content div.tag-inner:has-text("删除")').count()
                if upload_failed and delete_button:
                    retries += 1
                    if retries > max_retries:
                        try:
                            shot = Path(BASE_DIR) / "debug_tencent_upload_failed.png"
                            await page.screenshot(path=str(shot), full_page=True)
                            tencent_logger.error(_msg("📸", f"上传反复失败，现场已截图 {shot}"))
                        except Exception:
                            pass
                        raise RuntimeError(
                            f"视频号上传连续失败 {max_retries} 次，已停止重试"
                            "（常见原因：文件过大、上行带宽太慢导致平台侧超时，或走了代理/VPN）"
                        )
                    tencent_logger.error(_msg("😵", f"发现上传出错了，准备重试（第 {retries}/{max_retries} 次）"))
                    await self.handle_upload_error(page)
            except RuntimeError:
                raise
            except Exception:
                await asyncio.sleep(2)

    async def submit_publish(self, page: Page, *, ready_timeout=30, result_timeout=45) -> None:
        is_draft = getattr(self, "is_draft", False)
        action = "保存草稿" if is_draft else "发表"
        await self._dismiss_switch_account_dialog(page)
        clock = asyncio.get_running_loop().time
        deadline = clock() + ready_timeout
        tencent_logger.info(_msg("⏳", f"正在确认视频号「{action}」按钮是否可用"))
        button_state = "未找到按钮"
        while clock() < deadline:
            button, frame, disabled = await self._publish_control(page, draft=is_draft)
            if button is not None and not disabled:
                break
            button_state = "按钮仍为禁用状态" if disabled else "未找到按钮"
            await asyncio.sleep(min(1, max(0, deadline - clock())))
        else:
            feedback = await self._publish_feedback(page)
            detail = f"。平台提示：{feedback}" if feedback else ""
            raise RuntimeError(f"视频号{action}前{button_state}，未点击{action}{detail}")

        initial_urls = {page.url, frame.url}
        try:
            await button.click(timeout=5000)
        except BrowserTimeoutError as exc:
            feedback = await self._publish_feedback(page)
            detail = f"平台提示：{feedback}" if feedback else "请到视频号助手核对"
            raise RuntimeError(f"视频号「{action}」按钮点击未得到确认，{detail}。") from exc
        tencent_logger.info(_msg("⏳", f"已点击「{action}」，正在等待视频号确认结果"))

        success_texts = ("草稿保存成功", "保存草稿成功") if is_draft else ("发布成功", "发表成功", "视频发布成功")
        result_paths = {"/platform/post/list", "/platform/post/draft"}
        if not is_draft:
            result_paths.add("/platform")
        deadline = clock() + result_timeout
        last_feedback = ""
        while clock() < deadline:
            for url in {page.url, frame.url} - initial_urls:
                destination = urlsplit(url)
                if destination.hostname == "channels.weixin.qq.com" and destination.path.rstrip("/") in result_paths:
                    tencent_logger.success(_msg("🥳", f"视频号{action}成功，已返回管理页面"))
                    return
            for result_frame in page.frames:
                for text in success_texts:
                    if await result_frame.get_by_text(text, exact=True).filter(visible=True).count():
                        tencent_logger.success(_msg("🥳", text))
                        return
            last_feedback = await self._publish_feedback(page) or last_feedback
            if any(message in last_feedback for message in ("发表失败", "发布失败", "保存失败")):
                raise RuntimeError(f"视频号提示：{last_feedback}")
            await asyncio.sleep(min(1, max(0, deadline - clock())))
        detail = f"。平台最后提示：{last_feedback}" if last_feedback else ""
        raise RuntimeError(f"已点击视频号「{action}」，但未确认结果{detail}。请先核对作品列表，再决定是否重试")


class TencentVideo(TencentBaseUploader):
    def __init__(
        self,
        title,
        file_path,
        tags,
        publish_date: datetime | int,
        account_file,
        category=None,
        is_draft=False,
        desc: str | None = None,
        thumbnail_path: str | None = None,
        thumbnail_landscape_path: str | None = None,
        thumbnail_portrait_path: str | None = None,
        short_title: str | None = None,
        publish_strategy: str = TENCENT_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        collection_name: str | None = None,
        claim_original: bool = False,
        originality_state: str | None = None,
        author_declaration: str = "含AI生成内容",
    ):
        super().__init__(
            publish_date=publish_date,
            account_file=account_file,
            publish_strategy=publish_strategy,
            debug=debug,
            headless=headless,
            collection_name=collection_name,
        )
        self.title = title
        self.file_path = file_path
        self.tags = tags or []
        self.category = category
        self.is_draft = is_draft
        self.desc = desc or ""
        self.thumbnail_path = thumbnail_path
        self.thumbnail_landscape_path = thumbnail_landscape_path
        self.thumbnail_portrait_path = thumbnail_portrait_path or thumbnail_path
        self.short_title = short_title
        self.claim_original = claim_original
        self.originality_state = originality_state
        self.content_label = author_declaration

    async def set_originality_claim(self, page: Page) -> None:
        if not self.claim_original and self.originality_state is None:
            return

        clock = asyncio.get_running_loop().time
        deadline = clock() + 8
        while clock() < deadline:
            for frame in page.frames:
                control = await self._find_originality_control(frame)
                if control is not None:
                    await self._check_originality_control(page, *control)
                    return
            await asyncio.sleep(.4)
        # Channels only exposes the originality declaration to eligible
        # accounts/content. Treat an absent control as an unavailable optional
        # feature instead of blocking an otherwise-ready video publication.
        tencent_logger.warning(_msg(
            "⚠️",
            "当前视频号页面未提供「声明原创」选项，跳过该设置并继续发布；"
            "平台不会因此添加原创声明",
        ))

    @staticmethod
    async def _find_originality_control(frame):
        checkbox = frame.get_by_role("checkbox", name="声明原创", exact=True).first
        if await checkbox.is_visible():
            return checkbox, checkbox

        # WeUI may hide the native input, omit its accessible name, or render
        # whitespace/newline-separated caption text. Match the caption and
        # walk its nearby wrappers for the actual checkbox.
        caption = frame.get_by_text(re.compile(r"^\s*(?:声明\s*原创|原创\s*声明)\s*$"))
        caption = caption.filter(visible=True).first
        if not await caption.count():
            return None
        handle = await caption.evaluate_handle("""caption => {
            let node = caption;
            for (let depth = 0; node && depth < 8; depth++, node = node.parentElement) {
                if (node.matches?.('input[type="checkbox"], [role="checkbox"]')) return node;
                if (node.matches?.('label')) {
                    const control = node.control;
                    if (control?.matches('input[type="checkbox"]')) return control;
                }
                const controls = node.querySelectorAll?.('input[type="checkbox"], [role="checkbox"]');
                if (controls?.length === 1) return controls[0];
            }
            return null;
        }""", timeout=2000)
        control = handle.as_element()
        if control is None:
            await handle.dispose()
            return None
        return control, caption

    async def _check_originality_control(self, page, checkbox, activator):
        wanted = self.originality_state != "no"
        if await checkbox.is_checked() != wanted:
            if await checkbox.is_disabled() or await activator.is_disabled():
                await self._raise_originality_error(page, "「声明原创」复选框当前不可用")
            try:
                # For hidden native inputs the clickable label is the real control.
                await activator.click(timeout=4000)
            except BrowserTimeoutError:
                await self._raise_originality_error(page, "无法点击「声明原创」复选框，可能有弹窗挡住")

        clock = asyncio.get_running_loop().time
        deadline = clock() + 3
        while clock() < deadline:
            try:
                if await checkbox.is_checked() == wanted:
                    tencent_logger.success(_msg("🏷️", "已勾选声明原创" if wanted else "已取消声明原创"))
                    return
            except Exception:
                # Some forms replace the control when saving its new value.
                break
            await asyncio.sleep(.2)
        for frame in page.frames:
            current = await self._find_originality_control(frame)
            if current and await current[0].is_checked() == wanted:
                tencent_logger.success(_msg("🏷️", "已勾选声明原创" if wanted else "已取消声明原创"))
                return
        await self._raise_originality_error(page, "平台未确认「声明原创」的目标状态")

    async def _raise_originality_error(self, page, reason):
        feedback = await self._publish_feedback(page)
        detail = f"。平台提示：{feedback}" if feedback else ""
        raise RuntimeError(f"{reason}，未点击发表{detail}")

    async def validate_upload_args(self):
        await self.validate_base_args()
        if not self.title or not str(self.title).strip():
            raise ValueError("视频模式下，title 是必须的")
        self.file_path = str(self.validate_video_file(self.file_path))
        if self.thumbnail_landscape_path:
            self.thumbnail_landscape_path = str(self.validate_image_file(self.thumbnail_landscape_path))
        if self.thumbnail_portrait_path:
            self.thumbnail_portrait_path = str(self.validate_image_file(self.thumbnail_portrait_path))

    async def handle_upload_error(self, page: Page) -> None:
        tencent_logger.info(_msg("😵", "视频出错了，重新上传中"))
        await page.locator('div.media-status-content div.tag-inner:has-text("删除")').click()
        await page.get_by_role("button", name="删除", exact=True).click()
        await self.upload_video_file(page, self.file_path)

    async def open_thumbnail_dialog(self, page: Page, selectors: list[str], dialog_titles: list[str]):
        for selector in selectors:
            cover_entry = page.locator(selector).first
            try:
                if not await cover_entry.count():
                    continue
                await cover_entry.wait_for(state="visible", timeout=3000)
                await cover_entry.click()
                await page.wait_for_timeout(500)
                break
            except Exception:
                continue

        for title in dialog_titles:
            cover_dialog = page.locator("div.weui-desktop-dialog").filter(has_text=title).first
            if await cover_dialog.count():
                return cover_dialog
        return None

    async def confirm_thumbnail_crop(self, page: Page) -> None:
        crop_dialog = page.locator("div.weui-desktop-dialog").filter(has_text="裁剪封面图").first
        if not await crop_dialog.count():
            return

        try:
            await crop_dialog.wait_for(state="visible", timeout=10000)
            crop_confirm_button = crop_dialog.locator(
                'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("确定")'
            ).first
            if await crop_confirm_button.count():
                await crop_confirm_button.wait_for(state="visible", timeout=5000)
                await crop_confirm_button.click()
                await page.wait_for_timeout(1000)
        except Exception as exc:
            tencent_logger.warning(_msg("😵", f"封面裁剪确认时出错，继续尝试保存主弹窗: {exc}"))

    async def upload_thumbnail_in_dialog(self, page: Page, cover_dialog, thumbnail_path: str) -> None:
        await cover_dialog.wait_for(state="visible", timeout=5000)
        file_input = cover_dialog.locator('.single-cover-uploader-wrap input[type="file"]').first
        await file_input.wait_for(state="attached", timeout=10000)
        await file_input.set_input_files(thumbnail_path)
        await page.wait_for_timeout(2000)

        confirm_button = cover_dialog.locator(
            'div.weui-desktop-dialog__ft button.weui-desktop-btn_primary:has-text("确认")'
        ).first
        await confirm_button.wait_for(state="visible", timeout=10000)
        await confirm_button.click()

    async def set_single_thumbnail(
        self,
        page: Page,
        thumbnail_path: str,
        selectors: list[str],
        dialog_titles: list[str],
        label: str,
    ) -> None:
        cover_dialog = await self.open_thumbnail_dialog(page, selectors, dialog_titles)
        if not cover_dialog:
            tencent_logger.info(_msg("🧍", f"当前页面没有出现{label}封面编辑弹窗，先跳过"))
            return

        try:
            await self.upload_thumbnail_in_dialog(page, cover_dialog, thumbnail_path)
            tencent_logger.success(_msg("🥳", f"{label}封面已经设置完成"))
        except Exception as exc:
            tencent_logger.warning(_msg("😵", f"{label}封面设置失败，这次先跳过: {exc}"))

    async def set_thumbnail(self, page: Page) -> None:
        if not self.thumbnail_landscape_path and not self.thumbnail_portrait_path:
            return

        tencent_logger.info(_msg("🖼️", "准备设置封面"))

        landscape_selectors = [
            'div.horizontal-cover-wrap:has-text("4:3")',
            'div[class*="cover-wrap"]:has-text("4:3"):has-text("动态")',
            'div:has-text("视频号动态"):has-text("4:3")',
            'div:has-text("横版封面"):has-text("4:3")',
        ]
        portrait_selectors = [
            'div.vertical-cover-wrap:has-text("个人主页卡片"):has-text("3:4")',
            'div.vertical-cover-wrap:has-text("3:4")',
            'div.vertical-cover-wrap:has-text("个人主页卡片")',
        ]

        if self.thumbnail_landscape_path:
            await self.set_single_thumbnail(
                page,
                self.thumbnail_landscape_path,
                landscape_selectors,
                ["编辑视频号动态封面", "编辑动态封面", "编辑封面"],
                "4:3 横版",
            )
        if self.thumbnail_portrait_path:
            await self.set_single_thumbnail(
                page,
                self.thumbnail_portrait_path,
                portrait_selectors,
                ["编辑个人主页卡片", "编辑封面"],
                "3:4 竖版",
            )

    async def prepare_video_for_publish(self, page: Page) -> None:
        await self.wait_for_realtime_verification(page)
        await self.fill_title_and_tags(page)
        await self.fill_description(page)
        # 合集不在这里选：此时视频还在上传，上传完成后表单会刷新，
        # 上传中选的合集会被重置/不绑定（"日志说选了、后台没加"的根因）。
        # 改到 wait_for_upload_complete 之后再选，见 upload()。

    async def upload(self, playwright: Playwright) -> None:
        tencent_logger.info(_msg("🧍", "先检查 cookie、视频文件和发布时间"))
        await self.validate_upload_args()
        tencent_logger.info(_msg("🥳", "上传前检查通过"))

        browser = await playwright.chromium.launch(**_build_launch_kwargs(headless=self.headless))
        context = await browser.new_context(storage_state=self.account_file)

        try:
            page = await context.new_page()
            start_task_browser_view(page, "tencent")
            tencent_logger.info(_msg("🌐", "正在打开视频号发布页"))
            await self.open_upload_page(page)
            size_mib = Path(self.file_path).stat().st_size / (1024 * 1024)
            tencent_logger.info(_msg("🏃", f"开始上传视频: {self.title}（{size_mib:.1f} MiB）"))

            await self.upload_video_file(page, self.file_path)
            await self.prepare_video_for_publish(page)
            await self.wait_for_upload_complete(page)
            tencent_logger.info(_msg("📝", "视频已就绪，正在设置合集和封面"))
            # 上传完成、表单稳定后再选合集（否则上传中选的会被重置）
            await self.apply_collection(page)
            await self.apply_original_statement(page)
            await self.set_thumbnail(page)

            if self.publish_strategy == TENCENT_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
                await self.set_schedule_time_tencent(page, self.publish_date)

            await self.set_short_title(page, self.title, self.short_title)
            await self.set_originality_claim(page)
            await self.submit_publish(page)

            await context.storage_state(path=self.account_file)
            tencent_logger.success(_msg("🥳", "cookie 更新完毕"))
        finally:
            await context.close()
            await browser.close()

    async def tencent_upload_video(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)

    async def main(self):
        await self.tencent_upload_video()


class TencentNote(TencentBaseUploader):
    def __init__(
        self,
        image_paths,
        note,
        tags,
        publish_date: datetime | int,
        account_file,
        title: str | None = None,
        publish_strategy: str = TENCENT_PUBLISH_STRATEGY_IMMEDIATE,
        debug: bool = DEBUG_MODE,
        headless: bool = LOCAL_CHROME_HEADLESS,
        is_draft: bool = False,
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
        self.is_draft = is_draft

    async def validate_upload_args(self):
        await self.validate_base_args()
        if not self.title or not str(self.title).strip():
            raise ValueError("图文模式下，title 是必须的")
        if not self.image_paths:
            raise ValueError("图文模式下，图片是必须的")

        if isinstance(self.image_paths, (str, Path)):
            self.image_paths = [self.image_paths]

        normalized_image_paths = []
        for image_path in self.image_paths:
            normalized_image_paths.append(str(self.validate_image_file(image_path)))
        self.image_paths = normalized_image_paths

    async def switch_to_note_mode(self, page: Page) -> None:
        raise NotImplementedError("请在 TencentNote.switch_to_note_mode 中补充视频号切换到图文发布模式的逻辑")

    async def upload_note_images(self, page: Page) -> None:
        raise NotImplementedError("请在 TencentNote.upload_note_images 中补充视频号图文图片上传逻辑")

    async def fill_note_title_and_tags(self, page: Page) -> None:
        raise NotImplementedError("请在 TencentNote.fill_note_title_and_tags 中补充视频号图文标题/话题填写逻辑")

    async def fill_note_body(self, page: Page) -> None:
        return None

    async def prepare_note_for_publish(self, page: Page) -> None:
        await self.fill_note_title_and_tags(page)
        await self.fill_note_body(page)
        await self.apply_collection(page)
        await self.apply_original_statement(page)

    async def upload_note_content(self, page: Page) -> None:
        await self.switch_to_note_mode(page)
        await self.upload_note_images(page)
        await self.prepare_note_for_publish(page)

    async def upload(self, playwright: Playwright) -> None:
        tencent_logger.info(_msg("🧍", "先检查 cookie、图文图片和发布时间"))
        await self.validate_upload_args()
        tencent_logger.info(_msg("🥳", "图文上传前检查通过"))

        browser = await playwright.chromium.launch(**_build_launch_kwargs(headless=self.headless))
        context = await browser.new_context(storage_state=self.account_file)
        context = await set_init_script(context)

        try:
            page = await context.new_page()
            start_task_browser_view(page, "tencent")
            await self.open_upload_page(page)
            tencent_logger.info(_msg("🏃", f"开始上传图文，共 {len(self.image_paths)} 张图片"))

            await self.upload_note_content(page)

            if self.publish_strategy == TENCENT_PUBLISH_STRATEGY_SCHEDULED and self.publish_date != 0:
                await self.set_schedule_time_tencent(page, self.publish_date)

            await self.submit_publish(page)

            await context.storage_state(path=self.account_file)
            tencent_logger.success(_msg("🥳", "cookie 更新完毕"))
        finally:
            await context.close()
            await browser.close()

    async def tencent_upload_note(self):
        async with async_playwright() as playwright:
            await self.upload(playwright)

    async def main(self):
        await self.tencent_upload_note()
