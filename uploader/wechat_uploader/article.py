"""微信公众号图文发布：标题、摘要、正文、封面与多步发表确认。

微信公众号正文编辑器（UEditor / ProseMirror）会过滤外部样式，且发表前需要连过
创作来源声明、发表方式、群发确认和管理员扫码验证。扫码验证只能由账号管理员
本人完成，本模块在检测到验证二维码后暂停并明确提示，不代劳、不绕过。
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
from datetime import datetime
from html import unescape
from pathlib import Path
from time import monotonic, time
from urllib.parse import urlsplit
from uuid import uuid4

from patchright.async_api import Error as BrowserError, Page, TimeoutError as BrowserTimeoutError, async_playwright, expect

from utils.login_browser_view import start_task_browser_view
from utils.task_diagnostics import redact_task_output, task_debug_line
from utils.article_render import load_article
from uploader.wechat_uploader.constants import (
    WECHAT_ARTICLE_PATH, WECHAT_ARTICLE_TITLE_MAX, WECHAT_AUTHOR_MAX,
    WECHAT_DIGEST_MAX, WECHAT_IMAGE_SUFFIXES, WECHAT_TIMEZONE, WECHAT_ORIGINALITY,
    WECHAT_DEFAULT_SOURCE_DECLARATION, WECHAT_SOURCE_DECLARATIONS,
)
from uploader.wechat_uploader.session import (
    browser_launch_kwargs, load_wechat_identity, read_wechat_identity, read_wechat_token,
)


TITLE_EDITOR = (
    '.title-editor__input [contenteditable="true"], #title-editor .ProseMirror[contenteditable="true"], '
    '.title-editor__input[contenteditable="true"], input#title, input[name="title"]'
)
EDUCATION_DIALOG = ".weui-desktop-dialog__wrp.education-dialog"
COVER_BOX = '.appmsg_cover, .cover, [class*="cover_area"]'
COVER_TRIGGER = re.compile(r"^(?:拖拽\s*或\s*选择封面|(?:选择|添加|更换)封面)$")
COVER_LIBRARY_LABEL = "从图片库选择"
BODY_EDITOR = (
    '#ueditor_0 .ProseMirror[contenteditable="true"], '
    '.ProseMirror[contenteditable="true"]:not(.title-editor__input, .title-editor__input *, #title-editor *)'
)
DIGEST_INPUT = '#js_description'
COVER_DIALOG = (
    '[role="dialog"]:visible, .weui-desktop-dialog__wrp:visible, '
    '.weui-desktop-dialog:visible, .dialog:visible'
)
COVER_PREVIEW = r"""boxes => [...new Set(boxes.flatMap(box => {
    const sources = [];
    for (const node of [box, ...box.querySelectorAll('*')]) {
        if (!node.getClientRects().length || getComputedStyle(node).visibility !== 'visible') continue;
        if (node instanceof HTMLImageElement && node.complete && node.naturalWidth)
            sources.push(node.currentSrc || node.src);
        for (const pseudo of [null, '::before', '::after']) {
            const background = getComputedStyle(node, pseudo).backgroundImage;
            for (const match of background.matchAll(/url\(["']?(.*?)["']?\)/g)) sources.push(match[1]);
        }
    }
    return sources.filter(Boolean);
}))]"""
FAILURE_HTML_LIMIT = 48_000


def wechat_body_image_clipboard(image: Path) -> tuple[str, str]:
    data = image.read_bytes()
    suffix = image.suffix.lower()
    # Chromium's system clipboard accepts PNG. Keep animated media as files.
    if suffix == ".gif":
        mime = "image/gif"
    elif suffix == ".webp" and len(data) > 20 and data[12:16] == b"VP8X" and data[20] & 2:
        mime = "image/webp"
    else:
        mime = "image/png"
        if suffix != ".png":
            from cv2 import IMREAD_UNCHANGED, imdecode, imencode
            from numpy import frombuffer, uint8

            pixels = imdecode(frombuffer(data, dtype=uint8), IMREAD_UNCHANGED) if data else None
            if pixels is None:
                raise ValueError("无法解码图片")
            encoded, png = imencode(".png", pixels)
            if not encoded:
                raise ValueError("无法转换图片为 PNG")
            data = png.tobytes()
    return mime, base64.b64encode(data).decode("ascii")


async def find_recent_wechat_publication(page: Page, token: str, title: str, submitted_at: int) -> str | None:
    response = None
    try:
        response = await page.request.get("https://mp.weixin.qq.com/cgi-bin/appmsgpublish", params={
            "sub": "list", "search_field": "null", "begin": 0, "count": 10, "query": "",
            "type": "101_1", "free_publish_type": 1, "sub_action": "list_ex",
            "token": token, "lang": "zh_CN", "f": "json", "ajax": 1,
        }, headers={"Referer": build_article_url(token), "X-Requested-With": "XMLHttpRequest"},
            timeout=3500, max_redirects=0)
        if not response.ok:
            return None
        records = json.loads((await response.json())["publish_page"])["publish_list"]
    except (BrowserError, ValueError, KeyError, TypeError):
        return None
    finally:
        if response is not None:
            try:
                await response.dispose()
            except BrowserError:
                pass

    if not isinstance(records, list):
        return None
    for record in records:
        try:
            info = json.loads(record["publish_info"])
            sent_at = (info.get("sent_info") or {}).get("time")
            for article in info["appmsgex"]:
                if " ".join(unescape(article["title"]).split()) != " ".join(title.split()):
                    continue
                timestamp = int(sent_at or article.get("create_time") or 0)
                if timestamp < submitted_at:
                    continue
                link = article["link"]
                parsed = urlsplit(link)
                if (parsed.scheme in {"http", "https"} and parsed.netloc == "mp.weixin.qq.com"
                        and (parsed.path == "/s" or parsed.path.startswith("/s/"))):
                    return link
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return None


async def log_wechat_failure_html(page: Page) -> None:
    snapshot = await asyncio.wait_for(page.evaluate("""() => {
        const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible'
            && !node.closest('[aria-hidden="true"]');
        const dialogs = [...document.querySelectorAll(
            '.weui-desktop-dialog, .weui-desktop-dialog__wrp, [role="dialog"], [aria-modal="true"]'
        )].filter(visible);
        const windows = dialogs.filter(node => !dialogs.some(other => other !== node && node.contains(other))).slice(-2);
        const selectors = '.appmsg_cover, .cover, [class*="cover_area"], '
            + '[class*="claim-source"], [class*="claim_source"], [role="alert"], .weui-desktop-form__error';
        const regions = [...document.querySelectorAll(selectors)].filter(visible);
        const actions = [...document.querySelectorAll('button, a, [role="button"]')].filter(node =>
            /^(发表|发布|创作来源(?:\\s*未添加)?(?:\\s*icon)?)$/.test(node.textContent.trim()) && visible(node));
        const roots = windows.length ? windows : [...new Set([...regions, ...actions])].slice(0, 16);
        const html = roots.map(node => {
            const copy = node.cloneNode(true);
            const originals = [node, ...node.querySelectorAll('*')];
            const clones = [copy, ...copy.querySelectorAll('*')];
            originals.forEach((item, index) => {
                if (item.matches('input[type="radio"], input[type="checkbox"]'))
                    clones[index].toggleAttribute('checked', item.checked);
                if (item.matches('option')) clones[index].toggleAttribute('selected', item.selected);
            });
            copy.querySelectorAll('script, style, template').forEach(item => item.remove());
            for (const item of [copy, ...copy.querySelectorAll('*')]) {
                for (const { name, value } of [...item.attributes]) {
                    const secretValue = name === 'value' && item.matches('input:not([type="radio"], [type="checkbox"])');
                    if (secretValue || /^on/i.test(name) || /^(?:srcdoc|data-(?:token|cookie|secret|password|sessionid))$/i.test(name)
                        || /data:image|base64,/i.test(value)) item.removeAttribute(name);
                }
                if (item.matches('textarea, [contenteditable="true"]')) item.textContent = '[表单内容已隐藏]';
                if (item.matches('img') && /qr.?code|二维码/i.test([item.id, item.className, item.alt, item.src].join(' '))) {
                    item.removeAttribute('src');
                    item.removeAttribute('srcset');
                }
            }
            return copy.outerHTML;
        }).join('\\n');
        return { section: windows.length ? '当前弹窗' : '编辑器相关区域', html };
    }"""), timeout=5)
    html = redact_task_output(snapshot["html"])
    if not html:
        print(task_debug_line("页面 HTML：当前没有可见的弹窗或编辑器控件。"), end="", flush=True)
        return
    print(task_debug_line(f"失败页面 HTML 开始 · {snapshot['section']}"), end="", flush=True)
    for line in html[:FAILURE_HTML_LIMIT].splitlines():
        for offset in range(0, len(line), 3000):
            print(line[offset:offset + 3000], flush=True)
    if len(html) > FAILURE_HTML_LIMIT:
        print(f"HTML 超过 {FAILURE_HTML_LIMIT} 字符，已截断。", flush=True)
    print(task_debug_line("失败页面 HTML 结束"), end="", flush=True)


async def dismiss_wechat_editor_guide(page: Page) -> bool:
    dialog = page.locator(EDUCATION_DIALOG).filter(visible=True)
    if not await dialog.count():
        return False
    guide = dialog.first
    close = guide.locator('.weui-desktop-dialog__close-btn, [aria-label="关闭"], [title="关闭"]').filter(visible=True)
    if not await close.count():
        close = guide.get_by_text(re.compile(r"^(关闭|跳过|跳过引导|我知道了|完成)$")).filter(visible=True)
    if await close.count() != 1:
        raise RuntimeError("微信公众号编辑器的新手引导挡住了表单，未找到唯一的关闭入口")
    await close.click(timeout=5000)
    await expect(dialog).to_have_count(0, timeout=5000)
    print("已关闭微信公众号编辑器的新手引导。", flush=True)
    return True


async def find_wechat_cover_box(page: Page):
    boxes = page.locator(COVER_BOX).filter(visible=True)
    indices = await boxes.evaluate_all("""boxes => {
        const digest = document.querySelector('#js_description');
        if (!digest) return [];
        const right = digest.getBoundingClientRect();
        return boxes.flatMap((box, index) => {
            const left = box.getBoundingClientRect();
            return left.right <= right.left + 4 && left.bottom > right.top && left.top < right.bottom
                ? [{ index, gap: right.left - left.right, top: Math.abs(right.top - left.top), area: left.width * left.height }]
                : [];
        }).sort((a, b) => a.gap - b.gap || a.top - b.top || b.area - a.area).map(box => box.index);
    }""")
    if indices:
        return boxes.nth(indices[0])
    labelled = boxes.filter(has=page.get_by_text(COVER_TRIGGER))
    if await labelled.count() == 1:
        return labelled
    editor_cover = page.locator(".appmsg_cover").filter(visible=True)
    if await editor_cover.count() == 1:
        return editor_cover
    if await boxes.count() == 1:
        return boxes
    raise RuntimeError("微信公众号编辑器中无法定位摘要左侧的「选择封面」")


async def open_wechat_cover_library(page: Page, cover_box) -> None:
    trigger = cover_box.get_by_text(COVER_TRIGGER).filter(visible=True)
    if await trigger.count() == 1:
        await trigger.click(timeout=5000)
    else:
        await cover_box.click(position={"x": 20, "y": 20}, timeout=5000)
    # The toolbar action is an li. Only the cover popover uses this link.
    links = page.locator("a.pop-opr__button.js_imagedialog").filter(
        has_text=re.compile(f"^{COVER_LIBRARY_LABEL}$"), visible=True,
    )
    local_links = cover_box.locator("a.pop-opr__button.js_imagedialog").filter(
        has_text=re.compile(f"^{COVER_LIBRARY_LABEL}$"), visible=True,
    )
    entry = local_links if await local_links.count() else links
    try:
        await expect(entry).to_have_count(1, timeout=5000)
    except AssertionError as exc:
        raise RuntimeError("微信公众号封面弹层没有唯一可见的「从图片库选择」入口") from exc
    await entry.click(timeout=5000)


async def prepare_wechat_square_cover(page: Page, crop_dialog) -> None:
    square = crop_dialog.locator(".cover-preview-card").filter(
        has=page.locator(".card-title").filter(has_text=re.compile(r"^\s*1\s*[:：]\s*1\s*(?:[(（]|$)")),
    )
    if not await square.count():
        return
    await expect(square).to_have_count(1, timeout=5000)
    active = square.locator(".card-content.select")
    if not await active.count():
        await square.locator(".card-content").click(timeout=5000)
    await expect(active).to_be_visible(timeout=5000)
    await page.wait_for_function("""() => {
        const holder = document.querySelector('.weui-desktop-dialog .cover-edit-new .jcrop-holder');
        const frame = holder?.querySelector('.jcrop-hline')?.parentElement?.parentElement;
        if (!holder || !frame) return false;
        const image = holder.getBoundingClientRect(), box = frame.getBoundingClientRect();
        return box.width > 1 && Math.abs(box.width - box.height) <= 2
            && box.left >= image.left - 1 && box.top >= image.top - 1
            && box.right <= image.right + 1 && box.bottom <= image.bottom + 1;
    }""", timeout=8000)
    # Move the square frame toward the center so the crop editor commits it.
    move = await square.evaluate("""card => {
        const holder = card.closest('.cover-edit-new')?.querySelector('.jcrop-holder');
        const frame = holder?.querySelector('.jcrop-hline')?.parentElement?.parentElement;
        const tracker = frame?.querySelector('.jcrop-tracker');
        if (!holder || !frame || !tracker) return null;
        const image = holder.getBoundingClientRect(), box = frame.getBoundingClientRect();
        if (box.width < 1 || Math.abs(box.width - box.height) > 2) return null;
        const x = box.left + box.width / 2, y = box.top + box.height / 2;
        if (document.elementFromPoint(x, y) !== tracker) return null;
        let dx = Math.round((image.left + image.right) / 2 - x);
        let dy = Math.round((image.top + image.bottom) / 2 - y);
        if (Math.abs(dx) < 1 && Math.abs(dy) < 1) {
            dx = image.right - box.right >= 2 ? 2 : box.left - image.left >= 2 ? -2 : 0;
            dy = image.bottom - box.bottom >= 2 ? 2 : box.top - image.top >= 2 ? -2 : 0;
        }
        return dx || dy ? { x, y, dx, dy } : null;
    }""", timeout=3000)
    if move:
        x, y = move["x"], move["y"]
        await page.mouse.move(x, y)
        await page.mouse.down()
        try:
            await page.mouse.move(x + move["dx"], y + move["dy"], steps=4)
        finally:
            await page.mouse.up()
    print("微信公众号封面裁剪：已检查 1:1 转发卡片。", flush=True)


async def confirm_wechat_cover_preview(page: Page, cover_box, previous, timeout: int = 60) -> None:
    dialogs = page.locator(".weui-desktop-dialog:visible")
    crop_dialog = dialogs.filter(has=page.locator(".cover-edit-new, .jcrop-holder")).or_(
        dialogs.filter(has=page.locator(".weui-desktop-dialog__title").filter(
            has_text=re.compile(r"^(?:编辑封面|裁剪封面|选择封面尺寸)$"),
        ))
    )
    confirm = crop_dialog.locator(".weui-desktop-dialog__ft").get_by_role(
        "button", name=re.compile(r"^(?:确认|确定|完成)$")
    ).filter(visible=True)
    deadline = monotonic() + timeout
    confirmed = False
    crop_seen = False
    while monotonic() < deadline:
        crop_count = await crop_dialog.count()
        if crop_count == 1:
            if not crop_seen:
                print("已打开微信公众号「编辑封面」，正在等待底部的确认按钮。", flush=True)
                crop_seen = True
            if not confirmed and await confirm.count() == 1 and await confirm.is_enabled():
                await prepare_wechat_square_cover(page, crop_dialog)
                label = (await confirm.inner_text(timeout=3000)).strip()
                await confirm.click(timeout=5000)
                confirmed = True
                print(f"微信公众号封面裁剪：已点击「{label}」。", flush=True)
        elif crop_count == 0 and set(await cover_box.evaluate_all(COVER_PREVIEW)) - previous:
            return
        await asyncio.sleep(0.25)

    titles = await dialogs.locator(".weui-desktop-dialog__title:visible").all_text_contents()
    labels = await dialogs.locator(".weui-desktop-dialog__ft button:visible").all_text_contents()
    details = [f"当前弹窗：{'、'.join(titles)[:120]}" if titles else "",
               f"底部按钮：{'、'.join(labels)[:120]}" if labels else ""]
    reason = ("封面裁剪已确认，但编辑器未显示封面预览" if confirmed else
              "编辑封面弹窗的确认按钮未就绪" if crop_seen else "图片库选图后未进入编辑封面步骤")
    raise RuntimeError(f"微信公众号{reason}（等待 {timeout} 秒）" + "".join(f"。{detail}" for detail in details if detail))


async def wait_for_wechat_publish_button(page: Page, timeout: float = 30):
    """Only use the visible editor action before entering the publish dialogs."""
    dialog_ancestors = '[role="dialog"] *, [aria-modal="true"] *, .weui-desktop-dialog__wrp *, .dialog *'
    editor_button = page.locator("button.mass_send:visible").filter(has_text=re.compile(r"^发表$"))
    fallback_buttons = page.get_by_role("button", name="发表", exact=True).or_(
        page.locator("button, a, [role='button']").filter(has_text=re.compile(r"^发表$"))
    ).and_(page.locator(f":not({dialog_ancestors})")).filter(visible=True)
    await page.evaluate("() => document.activeElement?.blur()")
    deadline = monotonic() + timeout
    states = []
    blocker = ""
    position_detail = ""
    scroll_attempts = 0
    while True:
        buttons = editor_button if await editor_button.count() == 1 else fallback_buttons
        states = await buttons.evaluate_all("""nodes => nodes.map(node => {
            const disabled = node.closest(':disabled, [aria-disabled="true"], [disabled], .disabled, '
                + '.is-disabled, .weui-desktop-btn_disabled, .weui-desktop-btn_loading, [aria-busy="true"]');
            return disabled || getComputedStyle(node).pointerEvents === 'none' ? '不可用' : '可用';
        })""")
        enabled = [index for index, state in enumerate(states) if state == "可用"]
        if len(enabled) == 1:
            candidate = buttons.nth(enabled[0])
            try:
                alignment = "center" if scroll_attempts % 2 == 0 else "end"
                scroll_attempts += 1
                geometry = await candidate.evaluate("""(node, block) => {
                    node.scrollIntoView({ block, inline: 'nearest', behavior: 'instant' });
                    const rect = node.getBoundingClientRect();
                    const { clientWidth, clientHeight } = document.documentElement;
                    return {
                        clipped: rect.top < 0 || rect.bottom > clientHeight || rect.left < 0 || rect.right > clientWidth,
                        top: Math.round(rect.top), bottom: Math.round(rect.bottom), viewportHeight: clientHeight,
                    };
                }""", alignment, timeout=2500)
                position_detail = f"滚动后按钮纵向范围 {geometry['top']}–{geometry['bottom']} px，视口高度 {geometry['viewportHeight']} px"
                if scroll_attempts == 1:
                    print(f"已滚动到微信公众号「发表」按钮。{position_detail}。", flush=True)
                # Check that the editor action can receive clicks without
                # triggering submission or bypassing a blocking overlay.
                await candidate.click(trial=True, timeout=3000)
                return candidate, None, False
            except BrowserTimeoutError as exc:
                if monotonic() < deadline and await dismiss_wechat_editor_guide(page):
                    continue
                hit = await candidate.evaluate("""node => {
                    const rect = node.getBoundingClientRect();
                    const left = rect.left + node.clientLeft;
                    const top = rect.top + node.clientTop;
                    const width = node.clientWidth;
                    const height = node.clientHeight;
                    const ownerAt = (x, y) => document.elementFromPoint(left + x, top + y);
                    const center = ownerAt(width / 2, height / 2);
                    const hasModal = [...document.querySelectorAll('.weui-desktop-dialog, [role="dialog"], [aria-modal="true"]')]
                        .some(dialog => dialog.getClientRects().length && getComputedStyle(dialog).visibility === 'visible'
                            && !dialog.closest('[aria-hidden="true"]'));
                    const keyboardReady = node.matches('button.mass_send:not(:disabled)') && !hasModal
                        && node.contains(center) && rect.top >= 0 && rect.left >= 0
                        && rect.bottom <= document.documentElement.clientHeight
                        && rect.right <= document.documentElement.clientWidth;
                    const blocker = center && !node.contains(center)
                        ? [center.tagName.toLowerCase(), center.id && '#' + center.id,
                           ...Array.from(center.classList).slice(0, 3).map(name => '.' + name)].filter(Boolean).join('')
                        : '';
                    for (const [dx, dy] of [[0.25, 0.5], [0.75, 0.5], [0.5, 0.25], [0.5, 0.75]]) {
                        const point = { x: width * dx, y: height * dy };
                        if (node.contains(ownerAt(point.x, point.y))) return { point, blocker, keyboardReady };
                    }
                    return { point: null, blocker, keyboardReady };
                }""", timeout=1500)
                if hit["blocker"]:
                    blocker = f"按钮中心的拦截元素：{hit['blocker']}"
                elif "element is not stable" in str(exc):
                    blocker = "浏览器报告按钮位置仍在变化"
                elif "outside of the viewport" in str(exc):
                    blocker = "浏览器报告按钮位于视口外"
                if hit["point"]:
                    try:
                        await candidate.click(trial=True, position=hit["point"], timeout=1800)
                        return candidate, hit["point"], False
                    except BrowserTimeoutError:
                        pass
                if hit.get("keyboardReady"):
                    focused = await candidate.evaluate("""node => {
                        if (!node.matches('button.mass_send:not(:disabled)') || node.getAttribute('aria-disabled') === 'true')
                            return false;
                        node.focus({ preventScroll: true });
                        return node.ownerDocument.activeElement === node;
                    }""", timeout=3000)
                    if focused:
                        print("微信公众号「发表」按钮完整可见并已获得焦点，将使用回车键提交。", flush=True)
                        return candidate, None, True
        if monotonic() >= deadline:
            break
        await asyncio.sleep(0.35)

    errors = page.locator(
        '[role="alert"]:visible, .weui-desktop-form__tips:visible, .weui-desktop-form__error:visible, '
        '.weui-desktop-form__msg:visible, .weui-desktop-toast:visible, .weui-desktop-dialog__title:visible'
    )
    hints = "；".join(dict.fromkeys(" ".join(value.split()) for value in await errors.all_text_contents() if value.strip()))
    if not states:
        reason = "编辑器内未找到可见的「发表」按钮"
    elif not enabled:
        reason = f"编辑器内 {len(states)} 个「发表」按钮均不可用"
    elif len(enabled) > 1:
        reason = "编辑器内有多个可用的「发表」按钮，无法确定目标"
    else:
        reason = "「发表」按钮被页面浮层遮挡或仍在加载"
        if position_detail and geometry["clipped"]:
            reason = "滚动后「发表」按钮仍未在浏览器视口内完整显示"
    detail = "".join(f"。{value[:200]}" for value in (blocker, position_detail) if value)
    raise RuntimeError(f"微信公众号未开始发表：{reason}{detail}" + (f"。页面提示：{hints[:240]}" if hints else ""))


async def wait_for_wechat_cover_upload(library, ready, timeout: int = 180) -> None:
    started = monotonic()
    last_report = 0
    progress = library.get_by_text(
        re.compile(r"^(?:正在上传(?:图片)?|上传中)(?:[.。… ]|\d{1,3}%)*$")
    ).filter(visible=True)
    errors = library.get_by_text(
        re.compile(r"^(?:图片上传失败|上传失败|图片大小超限|图片格式不支持)(?:[：:].*)?$")
    ).filter(visible=True)
    while (remaining := timeout - (monotonic() - started)) > 0:
        try:
            await ready.first.wait_for(state="visible", timeout=min(10000, max(1, int(remaining * 1000))))
            if not await progress.count():
                return
        except BrowserTimeoutError:
            pass
        if await errors.count():
            raise RuntimeError(f"微信公众号封面上传失败：{await errors.first.inner_text(timeout=1500)}")
        elapsed = int(monotonic() - started)
        if elapsed >= last_report + 10:
            status = "页面显示正在上传" if await progress.count() else "尚未出现可选中的封面"
            print(f"正在等待微信公众号封面上传（{elapsed}/{timeout} 秒，{status}）。", flush=True)
            last_report = elapsed
        await asyncio.sleep(min(1, max(0, timeout - (monotonic() - started))))
    raise RuntimeError(f"微信公众号等待封面上传超时（{timeout} 秒），未发现可选中的本次上传图片")


async def confirm_wechat_cover_upload_ready(library, selected_cards, next_step, selection_key, timeout: int = 30):
    progress = library.get_by_text(
        re.compile(r"^(?:正在上传(?:图片)?|上传中)(?:[.。… ]|\d{1,3}%)*$")
    ).filter(visible=True)
    indicators = library.locator(
        '[role="progressbar"]:visible, .weui-desktop-upload:visible .weui-desktop-loading:visible'
    )
    deadline = monotonic() + timeout
    stable = 0
    previous = None
    while monotonic() < deadline:
        selection = await selected_cards.evaluate_all(selection_key)
        if (len(selection) == 1 and selection[0][1] and not await progress.count()
                and not await indicators.count() and await next_step.is_enabled(timeout=2000)):
            stable = stable + 1 if selection == previous else 1
            previous = selection
            print(f"微信公众号封面上传完成检查 {stable}/3 · 图片保持选中，「下一步」可用。", flush=True)
            if stable == 3:
                return selection
        else:
            stable = 0
            previous = None
        await asyncio.sleep(2)
    raise RuntimeError(f"微信公众号封面上传状态未稳定（等待 {timeout} 秒），未点击「下一步」")


async def set_wechat_source_declaration(page: Page, declaration: str) -> None:
    # 原创和创作来源是不同的设置，只在创作来源弹窗内选择声明。
    option_name = re.compile(r"^" + re.escape(declaration).replace("，", r"[，,]\s*")
                             .replace("AI", r"\s*AI\s*").replace("/", r"\s*[/／]\s*") + r"$")
    label = r"(?:内容来源(?:声明)?|创作来源(?:声明)?|来源声明|内容声明|创作声明|内容标注)"
    unset = re.compile(r"^(?:未添加|未声明|未设置)$")
    trigger_text = re.compile(
        rf"^(?:添加|设置|选择)?{label}\s*[：:]?\s*(?:未添加|未声明|未设置)?\s*(?:icon)?$", re.I,
    )
    dialog = page.locator(".weui-desktop-dialog:visible").filter(
        has=page.locator("form.claim-source_dialog_panel"),
    )
    checkbox = page.locator('#js_claim_source_area label.claim_source_label_wrapper input.js_claim_source[name="claim_source"]')
    step = "定位声明设置"
    try:
        native = page.locator("select:visible").filter(has=page.locator("option").filter(has_text=option_name))
        if await native.count() == 1:
            await native.select_option(label=declaration, timeout=5000)
        else:
            if not await dialog.count():
                step = "打开创作来源弹窗"
                if await checkbox.count() == 1:
                    if not await checkbox.is_checked():
                        await expect(checkbox).to_be_enabled(timeout=5000)
                        source_label = page.locator("#js_claim_source_area label.claim_source_label_wrapper").filter(visible=True)
                        await expect(source_label).to_have_count(1, timeout=5000)
                        # Click the visible checkbox area. The description area beside it
                        # has a separate handler that opens the source declaration dialog.
                        await source_label.scroll_into_view_if_needed(timeout=5000)
                        label_box = await source_label.bounding_box()
                        if not label_box:
                            raise AssertionError("创作来源复选框不可见")
                        await source_label.click(position={
                            "x": min(10, label_box["width"] / 2),
                            "y": label_box["height"] / 2,
                        }, timeout=5000)
                        try:
                            await dialog.wait_for(state="visible", timeout=2000)
                        except BrowserTimeoutError:
                            await expect(checkbox).to_be_checked(timeout=5000)
                            await expect(source_label).to_have_class(re.compile(r"\bselected\b"), timeout=5000)
                            print("已启用微信公众号「创作来源」，准备打开右侧声明设置。", flush=True)
                    if not await dialog.count():
                        edit = page.locator("label.claim_source_label_wrapper .js_claim_source_desc").filter(visible=True)
                        await expect(edit).to_have_count(1, timeout=5000)
                        await edit.click(timeout=5000)
                        print("已点击微信公众号「创作来源」右侧设置入口。", flush=True)
                else:
                    trigger = page.locator("button, a, [role='button'], [role='combobox']").filter(
                        has_text=trigger_text, visible=True,
                    )
                    if not await trigger.count():
                        trigger = page.get_by_text(trigger_text).filter(visible=True)
                    await expect(trigger).to_have_count(1, timeout=8000)
                    status = trigger.get_by_text(unset).filter(visible=True)
                    if await status.count() == 1:
                        await status.click(timeout=5000)
                    else:
                        await trigger.click(timeout=5000)
                await expect(dialog).to_have_count(1, timeout=20000)

            step = "查找声明类型单选项"
            option = dialog.locator("label.weui-desktop-form__check-label").filter(
                has=page.locator(".weui-desktop-form__check-content").filter(has_text=option_name),
                visible=True,
            )
            await expect(option).to_have_count(1, timeout=10000)
            radio = option.locator('input[type="radio"]')
            step = "勾选并核对声明"
            if not await radio.is_checked():
                await option.click(timeout=5000)
            await expect(radio).to_be_checked(timeout=5000)

            step = "确认声明"
            confirm = dialog.locator(".weui-desktop-dialog__ft").get_by_role("button", name="确认", exact=True)
            await expect(confirm).to_be_enabled(timeout=5000)
            await confirm.click(timeout=5000)
            await dialog.wait_for(state="hidden", timeout=8000)
    except (AssertionError, BrowserTimeoutError) as exc:
        visible_controls = page.locator("label, button, a, [role='combobox'], .weui-desktop-dialog__title").filter(
            has_text=re.compile(r"声明|来源|标注"), visible=True,
        )
        clues = "、".join(dict.fromkeys(" ".join(text.split())[:40] for text in await visible_controls.all_text_contents()
                                      if text.strip()))[:160]
        detail = f"。页面相关控件：{clues}" if clues else ""
        raise RuntimeError(f"微信公众号内容来源声明「{declaration}」设置失败（{step}）{detail}") from exc
    print(f"微信公众号内容来源声明已选择：{declaration}", flush=True)


async def set_wechat_originality(page: Page, author: str | None = None) -> None:
    """Set and verify the article originality declaration in the editor."""
    declared = page.locator("#js_original_open.origined__area-new").filter(visible=True)
    trigger = page.locator(
        ".setting-group__switch.js_original_apply.js_edit_ori, .js_original_apply.js_edit_ori, .js_edit_ori"
    ).filter(visible=True)
    step = "定位原创声明设置"
    try:
        if await declared.count():
            current_status = " ".join((await declared.first.inner_text()).split())
            if author and re.search(r"作者\s*[：:]\s*" + re.escape(author), current_status):
                print("微信公众号原创声明已处于已声明状态，作者核对一致。", flush=True)
                return

        step = "打开原创声明设置"
        await expect(trigger).to_have_count(1, timeout=8000)
        await trigger.click(timeout=5000)

        step = "等待原创声明确认窗口"
        dialog = page.locator(".weui-desktop-dialog:visible").filter(
            has_text=re.compile(r"原创|协议|作者")
        )
        await expect(dialog).to_have_count(1, timeout=10000)

        if author:
            step = "填写原创作者"
            author_input = dialog.locator(".js_customerauthor_container input.js_author").filter(visible=True)
            await expect(author_input).to_have_count(1, timeout=5000)
            await author_input.fill(author)
            await expect(author_input).to_have_value(author, timeout=5000)

        step = "确认原创声明协议"
        agreement = dialog.locator(".original_agreement input.weui-desktop-form__checkbox")
        await expect(agreement).to_have_count(1, timeout=5000)
        if not await agreement.is_checked():
            label = agreement.locator("xpath=ancestor::label[1]")
            icon = label.locator(".weui-desktop-icon-checkbox")
            if await icon.count() == 1 and await icon.is_visible():
                await icon.click(timeout=5000)
            else:
                await label.click(timeout=5000)
            if not await agreement.is_checked():
                await agreement.check(force=True, timeout=3000)
        await expect(agreement).to_be_checked(timeout=5000)

        step = "提交原创声明"
        confirm = dialog.get_by_role("button", name="确定", exact=True).filter(visible=True)
        if await confirm.count() != 1:
            confirm = dialog.get_by_role("button", name="确认", exact=True).filter(visible=True)
        await expect(confirm).to_have_count(1, timeout=5000)
        await confirm.click(timeout=5000)
        await dialog.wait_for(state="hidden", timeout=10000)

        step = "核对原创声明状态"
        declared = page.locator("#js_original_open.origined__area-new")
        await expect(declared).to_be_visible(timeout=8000)
        status_text = " ".join((await declared.inner_text()).split())
        if author and not re.search(r"作者\s*[：:]\s*" + re.escape(author), status_text):
            raise RuntimeError(f"微信公众号原创声明作者与提交值不一致：{status_text}")
    except (AssertionError, BrowserTimeoutError, BrowserError) as exc:
        raise RuntimeError(f"微信公众号原创声明设置失败（{step}），已停止发布") from exc
    print("微信公众号原创声明已勾选并核对。", flush=True)


def build_article_url(token: str) -> str:
    """用当前会话 token 构造新建图文地址。"""
    return (f"https://mp.weixin.qq.com{WECHAT_ARTICLE_PATH}"
            f"?t=media/appmsg_edit_v2&action=edit&isNew=1&type=77"
            f"&createType=0&token={token}&lang=zh_CN")


class WechatArticle:
    """按原稿填写图文并核对；发表只触发一次，扫码验证交给管理员。"""

    def __init__(self, title, content_file, account_file, digest=None, author=None,
                 cover=None, originality="none", broadcast=True, prepare_only=False,
                 headless=False, debug=False, qr_timeout=600, source_declaration=WECHAT_DEFAULT_SOURCE_DECLARATION):
        self.title = title
        self.content_file = Path(content_file).expanduser().resolve()
        self.account_file = Path(account_file).resolve()
        self.digest = digest
        self.author = author
        self.cover = Path(cover).expanduser().resolve() if cover else None
        self.originality = originality
        self.source_declaration = source_declaration
        self.broadcast = broadcast
        self.prepare_only = prepare_only
        self.headless = headless
        self.debug = debug
        self.qr_timeout = qr_timeout

    def validate_upload_args(self) -> None:
        """启动浏览器前检查标题、正文、封面、账号与选项。"""
        if not self.title.strip() or len(self.title) > WECHAT_ARTICLE_TITLE_MAX:
            raise ValueError(f"微信公众号文章标题需为 1–{WECHAT_ARTICLE_TITLE_MAX} 字")
        if self.digest is not None and len(self.digest) > WECHAT_DIGEST_MAX:
            raise ValueError(f"微信公众号摘要最多 {WECHAT_DIGEST_MAX} 字")
        if self.author is not None and len(self.author) > WECHAT_AUTHOR_MAX:
            raise ValueError(f"微信公众号作者最多 {WECHAT_AUTHOR_MAX} 字")
        if self.originality == "original" and not (self.author or "").strip():
            raise ValueError("微信公众号声明原创时必须填写作者")
        if self.originality not in WECHAT_ORIGINALITY:
            raise ValueError(f"原创声明必须为: {', '.join(WECHAT_ORIGINALITY)}")
        if self.source_declaration not in WECHAT_SOURCE_DECLARATIONS:
            raise ValueError("请选择有效的微信公众号内容来源声明")
        if self.qr_timeout <= 0:
            raise ValueError("扫码验证期限必须大于 0 秒")
        self.document = load_article(self.content_file)
        if not "".join(self.document.text).strip():
            raise ValueError("微信公众号文章正文不能为空")
        if not self.account_file.is_file():
            raise FileNotFoundError("请先执行 sau wechat login 保存账号")
        self.identity = load_wechat_identity(self.account_file)
        if self.cover is None and not self.prepare_only:
            raise ValueError("微信公众号发表必须提供封面")
        if self.cover is not None:
            if not self.cover.is_file():
                raise FileNotFoundError(f"封面图片不存在: {self.cover}")
            if self.cover.suffix.lower() not in WECHAT_IMAGE_SUFFIXES:
                raise ValueError(f"封面图片格式不支持: {self.cover.suffix}")
        for image in self.document.images:
            if not image.is_file():
                raise FileNotFoundError(f"正文图片不存在: {image}")
            if image.suffix.lower() not in WECHAT_IMAGE_SUFFIXES:
                raise ValueError(f"正文图片格式不支持: {image.suffix}")

    async def fill_article_form(self, page: Page) -> None:
        """填写标题、摘要与正文；图片按原稿位置逐个上传。"""
        title = page.locator(TITLE_EDITOR).filter(visible=True).first
        await expect(title).to_be_visible(timeout=30000)
        await dismiss_wechat_editor_guide(page)
        try:
            await title.click(timeout=3000)
        except BrowserTimeoutError:
            await dismiss_wechat_editor_guide(page)
            await title.click()
        await title.fill(self.title)
        if await title.evaluate("node => node.matches('input, textarea')"):
            await expect(title).to_have_value(self.title, timeout=15000)
        else:
            await expect(title).to_have_text(self.title, timeout=15000)

        if self.digest:
            digest = page.locator(DIGEST_INPUT)
            await expect(digest).to_have_count(1)
            await digest.fill(self.digest)
            await expect(digest).to_have_value(self.digest)
        if self.author:
            author = page.locator('#author')
            if await author.count():
                await author.fill(self.author)
                await expect(author).to_have_value(self.author, timeout=5000)
            elif self.originality == "original":
                raise RuntimeError("微信公众号原创声明需要作者字段，但编辑器未显示作者输入框")

        body = page.locator(BODY_EDITOR).first
        await expect(body).to_be_visible(timeout=30000)
        await body.click()
        await body.press("ControlOrMeta+A")
        # clipboard HTML 粘贴让编辑器自行建模，保留标题、加粗、链接与图片位置。
        parts, insertions = [], []
        for part in self.document.parts:
            if isinstance(part, Path):
                marker = f"SAU_WX_IMAGE_{uuid4().hex}"
                parts.append(marker)
                insertions.append((marker, part))
            else:
                parts.append(part)
        await page.context.grant_permissions(
            ["clipboard-read", "clipboard-write"], origin="https://mp.weixin.qq.com")
        await page.evaluate("""async html => navigator.clipboard.write([
            new ClipboardItem({'text/html': new Blob([html], {type: 'text/html'})})
        ])""", "".join(parts))
        await body.press("ControlOrMeta+V")

        self.uploaded_images = []
        for index, (marker, image) in enumerate(insertions, 1):
            print(f"正在插入微信公众号正文图片 {index}/{len(insertions)}：{image.name}", flush=True)
            try:
                await self.insert_body_image(page, body, marker, image)
            except (AssertionError, BrowserError, OSError, ValueError) as exc:
                detail = str(exc).strip().partition("\n")[0]
                raise RuntimeError(f"微信公众号正文第 {index} 张图片「{image.name}」插入失败：{detail}") from exc
            self.uploaded_images.append(str(image))

        await self.verify_form(page, title, body)

    async def insert_body_image(self, page: Page, body, marker: str, image: Path) -> None:
        await expect(body).to_contain_text(marker, timeout=15000)
        mime, encoded = wechat_body_image_clipboard(image)
        if mime == "image/png":
            await page.evaluate("""async encoded => {
                const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
                await navigator.clipboard.write([
                    new ClipboardItem({'image/png': new Blob([bytes], {type: 'image/png'})})
                ]);
            }""", encoded)
        images = body.locator('img[src]:not([src=""])')
        previous_count = await images.count()
        await body.evaluate("""(body, marker) => {
            body.focus();
            const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
            let node;
            while (node = walker.nextNode()) {
                const offset = node.textContent.indexOf(marker);
                if (offset < 0) continue;
                const range = document.createRange();
                range.setStart(node, offset);
                range.setEnd(node, offset + marker.length);
                const selection = getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
                return;
            }
            throw Error('找不到原稿图片位置标记');
        }""", marker)
        await body.press("Backspace")
        if mime == "image/png":
            await body.press("ControlOrMeta+V")
        else:
            await body.evaluate("""(body, { encoded, mime, name }) => {
                const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
                const clipboardData = new DataTransfer();
                clipboardData.items.add(new File([bytes], name, {type: mime}));
                body.dispatchEvent(new ClipboardEvent('paste', {clipboardData, bubbles: true, cancelable: true}));
            }""", {"encoded": encoded, "mime": mime, "name": image.name})
        await expect(images).to_have_count(previous_count + 1, timeout=30000)
        await expect(body).not_to_contain_text(marker)

    async def verify_form(self, page: Page, title, body) -> None:
        """提交前核对标题、摘要和正文首段，防止粘贴丢失或串位。"""
        actual_title = await title.evaluate("node => node.matches('input, textarea') ? node.value : node.innerText")
        if actual_title.strip() != self.title:
            raise RuntimeError("微信公众号标题与本地稿不一致，停止提交")
        body_text = (await body.inner_text()).strip()
        first_text = next((text.strip() for text in self.document.text if text.strip()), "")
        if not first_text or first_text[:12] not in body_text:
            raise RuntimeError("微信公众号正文首段未正确写入，停止提交")
        if self.digest:
            actual_digest = await page.locator(DIGEST_INPUT).input_value()
            if actual_digest.strip() != self.digest.strip():
                raise RuntimeError("微信公众号摘要与本地稿不一致，停止提交")
        if await read_wechat_identity(page) != self.identity:
            raise RuntimeError("微信公众号填写期间账号发生变化，已中止")

    async def upload_cover(self, page: Page) -> None:
        """优先复用同名封面，图片库中没有时上传本地文件。"""
        if self.cover is None:
            return
        cover_box = await find_wechat_cover_box(page)
        existing = set(await cover_box.evaluate_all(COVER_PREVIEW))
        await open_wechat_cover_library(page, cover_box)
        await self.select_uploaded_cover(page)
        await confirm_wechat_cover_preview(page, cover_box, existing)
        print("微信公众号编辑器已显示封面预览。", flush=True)

    async def select_uploaded_cover(self, page: Page) -> None:
        library = page.locator(".weui-desktop-dialog:visible").filter(
            has=page.locator(".weui-desktop-dialog__title").filter(has_text=re.compile(r"^选择图片$")),
        )
        cards = library.locator("#js_image_dialog_list_wrp .weui-desktop-img-picker__item:visible")
        selected_cards = cards.and_(page.locator(".weui-desktop-img-picker__item.selected"))
        filename = re.compile(rf"^(?:{re.escape(self.cover.name)}|{re.escape(self.cover.stem)})$", re.I)
        matching_title = page.locator(".weui-desktop-img-picker__img-title").filter(has_text=filename)
        named_cards = cards.filter(has=matching_title)
        step = "查找同名图片"
        uploaded = False
        try:
            await expect(library).to_have_count(1, timeout=10000)
            try:
                await named_cards.first.wait_for(state="visible", timeout=5000)
            except BrowserTimeoutError:
                if await selected_cards.count():
                    raise RuntimeError("微信公众号图片库已选中其他图片，未上传封面")
                step = "上传本地封面"
                await self.upload_cover_to_library(page, library)
                uploaded = True
                step = "等待本次上传的图片"
                await wait_for_wechat_cover_upload(library, named_cards.or_(selected_cards))
            step = "选中封面"
            if await named_cards.count():
                card = named_cards.and_(selected_cards)
                if not await card.count():
                    card = named_cards.first
                    await card.locator(".weui-desktop-img-picker__img-thumb").click(timeout=5000)
                await expect(card.and_(selected_cards)).to_have_count(1, timeout=5000)
            await expect(selected_cards).to_have_count(1, timeout=5000)
            step = "点击图片库下一步"
            next_step = library.locator(".weui-desktop-dialog__ft").get_by_role("button", name="下一步", exact=True)
            selection_key = """cards => cards.map(card => [
                card.querySelector('.weui-desktop-img-picker__img-title')?.textContent.trim(),
                card.querySelector('.weui-desktop-img-picker__img-thumb')?.getAttribute('style')
            ])"""
            if uploaded:
                step = "复核封面上传完成"
                before = await confirm_wechat_cover_upload_ready(library, selected_cards, next_step, selection_key)
            else:
                before = await selected_cards.evaluate_all(selection_key)
            step = "点击图片库下一步"
            await next_step.click(timeout=5000)
            step = "等待图片库进入编辑封面"
            try:
                await library.wait_for(state="hidden", timeout=8000)
            except BrowserTimeoutError:
                if await library.is_visible():
                    current = await selected_cards.evaluate_all(selection_key)
                    if len(current) != 1 or current != before:
                        raise RuntimeError("微信公众号图片库停在原步骤，所选封面已变化")
                    mask = library.locator(".image_upload_dnd_wrp_mask:visible")
                    suffix = "，页面仍显示拖放区域" if await mask.count() else ""
                    print(f"点击「下一步」后仍停在图片库，封面仍选中{suffix}，再次点击一次。", flush=True)
                    await next_step.click(timeout=5000)
                    await library.wait_for(state="hidden", timeout=15000)
        except (AssertionError, BrowserTimeoutError) as exc:
            detail = str(exc).strip().partition("\n")[0]
            raise RuntimeError(f"微信公众号封面「{self.cover.name}」处理失败（{step}）：{detail}") from exc
        print(f"已在微信公众号图片库选中封面并点击下一步：{self.cover.name}", flush=True)

    async def upload_cover_to_library(self, page: Page, library) -> None:
        file_input = library.locator('.js_upload_btn_container:visible input[type="file"]')
        if not await file_input.count():
            file_input = library.locator('input[type="file"][accept*="image"]')
        if await file_input.count() == 1:
            await file_input.set_input_files(str(self.cover))
        else:
            upload = library.get_by_text(re.compile(r"^(?:上传图片|本地上传|上传文件|上传)$")).filter(visible=True)
            if await upload.count() != 1:
                raise RuntimeError("微信公众号图片库没有唯一可用的上传入口")
            async with page.expect_file_chooser(timeout=8000) as chooser:
                await upload.click(timeout=5000)
            await (await chooser.value).set_files(str(self.cover))
        print(f"图片库未找到同名封面，已提交本地文件上传：{self.cover.name}", flush=True)

    async def confirm_publication(self, page: Page, result: dict, result_file: Path, debug_step, *, token: str = "") -> None:
        dialogs = page.locator(COVER_DIALOG)
        footer = page.locator(".weui-desktop-dialog__ft .mass-send__footer")
        publish_dialog = page.locator(".weui-desktop-dialog:visible").filter(has=footer)
        confirm = publish_dialog.locator(".mass-send__footer").get_by_role("button", name="发表", exact=True)
        continue_button = dialogs.get_by_role("button", name="继续发表", exact=True).filter(visible=True)
        qr_hint = page.get_by_text(re.compile(r"扫码.*验证|管理员.*验证|请使用微信扫码")).filter(visible=True)
        success = page.get_by_text(re.compile(
            r"^(?:发表成功|发布成功|已成功发表|(?:文章|内容)已发表|群发成功)[！!。]?$"
        )).filter(visible=True)
        field_errors = page.locator(".js_error_msg:visible, .frm_msg.fail:visible").filter(has_text=re.compile(r"\S"))

        confirmed = continued = scan_seen = False
        scan_dialog_closed = False
        submitted_at = int(time())
        deadline = monotonic() + 30
        next_record_check = monotonic() + 10
        while monotonic() < deadline:
            try:
                if await success.count():
                    debug_step("已收到微信公众号发表成功提示。")
                    return
                qr_visible = bool(await qr_hint.count())
            except BrowserError as exc:
                if not (confirmed or continued or scan_seen):
                    raise
                # The WeChat editor can navigate or replace its execution context
                # after an administrator scan. Keep checking the publish record
                # instead of treating a transient locator protocol error as failure.
                debug_step(f"扫码后编辑器正在切换，暂时无法读取页面状态 · {type(exc).__name__}")
                await asyncio.sleep(0.5)
                continue
            originality_review = page.locator(".weui-desktop-dialog:visible").filter(
                has_text=re.compile(r"原创校验")
            )
            if await originality_review.count():
                cancel_originality = originality_review.locator(
                    ".weui-desktop-dialog__ft"
                ).get_by_role("button", name="取消", exact=True).filter(visible=True)
                await expect(cancel_originality).to_have_count(1, timeout=5000)
                await cancel_originality.click(timeout=5000)
                result["originality"] = "none"
                result["originality_review"] = "not_passed"
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                deadline = monotonic() + 30
                debug_step("微信公众号原创校验未通过，已取消原创校验，按非原创方式继续发表。")
                await asyncio.sleep(0.25)
                continue
            if scan_seen and not qr_visible and not scan_dialog_closed:
                scan_dialog_closed = True
                next_record_check = monotonic()
                result.update(status="submission_unknown", message="管理员验证已完成，正在核对发表结果")
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                debug_step("扫码弹窗已关闭，正在核对微信公众号发表记录。")
            if token and (confirmed or continued or scan_seen) and monotonic() >= next_record_check:
                public_url = await find_recent_wechat_publication(page, token, self.title, submitted_at)
                if public_url:
                    result["public_url"] = public_url
                    debug_step("已在微信公众号发表记录中核实本次文章。")
                    return
                next_record_check = monotonic() + 10
            if scan_seen and not qr_visible:
                await asyncio.sleep(0.25)
                continue
            if qr_visible:
                if not scan_seen:
                    scan_seen = True
                    deadline = monotonic() + self.qr_timeout
                    result.update(status="awaiting_admin_qr", message="请用管理员微信扫码完成验证")
                    result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                    print("请用管理员微信扫描页面二维码完成验证，正在等待平台确认。", flush=True)
            elif not confirmed and await publish_dialog.count():
                switch = publish_dialog.locator(".mass_send__notify label.weui-desktop-switch")
                checkbox = switch.locator("input.weui-desktop-switch__input[type=checkbox]")
                try:
                    broadcast = await checkbox.is_checked(timeout=5000)
                    if broadcast != self.broadcast and await checkbox.is_enabled(timeout=5000):
                        try:
                            await switch.locator(".weui-desktop-switch__box").click(timeout=5000)
                            await expect(checkbox).to_be_checked(checked=self.broadcast, timeout=5000)
                            broadcast = self.broadcast
                        except (AssertionError, BrowserError):
                            broadcast = await checkbox.is_checked(timeout=5000)
                    if broadcast and not self.broadcast:
                        raise RuntimeError("微信公众号「群发通知」无法关闭，已停止发表")
                except Exception:
                    result["status"] = "failed_before_submit"
                    raise
                if self.broadcast and not broadcast:
                    print("微信公众号群发通知未能启用，已跳过通知，继续在公众号主页发表。", flush=True)
                result["broadcast"] = broadcast
                debug_step(f"已核对微信公众号「群发通知」：{'开启' if broadcast else '关闭'}。")
                await confirm.click(timeout=10000)
                confirmed = True
                deadline = monotonic() + 30
                debug_step("已点击微信公众号「发表」弹窗底部的「发表」，正在等待平台确认。")
            elif not continued and await continue_button.count() == 1:
                await continue_button.click(timeout=5000)
                continued = True
                deadline = monotonic() + 30
                debug_step("已点击微信公众号「继续发表」，正在等待平台确认。")
            elif not (confirmed or continued or scan_seen) and await field_errors.count():
                problem = "、".join(dict.fromkeys(
                    " ".join(text.split()) for text in await field_errors.all_text_contents() if text.strip()
                ))
                result["status"] = "failed_before_submit"
                raise RuntimeError(f"微信公众号表单校验未通过：{problem}")
            await asyncio.sleep(0.25)

        if scan_dialog_closed:
            result["status"] = "submission_unknown"
        if scan_seen:
            raise RuntimeError("等待管理员扫码后仍未收到微信公众号的发表结果")
        if confirmed or continued:
            raise RuntimeError("已点击公众号弹窗中的发表确认按钮，平台未返回明确的发表结果")
        raise RuntimeError("编辑器已触发发表，但未完成弹窗确认，平台未返回明确的发表结果")

    async def main(self) -> dict:
        """填写并可发表；扫码验证由管理员完成，程序在二维码处暂停等待。"""
        self.validate_upload_args()
        results_dir = self.account_file.parent / "wechat_results"
        results_dir.mkdir(exist_ok=True)
        result_file = results_dir / f"{datetime.now(WECHAT_TIMEZONE):%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.json"
        result = {
            "success": False, "status": "preparing", "type": "article",
            "title": self.title, "content_file": str(self.content_file),
            "digest": self.digest, "author": self.author,
            "cover": str(self.cover) if self.cover else None,
            "originality": self.originality, "source_declaration": self.source_declaration, "broadcast": self.broadcast,
            "identity": self.identity, "result_file": str(result_file),
        }

        def debug_step(message):
            if self.debug:
                print(task_debug_line(message), end="", flush=True)

        async with async_playwright() as playwright:
            debug_step(f"启动公众号浏览器 · {'无头' if self.headless else '有头'}")
            browser = await playwright.chromium.launch(**browser_launch_kwargs(self.headless))
            page = None
            try:
                context = await browser.new_context(
                    storage_state=str(self.account_file), timezone_id="Asia/Shanghai")
                page = await context.new_page()
                start_task_browser_view(page, "wechat")
                debug_step("正在读取绑定会话并打开图文编辑器。")
                token = await read_wechat_token(page)
                result["token_prefix"] = token[:4] + "***"
                article_url = build_article_url(token)
                response = await page.goto(article_url, wait_until="domcontentloaded", timeout=45000)
                if response is not None and response.status >= 400:
                    raise RuntimeError(f"微信公众号图文编辑器访问失败，HTTP {response.status}")
                if await read_wechat_identity(page) != self.identity:
                    raise RuntimeError("微信公众号编辑器账号与本地绑定不一致")

                debug_step("已核对公众号身份，正在填写并检查标题、作者、摘要和正文。")
                await self.fill_article_form(page)
                debug_step("正文表单校验通过，开始处理封面。")
                await self.upload_cover(page)
                if self.cover or not self.prepare_only:
                    debug_step(f"正在设置内容来源声明 · {self.source_declaration}")
                    await set_wechat_source_declaration(page, self.source_declaration)
                if self.originality == "original":
                    debug_step("正在编辑器中设置微信公众号原创声明。")
                    await set_wechat_originality(page, self.author)
                result.update(images=self.uploaded_images, manifest=self.document.manifest,
                              editor_url=page.url)
                result["status"] = "prepared"
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                screenshot = result_file.with_suffix(".png")
                await page.screenshot(path=str(screenshot), full_page=True)
                result["screenshot"] = str(screenshot)
                if self.prepare_only:
                    return result

                # 发表后只处理发表方式与群发确认；原创声明已在编辑器中核验。
                print("正在等待微信公众号编辑器的「发表」按钮可用。", flush=True)
                publish, position, use_keyboard = await wait_for_wechat_publish_button(page)
                if use_keyboard and not await page.evaluate("""() => {
                    const node = document.activeElement;
                    if (!node?.matches('button.mass_send:not(:disabled)') || node.getAttribute('aria-disabled') === 'true')
                        return false;
                    const rect = node.getBoundingClientRect();
                    return node.contains(document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2));
                }"""):
                    raise RuntimeError("微信公众号「发表」按钮已失去焦点或被遮挡，未发送回车")
                result["status"] = "submission_unknown"
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                if use_keyboard:
                    await page.keyboard.press("Enter")
                else:
                    await publish.click(position=position)
                debug_step("已触发编辑器发表，正在等待页面回应。")
                await self.confirm_publication(page, result, result_file, debug_step, token=token)
                result.update(status="submitted", success=True, message="微信公众号已确认发表")
                try:
                    await page.screenshot(path=str(result_file.with_suffix(".submitted.png")), full_page=True, timeout=5000)
                except Exception as screenshot_error:
                    debug_step(f"未能保存发表截图 · {type(screenshot_error).__name__}")
                return result
            except Exception as exc:
                result["error"] = str(exc)
                if result["status"] in {"preparing", "prepared"}:
                    result["status"] = "failed_before_submit"
                if self.debug and page is not None:
                    try:
                        await log_wechat_failure_html(page)
                    except Exception as html_error:
                        debug_step(f"未能读取失败时的页面 HTML · {type(html_error).__name__}")
                    screenshot = result_file.with_suffix(".error.png")
                    try:
                        await page.screenshot(path=str(screenshot), full_page=True, timeout=5000)
                        result["screenshot"] = str(screenshot)
                        debug_step(f"已保存失败时的页面截图 · {screenshot}")
                    except Exception as screenshot_error:
                        debug_step(f"未能保存失败截图 · {type(screenshot_error).__name__}")
                detail = str(exc).strip().partition("\n")[0] or type(exc).__name__
                raise RuntimeError(f"微信公众号阶段={result['status']}，原因：{detail}\n结果文件={result_file}") from exc
            finally:
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                await browser.close()
