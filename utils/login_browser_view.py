"""Bridge a running video-channel login tab to the authenticated workbench."""
import asyncio
import json
from time import time
from urllib.parse import urlsplit


LOGIN_BROWSER_ENV = "SAU_LOGIN_BROWSER_DIR"


async def serve_login_view(page, directory):
    frame = directory / "browser.jpg"
    temporary = directory / "browser-next.jpg"
    click = directory / "browser-click.json"
    heartbeat = directory / "browser-viewing"
    while not page.is_closed():
        try:
            if time() - heartbeat.stat().st_mtime < 8:
                url = urlsplit(page.url)
                path = url.path or "/"
                if (url.scheme == "https" and url.hostname == "channels.weixin.qq.com"
                        and not url.path.startswith("/platform/post/")):
                    if click.is_file():
                        event = json.loads(click.read_text())
                        click.unlink()
                        if event["url"] == path and path.rstrip("/") != "/platform" and time() - event["at"] < 5:
                            viewport = page.viewport_size
                            if viewport:
                                await asyncio.wait_for(page.mouse.click(
                                    event["x"] * viewport["width"], event["y"] * viewport["height"],
                                ), timeout=2)
                    image = await asyncio.wait_for(page.screenshot(type="jpeg", quality=85, timeout=2000), timeout=3)
                    if (urlsplit(page.url).path or "/") == path:
                        temporary.write_bytes(image)
                        (directory / "browser-route").write_text(path)
                        temporary.replace(frame)
                else:
                    frame.unlink(missing_ok=True)
                    click.unlink(missing_ok=True)
        except (FileNotFoundError, asyncio.TimeoutError):
            pass
        except Exception:
            if page.is_closed():
                return
        await asyncio.sleep(1.5)
