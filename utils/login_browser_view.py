"""Bridge an interactive login tab to the authenticated workbench."""
import asyncio
import json
import os
from pathlib import Path
from time import time
from typing import NamedTuple
from urllib.parse import urlsplit
from utils.task_diagnostics import track_task_page


LOGIN_BROWSER_ENV = "SAU_LOGIN_BROWSER_DIR"
DOUYIN_WINDOW_CLASS = "sau-douyin-login"
DOUYIN_INPUT_OBSERVER = """() => {
    let lastClick = null;
    Object.defineProperty(globalThis, '__sauReadLoginClick', { value: () => lastClick });
    window.addEventListener('click', (event) => {
        if (!event.isTrusted) return;
        const target = event.composedPath().find(node => node instanceof Element);
        lastClick = {
            at: Date.now(),
            tag: target?.localName ?? '',
            control: Boolean(target?.closest('button, a, input, label, [role="button"], [role="radio"], [role="tab"]'))
        };
    }, { capture: true, passive: true });
}"""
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
    track_task_page(page)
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


class LoginScreen(NamedTuple):
    window_id: str
    x: int
    y: int
    window_width: int
    window_height: int
    width: int
    height: int


async def focused_douyin_window():
    query = await asyncio.create_subprocess_exec(
        "xdotool", "search", "--onlyvisible", "--class", f"^{DOUYIN_WINDOW_CLASS}$",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    windows, _ = await query.communicate()
    if query.returncode:
        print("抖音容器鼠标不可用：未找到抖音登录的 X11 窗口", flush=True)
        return None
    focused = await asyncio.create_subprocess_exec(
        "xdotool", "getwindowfocus", "getwindowgeometry", "--shell", "%1", "getdisplaygeometry",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    raw, _ = await focused.communicate()
    lines = raw.decode().splitlines()
    fields = dict(line.split("=", 1) for line in lines if "=" in line)
    window_id = fields.get("WINDOW", "")
    if focused.returncode or window_id.encode() not in windows.split():
        print("抖音容器鼠标不可用：登录窗口未取得桌面焦点", flush=True)
        return None
    try:
        width, height = map(int, lines[-1].split())
        x, y, window_width, window_height = (int(fields[key]) for key in ("X", "Y", "WIDTH", "HEIGHT"))
    except (IndexError, KeyError, ValueError):
        print("抖音容器鼠标不可用：未读取到有效的 X11 屏幕尺寸", flush=True)
        return None
    if not window_id.isdecimal() or min(width, height, window_width, window_height) < 1:
        return None
    return LoginScreen(window_id, x, y, window_width, window_height, width, height)


async def capture_login_screen(screen):
    capture = await asyncio.create_subprocess_exec(
        "ffmpeg", "-v", "error", "-f", "x11grab", "-framerate", "1",
        "-video_size", f"{screen.width}x{screen.height}", "-draw_mouse", "0",
        "-i", os.environ["DISPLAY"] + "+0,0", "-frames:v", "1", "-threads", "1",
        "-vcodec", "mjpeg", "-f", "image2pipe", "pipe:1",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        image, _ = await asyncio.wait_for(capture.communicate(), timeout=3)
    except asyncio.TimeoutError:
        if capture.returncode is None:
            capture.kill()
        await capture.wait()
        return None
    return image if capture.returncode == 0 and image else None


async def apply_login_input(page, event, *, focus_page=False, window=None):
    if focus_page:
        await page.bring_to_front()
    if "text" in event:
        await page.keyboard.insert_text(event["text"])
    elif "key" in event:
        await page.keyboard.press(event["key"])
    else:
        viewport = page.viewport_size or await page.evaluate(
            "() => ({width: window.innerWidth, height: window.innerHeight})"
        )
        if window is not None:
            if await focused_douyin_window() != window:
                raise RuntimeError("登录窗口已切换")
            x = min(window.width - 1, int(event["x"] * window.width))
            y = min(window.height - 1, int(event["y"] * window.height))
            # Keep browser chrome outside the interactive region while using
            # the full X11 image as the coordinate reference.
            side = max(0, window.window_width - viewport["width"])
            top = max(0, window.window_height - viewport["height"])
            relative_x, relative_y = x - window.x, y - window.y
            if not (side <= relative_x < window.window_width - side
                    and top <= relative_y < window.window_height - side):
                raise RuntimeError("点击位置不在登录网页内")
            mouse = await asyncio.create_subprocess_exec(
                "xdotool", "mousemove", str(x), str(y),
                "sleep", "0.12", "click", "1", stderr=asyncio.subprocess.DEVNULL,
            )
            if await mouse.wait() != 0:
                raise RuntimeError("X11 鼠标输入失败")
            return "x11"
        x = event["x"] * viewport["width"]
        y = event["y"] * viewport["height"]
        if focus_page:
            await page.mouse.move(x, y)
            await asyncio.sleep(0.12)
            await page.mouse.click(x, y, delay=100)
        else:
            await page.mouse.click(x, y)
        return "browser"


async def report_douyin_click(page, mode, started, before):
    paths = {"x11": "容器鼠标", "browser": "浏览器鼠标"}
    try:
        events = await asyncio.gather(*(
            frame.evaluate("() => globalThis.__sauReadLoginClick?.() ?? null", isolated_context=False)
            for frame in page.frames
        ), return_exceptions=True)
        click = next((event for event in events if isinstance(event, dict) and event.get("at", 0) >= started), None)
        if click:
            tag = click["tag"]
            target = tag if tag in {"button", "a", "input", "label", "div", "span", "body", "svg"} else "其他元素"
            control = "控件" if click["control"] else "普通区域"
            feedback = f"页面收到原生点击，目标为 {target}（{control}）"
        elif before != page.url:
            feedback = "点击后页面地址发生变化"
        else:
            feedback = "输入命令已执行，页面未观测到原生点击事件"
        print(f"抖音验证点击诊断：{paths[mode]}，{feedback}", flush=True)
    except Exception:
        print(f"抖音验证点击诊断：{paths[mode]}，暂时无法读取页面事件", flush=True)


async def process_login_input(page, route, pending, processing, result, *, focus_page=False, window=None,
                              observe_click=False):
    try:
        pending.replace(processing)
    except FileNotFoundError:
        return
    try:
        event = json.loads(processing.read_text())
        delivered = False
        input_mode = None
        if event["url"] == route and route.partition("#")[0].rstrip("/") != "/platform" and time() - event["at"] < 8:
            try:
                started, before = int(time() * 1000), page.url
                input_mode = await asyncio.wait_for(
                    apply_login_input(page, event, focus_page=focus_page, window=window), timeout=4,
                )
                delivered = True
                if observe_click and input_mode:
                    try:
                        await asyncio.wait_for(report_douyin_click(page, input_mode, started, before), timeout=1)
                    except asyncio.TimeoutError:
                        print("抖音验证点击诊断：读取页面事件超时", flush=True)
            except Exception:
                pass
        temporary = result.with_suffix(".tmp")
        receipt = {"id": event["id"], "delivered": delivered}
        if window and input_mode:
            receipt["input_mode"] = input_mode
        temporary.write_text(json.dumps(receipt))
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
                    unavailable.write_text("external-page")
                    route = None
                if route is None:
                    frame.unlink(missing_ok=True)
                    pending.unlink(missing_ok=True)
                else:
                    before = target.url
                    window = image = None
                    use_screen = (platform == "douyin" and os.environ.get("SAU_WEB_CONTAINER") == "1"
                                  and os.environ.get("DISPLAY"))
                    if use_screen:
                        try:
                            await asyncio.wait_for(target.bring_to_front(), timeout=2)
                            window = await asyncio.wait_for(focused_douyin_window(), timeout=2)
                            if window:
                                image = await capture_login_screen(window)
                        except (FileNotFoundError, asyncio.TimeoutError):
                            pass
                        if image is None:
                            unavailable.write_text("screen-unavailable")
                            frame.unlink(missing_ok=True)
                            await asyncio.sleep(1.5)
                            continue
                    if image is None:
                        window = None
                        image = await asyncio.wait_for(target.screenshot(type="jpeg", quality=85, timeout=2000), timeout=3)
                    else:
                        route += "#x11-" + "-".join(map(str, window))
                    if target.url != before:
                        continue
                    await process_login_input(
                        target, route, pending, processing, result, focus_page=platform == "douyin",
                        observe_click=platform == "douyin", window=window,
                    )
                    if target.url == before:
                        temporary.write_bytes(image)
                        (directory / "browser-route").write_text(route)
                        temporary.replace(frame)
                        unavailable.unlink(missing_ok=True)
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
    track_task_page(page)
    directory = os.environ.get(TASK_BROWSER_ENV)
    if directory:
        task = asyncio.create_task(serve_task_browser_view(page, Path(directory), platform))
        page.on("close", lambda *_: task.cancel())


async def serve_task_browser_view(page, directory, platform):
    frame = directory / TASK_BROWSER_FRAME
    temporary = directory / TASK_BROWSER_NEXT_FRAME
    heartbeat = directory / TASK_BROWSER_HEARTBEAT
    domains = ("member.bilibili.com",) if platform == "bilibili" else LOGIN_DOMAINS.get(platform, ())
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
