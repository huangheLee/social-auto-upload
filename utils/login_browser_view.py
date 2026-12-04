"""Bridge an interactive login tab to the authenticated workbench."""
import asyncio
import json
import os
from pathlib import Path
from time import time
from urllib.parse import urlsplit


LOGIN_BROWSER_ENV = "SAU_LOGIN_BROWSER_DIR"
LOGIN_DOMAINS = {
    "tencent": ("channels.weixin.qq.com",),
    "alipay": ("alipay.com",),
    "baijiahao": ("baidu.com",),
    "dayu": ("dayu.com", "uc.cn"),
    "douyin": ("douyin.com",),
    "facebook": ("facebook.com",),
    "facebook-page": ("facebook.com", "meta.com"),
    "hupu": ("hupu.com", "qq.com"),
    "instagram": ("instagram.com", "facebook.com"),
    "kuaishou": ("kuaishou.com",),
    "wechat": ("mp.weixin.qq.com",),
    "weibo": ("weibo.com", "weibo.cn"),
    "xiaohongshu": ("xiaohongshu.com",),
    "xueqiu": ("xueqiu.com",),
    "youtube": ("youtube.com", "accounts.google.com"),
    "zhihu": ("zhihu.com",),
}
LOGIN_KEYS = {"Enter", "Tab", "Backspace", "Delete", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"}


def web_login_launch_options(*, use_container_display=False, **options):
    if os.environ.get(LOGIN_BROWSER_ENV):
        options["headless"] = not (
            use_container_display and os.environ.get("SAU_WEB_CONTAINER") == "1" and os.environ.get("DISPLAY")
        )
    if os.environ.get("SAU_WEB_CONTAINER") == "1" and options.get("channel") == "chrome":
        options["channel"] = "chromium"
    return options


def start_login_view(page, platform):
    directory = os.environ.get(LOGIN_BROWSER_ENV)
    if directory:
        task = asyncio.create_task(serve_login_view(page, Path(directory), platform))
        page.on("close", lambda *_: task.cancel())


def login_route(raw_url, platform):
    url = urlsplit(raw_url)
    host = url.hostname or ""
    if url.scheme != "https" or not any(
        host == domain or host.endswith("." + domain) for domain in LOGIN_DOMAINS[platform]
    ):
        return None
    path = url.path or "/"
    if platform == "tencent":
        return None if host != "channels.weixin.qq.com" or path.startswith("/platform/post/") else path
    return host + path


async def apply_login_input(page, event, *, focus_page=False):
    if focus_page:
        await page.bring_to_front()
    if "text" in event:
        await page.keyboard.insert_text(event["text"])
    elif "key" in event:
        await page.keyboard.press(event["key"])
    elif page.viewport_size:
        viewport = page.viewport_size
        x = event["x"] * viewport["width"]
        y = event["y"] * viewport["height"]
        if focus_page:
            await page.mouse.move(x, y)
            await asyncio.sleep(0.12)
            await page.mouse.click(x, y, delay=100)
        else:
            await page.mouse.click(x, y)
    else:
        raise RuntimeError("登录浏览器没有可用的视口")


async def process_login_input(page, route, pending, processing, result, *, focus_page=False):
    try:
        pending.replace(processing)
    except FileNotFoundError:
        return
    try:
        event = json.loads(processing.read_text())
        delivered = False
        if event["url"] == route and route.partition("#")[0].rstrip("/") != "/platform" and time() - event["at"] < 8:
            try:
                await asyncio.wait_for(apply_login_input(page, event, focus_page=focus_page), timeout=2)
                delivered = True
            except Exception:
                pass
        temporary = result.with_suffix(".tmp")
        temporary.write_text(json.dumps({"id": event["id"], "delivered": delivered}))
        temporary.replace(result)
    finally:
        processing.unlink(missing_ok=True)


async def serve_login_view(page, directory, platform="tencent"):
    frame = directory / "browser.jpg"
    temporary = directory / "browser-next.jpg"
    pending = directory / "browser-click.json"
    processing = directory / "browser-click-processing.json"
    result = directory / "browser-input-result.json"
    heartbeat = directory / "browser-viewing"
    unavailable = directory / "browser-unavailable"
    popups = []

    def register_popup(popup):
        popups.append(popup)
        popup.on("popup", register_popup)

    page.on("popup", register_popup)
    while not page.is_closed():
        try:
            if time() - heartbeat.stat().st_mtime < 8:
                target = page
                route = login_route(page.url, platform)
                outside_window = False
                for index in range(len(popups) - 1, -1, -1):
                    popup = popups[index]
                    if popup.is_closed():
                        continue
                    popup_route = login_route(popup.url, platform)
                    if popup_route:
                        target = popup
                        route = f"{popup_route}#window-{index + 1}"
                        break
                    if platform == "douyin" and urlsplit(popup.url).scheme in {"http", "https"}:
                        outside_window = True
                        break
                if outside_window or (
                    platform == "douyin" and route is None and urlsplit(target.url).scheme in {"http", "https"}
                ):
                    unavailable.touch()
                    route = None
                else:
                    unavailable.unlink(missing_ok=True)
                if route is None:
                    frame.unlink(missing_ok=True)
                    pending.unlink(missing_ok=True)
                else:
                    before = target.url
                    await process_login_input(
                        target, route, pending, processing, result, focus_page=platform == "douyin",
                    )
                    image = await asyncio.wait_for(target.screenshot(type="jpeg", quality=85, timeout=2000), timeout=3)
                    if target.url == before:
                        temporary.write_bytes(image)
                        (directory / "browser-route").write_text(route)
                        temporary.replace(frame)
        except (FileNotFoundError, asyncio.TimeoutError):
            pass
        except Exception:
            if page.is_closed():
                return
        await asyncio.sleep(1.5)


TASK_BROWSER_ENV = "SAU_TASK_BROWSER_DIR"
TASK_BROWSER_FRAME = "task-browser.jpg"
TASK_BROWSER_NEXT_FRAME = "task-browser-next.jpg"
TASK_BROWSER_HEARTBEAT = "task-browser-viewing"


def start_task_browser_view(page, platform):
    directory = os.environ.get(TASK_BROWSER_ENV)
    if directory:
        task = asyncio.create_task(serve_task_browser_view(page, Path(directory), platform))
        page.on("close", lambda *_: task.cancel())


async def serve_task_browser_view(page, directory, platform):
    frame = directory / TASK_BROWSER_FRAME
    temporary = directory / TASK_BROWSER_NEXT_FRAME
    heartbeat = directory / TASK_BROWSER_HEARTBEAT
    domains = LOGIN_DOMAINS.get(platform, ())
    clock = asyncio.get_running_loop().time
    try:
        while not page.is_closed():
            started = clock()
            try:
                if time() - heartbeat.stat().st_mtime < 8:
                    before = page.url
                    url = urlsplit(before)
                    host = url.hostname or ""
                    if url.scheme == "https" and any(host == domain or host.endswith("." + domain) for domain in domains):
                        image = await asyncio.wait_for(
                            page.screenshot(type="jpeg", quality=60, scale="css", timeout=2000), timeout=3,
                        )
                        if page.url == before:
                            temporary.write_bytes(image)
                            temporary.replace(frame)
                    else:
                        frame.unlink(missing_ok=True)
            except (OSError, asyncio.TimeoutError):
                pass
            except Exception:
                if page.is_closed():
                    return
            await asyncio.sleep(max(0, 0.5 - (clock() - started)))
    finally:
        temporary.unlink(missing_ok=True)
        frame.unlink(missing_ok=True)
