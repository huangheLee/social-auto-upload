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


def web_login_launch_options(**options):
    if os.environ.get(LOGIN_BROWSER_ENV):
        options["headless"] = True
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


async def apply_login_input(page, event):
    if "text" in event:
        await page.keyboard.insert_text(event["text"])
    elif "key" in event:
        await page.keyboard.press(event["key"])
    elif page.viewport_size:
        viewport = page.viewport_size
        await page.mouse.click(event["x"] * viewport["width"], event["y"] * viewport["height"])


async def serve_login_view(page, directory, platform="tencent"):
    frame = directory / "browser.jpg"
    temporary = directory / "browser-next.jpg"
    pending = directory / "browser-click.json"
    heartbeat = directory / "browser-viewing"
    while not page.is_closed():
        try:
            if time() - heartbeat.stat().st_mtime < 8:
                route = login_route(page.url, platform)
                if route is None:
                    frame.unlink(missing_ok=True)
                    pending.unlink(missing_ok=True)
                else:
                    if pending.is_file():
                        event = json.loads(pending.read_text())
                        pending.unlink()
                        if event["url"] == route and route.rstrip("/") != "/platform" and time() - event["at"] < 5:
                            await asyncio.wait_for(apply_login_input(page, event), timeout=2)
                    image = await asyncio.wait_for(page.screenshot(type="jpeg", quality=85, timeout=2000), timeout=3)
                    if login_route(page.url, platform) == route:
                        temporary.write_bytes(image)
                        (directory / "browser-route").write_text(route)
                        temporary.replace(frame)
        except (FileNotFoundError, asyncio.TimeoutError):
            pass
        except Exception:
            if page.is_closed():
                return
        await asyncio.sleep(1.5)
