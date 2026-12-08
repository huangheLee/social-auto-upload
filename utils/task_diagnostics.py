"""Diagnostic output shared by the workbench and its command processes."""

import asyncio
from contextvars import ContextVar
from datetime import datetime
import re
from urllib.parse import urlsplit


TASK_DEBUG_ENV = "SAU_TASK_DEBUG"
TASK_LOG_LINES = 1200
POST_PUBLISH_FAILURE = 3
HTML_LIMIT = 16_000
task_browser_diagnostics = ContextVar("task_browser_diagnostics", default=None)
ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
SECRET_HEADERS = re.compile(r"(?i)\b(?:authorization|proxy-authorization|set-cookie|cookie)\s*:\s*[^\r\n]+")
SECRET_PARAM = re.compile(
    r"""(?ix)(\b(?:token|access_token|refresh_token|sessionid|session_id|session_key|password|passwd|api_key|"""
    r"""client_secret|csrf_token|xsrf_token|sessdata|cookie|authorization)["']?\s*[:=]\s*)"""
    r"""("[^"\r\n]*"|'[^'\r\n]*'|[^\s&"'<>;,]+)"""
)
URL_AUTH = re.compile(r"(://)[^\s/@]+:[^\s/@]+@")


def redact_task_output(text: str) -> str:
    text = ANSI_ESCAPE.sub("", text)
    text = SECRET_HEADERS.sub(lambda match: match[0].split(":", 1)[0] + ": [已隐藏]", text)
    def hide_value(match):
        quote = match[2][0] if match[2][0] in {'"', "'"} else ""
        return f"{match[1]}{quote}[已隐藏]{quote}"

    text = SECRET_PARAM.sub(hide_value, text)
    return URL_AUTH.sub(r"\1[已隐藏]@", text)


def task_debug_line(message: str) -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S} | DEBUG: {message}\n"


PAGE_HTML = """limit => {
    const body = document.body;
    if (!body) return '';
    const copy = body.cloneNode(true);
    copy.querySelectorAll('script, style, template, noscript, svg, canvas, [hidden], [aria-hidden="true"]').forEach(node => node.remove());
    for (const node of [copy, ...copy.querySelectorAll('*')]) {
        if (node.matches('textarea, [contenteditable]:not([contenteditable="false"])')) {
            node.textContent = '[表单内容已隐藏]';
        }
        for (const {name, value} of [...node.attributes]) {
            if (name === 'href' || (name === 'src' && node.matches('iframe'))) {
                try {
                    const url = new URL(value, document.baseURI);
                    if (url.protocol === 'https:' || url.protocol === 'http:') {
                        node.setAttribute(name, url.origin + url.pathname);
                        continue;
                    }
                } catch {}
            }
            if (!/^(id|class|role|type|placeholder|aria-label|aria-expanded|aria-disabled|aria-checked|contenteditable|disabled|checked|selected|maxlength)$/i.test(name)) {
                node.removeAttribute(name);
            }
        }
    }
    return copy.outerHTML.replace(/<!--[^]*?-->/g, '').slice(0, limit);
}"""


class TaskBrowserDiagnostics:
    def __init__(self):
        self.pages = {}

    async def capture(self, page):
        frame_html = []
        frames = [(frame, urlsplit(frame.url)) for frame in page.frames]
        if not frames:
            return
        top_host = frames[0][1].hostname
        frames.sort(key=lambda item: item[1].hostname != top_host)
        for frame, route in frames[:3]:
            if route.scheme not in {"http", "https"} or not route.hostname:
                continue
            try:
                html = await asyncio.wait_for(frame.evaluate(PAGE_HTML, HTML_LIMIT), timeout=1.5)
            except Exception:
                continue
            if html:
                frame_html.append((route.hostname + route.path, redact_task_output(html)))
        if frame_html:
            self.pages[page]["snapshot"] = frame_html
            self.pages[page]["captured_at"] = datetime.now().strftime("%H:%M:%S")

    def track(self, page):
        if page in self.pages:
            return
        ready = asyncio.Event()
        page.on("domcontentloaded", lambda *_: ready.set())
        self.pages[page] = {"snapshot": [], "task": asyncio.create_task(self.watch(page, ready))}

    async def watch(self, page, ready):
        while not page.is_closed():
            ready.clear()
            await self.capture(page)
            try:
                await asyncio.wait_for(ready.wait(), timeout=3)
            except asyncio.TimeoutError:
                pass

    async def report(self):
        for page in list(self.pages)[-2:]:
            if not page.is_closed():
                await self.capture(page)
        snapshots = [(item["snapshot"], item["captured_at"]) for item in self.pages.values() if item["snapshot"]]
        if not snapshots:
            print(task_debug_line("失败页面 HTML 不可用 · 当前任务未取得浏览器页面快照。"), end="", flush=True)
            return
        for frames, captured_at in snapshots[-2:]:
            for route, html in frames:
                print(task_debug_line(f"失败页面 HTML 开始 · {route} · 采集于 {captured_at}"), end="", flush=True)
                for line in html.splitlines():
                    for offset in range(0, len(line), 3000):
                        print(line[offset:offset + 3000], flush=True)
                if len(html) >= HTML_LIMIT:
                    print(f"页面 HTML 已截取前 {HTML_LIMIT} 字符。", flush=True)
                print(task_debug_line("失败页面 HTML 结束"), end="", flush=True)

    async def close(self):
        tasks = [item["task"] for item in self.pages.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def track_task_page(page):
    diagnostics = task_browser_diagnostics.get()
    if diagnostics is not None:
        diagnostics.track(page)


async def new_task_page(context):
    page = await context.new_page()
    track_task_page(page)
    return page


async def capture_task_page(page):
    diagnostics = task_browser_diagnostics.get()
    if diagnostics is not None and page in diagnostics.pages and not page.is_closed():
        await diagnostics.capture(page)
