"""Publish a column through Bilibili's creator editor."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import uuid4

from patchright.async_api import Error as BrowserError, TimeoutError as BrowserTimeoutError, expect

from uploader.bilibili_uploader.session import BilibiliLoginRequired, browser_cookies, open_biliup_page, read_biliup_cookies
from utils.article_render import load_article
from utils.login_browser_view import start_task_browser_view
from utils.task_diagnostics import track_task_page

EDITOR_ORIGIN = "https://member.bilibili.com"
CREATOR_HOME = EDITOR_ORIGIN + "/platform/home"
TITLE_EDITOR = 'textarea.title-input__inner, textarea[placeholder^="请输入标题"]'
BODY_EDITOR = '.editor-container .eva3-editor[contenteditable="true"]'
ARTICLE_TAB = re.compile(r"^(?:专栏投稿|图文投稿|专栏|图文)$")
NEW_ARTICLE = re.compile(r"^(?:新的创作|写文章|写专栏|新建(?:文章|专栏|图文|稿件)?|创建(?:新)?(?:文章|专栏|图文)|开始创作)$")


async def wait_for_article_editor(page, timeout=35, editor_timeout=45, reload_after=15):
    clock = asyncio.get_running_loop().time
    deadline = clock() + timeout
    completed_steps = set()
    tracked = {page}
    editor_started_at = None
    editor_reloaded = False
    while clock() < deadline:
        for candidate in reversed(page.context.pages):
            if candidate.is_closed():
                continue
            if candidate not in tracked:
                track_task_page(candidate)
                tracked.add(candidate)
            candidate_path = urlsplit(candidate.url).path.rstrip("/")
            if candidate_path == "/platform/upload/text/new-edit":
                if editor_started_at is None:
                    editor_started_at = clock()
                    deadline = editor_started_at + editor_timeout
                    print("已打开 B 站专栏编辑页，正在等待正文编辑器加载。", flush=True)
                has_editor_frame = any(urlsplit(frame.url).path.rstrip("/") == "/york/read-editor"
                                       for frame in candidate.frames)
                if not has_editor_frame and not editor_reloaded and clock() - editor_started_at >= reload_after:
                    editor_reloaded = True
                    print("B 站专栏编辑器 iframe 尚未加载，正在刷新当前编辑页一次。", flush=True)
                    try:
                        response = await candidate.reload(wait_until="domcontentloaded", timeout=12000)
                    except BrowserTimeoutError:
                        print("B 站专栏编辑页刷新超时，继续等待页面加载。", flush=True)
                    else:
                        if response is not None and response.status >= 400:
                            raise RuntimeError(f"B 站专栏编辑页刷新返回 HTTP {response.status}")
                    deadline = clock() + editor_timeout
                    continue
            for frame in candidate.frames:
                address = urlsplit(frame.url)
                if address.scheme == "https" and address.hostname == "passport.bilibili.com":
                    raise BilibiliLoginRequired("B 站专栏编辑器需要登录，请在账号集成中重新扫码")
                if address.scheme != "https" or address.netloc != "member.bilibili.com":
                    continue
                try:
                    if await frame.locator(TITLE_EDITOR).is_visible() and await frame.locator(BODY_EDITOR).is_visible():
                        print(f"B 站专栏编辑器已就绪 · {address.path}", flush=True)
                        return frame
                    path = address.path.rstrip("/")
                    if path == "/platform/home":
                        step = "投稿入口"
                        entries = await frame.locator("#nav_upload_btn:visible").all()
                    elif path in {"/platform/upload/text/new-article", "/york/read-draft"}:
                        step = "新建稿件"
                        entries = await frame.get_by_role("button", name="新的创作", exact=True).filter(visible=True).all()
                        if not entries:
                            entries = await frame.get_by_text(NEW_ARTICLE).filter(visible=True).all()
                    elif path == "/platform/upload" or path.startswith("/platform/upload/video"):
                        step = "专栏标签"
                        entries = await frame.get_by_text(ARTICLE_TAB).filter(visible=True).all()
                    else:
                        continue
                    if entries and step not in completed_steps:
                        entry = entries[0]
                        name = (await entry.inner_text(timeout=1000)).strip()
                        await entry.click(timeout=3000)
                        completed_steps.add(step)
                        deadline = clock() + (editor_timeout if step == "新建稿件" else timeout)
                        print(f"已点击 B 站创作者中心「{name}」 · {address.path}", flush=True)
                except BrowserError:
                    if candidate.is_closed():
                        continue
        await asyncio.sleep(0.25)
    urls = [urlsplit(frame.url) for candidate in page.context.pages for frame in candidate.frames]
    paths = ", ".join(f"{url.hostname}{url.path}" for url in urls if url.hostname and url.hostname.endswith(".bilibili.com"))
    if "新建稿件" not in completed_steps and any(
        url.path.rstrip("/") == "/york/read-draft" for url in urls if url.hostname == "member.bilibili.com"
    ):
        raise RuntimeError(f"B 站已打开专栏草稿页，但未找到可用的「新的创作」入口（页面及 iframe：{paths}）")
    raise RuntimeError(f"B 站专栏编辑器加载超时，未发现标题和正文控件（页面及 iframe：{paths or '未加载'}）")


def read_article_cookies(account_file):
    cookies = read_biliup_cookies(account_file)
    if not cookies.get("bili_jct") or not cookies.get("SESSDATA"):
        raise RuntimeError("B 站会话缺少网页投稿所需凭据，请重新扫码登录")
    return browser_cookies(cookies)


async def choose_image(page, control, image, *, menu_frame=None):
    async with page.expect_file_chooser(timeout=8000) as chooser:
        await control.click(timeout=5000)
        if menu_frame is not None:
            local = menu_frame.get_by_text(re.compile(r"^(本地上传|上传本地图片|上传图片)$")).filter(visible=True)
            try:
                await local.first.wait_for(state="visible", timeout=1200)
            except BrowserTimeoutError:
                pass
            else:
                await local.first.click(timeout=3000)
    await (await chooser.value).set_files(str(image))


async def upload_article_cover(page, frame, cover):
    print(f"正在通过 B 站编辑器上传封面：{cover.name}", flush=True)
    settings = frame.locator(".publish-settings .form-item").filter(
        has=frame.locator(".form-item-label").filter(has_text=re.compile(r"^自定义封面$")),
    )
    switch = settings.locator(".vui_switch--switch")
    await switch.wait_for(state="visible", timeout=10000)
    if await switch.get_attribute("aria-checked") == "false":
        await switch.click(timeout=5000)
        print("已开启 B 站专栏「自定义封面」。", flush=True)
    await expect(switch).to_have_attribute("aria-checked", "true", timeout=5000)
    await settings.locator(".select-cover .upload-button").click(timeout=10000)
    menu = frame.locator(".vui_popover:visible .select-method").filter(
        has=frame.get_by_text("本地上传", exact=True),
    )
    await choose_image(page, menu.get_by_text("本地上传", exact=True), cover)
    print("已向 B 站专栏编辑器选择封面文件，正在等待裁剪窗口。", flush=True)
    crop = frame.locator(".vui_dialog--content:visible").filter(has_text="选择封面的截取位置")
    try:
        await crop.wait_for(state="visible", timeout=15000)
    except BrowserTimeoutError as exc:
        raise RuntimeError(f"B 站选中封面「{cover.name}」后未打开裁剪窗口") from exc
    await crop.get_by_role("button", name="确定", exact=True).click(timeout=10000)
    await expect(crop).to_be_hidden(timeout=15000)
    await expect(settings.locator(".select-cover .upload-text").filter(has_text="添加封面")).to_be_hidden(timeout=20000)
    await expect(switch).to_have_attribute("aria-checked", "true")
    print("B 站专栏封面裁剪已确认。", flush=True)


async def select_marker(body, marker):
    await body.evaluate("""(editor, marker) => {
        editor.focus();
        const walker = document.createTreeWalker(editor, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) {
            const node = walker.currentNode;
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
        throw new Error('正文图片位置标记不存在');
    }""", marker)


async def fill_article(page, frame, title, document, cover, originality, ai_generated=False):
    heading = frame.locator(TITLE_EDITOR)
    body = frame.locator(BODY_EDITOR)
    await expect(heading).to_be_visible(timeout=25000)
    await expect(body).to_be_visible(timeout=15000)
    if (await heading.input_value()).strip() or (await body.inner_text()).strip() or await body.locator("img").count():
        raise RuntimeError("B 站编辑器已载入非空稿件，请先在创作中心处理该稿件")

    await heading.fill(title)
    await expect(heading).to_have_value(title)
    parts, images = [], []
    for part in document.parts:
        if isinstance(part, Path):
            marker = f"SAU_BILI_IMAGE_{uuid4().hex}"
            parts.append(marker)
            images.append((marker, part))
        else:
            parts.append(part)
    await page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=EDITOR_ORIGIN)
    await body.click()
    await page.evaluate("""async html => navigator.clipboard.write([
        new ClipboardItem({'text/html': new Blob([html], {type: 'text/html'})})
    ])""", "".join(parts))
    await body.press("ControlOrMeta+V")
    first_text = next(text.strip() for text in document.text if text.strip())
    await expect(body).to_contain_text(first_text[:20], timeout=10000)

    # Wait for a platform-hosted image before moving to the next marker.
    uploaded = body.locator('img[src*=".hdslb.com/"], img[src*=".biliimg.com/"], img[src*=".bilibili.com/"]')
    toolbar = frame.locator("eva3-toolbar-image")
    for index, (marker, source) in enumerate(images, 1):
        print(f"正在通过 B 站编辑器上传正文配图 {index}/{len(images)}：{source.name}", flush=True)
        try:
            await expect(body).to_contain_text(marker, timeout=10000)
            count = await uploaded.count()
            await select_marker(body, marker)
            await body.press("Backspace")
            await choose_image(page, toolbar, source, menu_frame=frame)
            await expect(uploaded).to_have_count(count + 1, timeout=35000)
            await expect(body).not_to_contain_text(marker)
        except (AssertionError, BrowserTimeoutError) as exc:
            raise RuntimeError(f"B 站正文配图「{source.name}」未在编辑器中上传完成") from exc

    if cover:
        await upload_article_cover(page, frame, cover)

    if originality == "original":
        declaration = frame.locator(".creation-declaration .declaration-item").filter(
            has_text=re.compile("声明此文章为原创")
        ).locator("label.vui_checkbox").first
        checkbox = declaration.locator('input[type="checkbox"]')
        if not await checkbox.is_checked():
            # Clicking the whole label can land on its nested 《原创声明》 link,
            # which opens the policy dialog and leaves the checkbox untouched.
            await declaration.locator(".vui_checkbox--input-box").click(timeout=5000)
        await expect(checkbox).to_be_checked()

    if ai_generated:
        declaration = frame.locator(".creation-declaration .declaration-item").filter(
            has_text=re.compile("AI辅助创作声明")
        ).locator("label.vui_checkbox").first
        checkbox = declaration.locator('input[type="checkbox"]')
        if not await checkbox.is_checked():
            await declaration.locator(".vui_checkbox--input-box").click(timeout=5000)
        await expect(checkbox).to_be_checked()
        print("已勾选 B 站专栏「AI辅助创作声明」。", flush=True)


async def confirm_article(page, frame, prepare_only):
    footer = frame.locator(".publish-footer")
    label = "保存为草稿" if prepare_only else "发布"
    result = re.compile(
        r"^(?:草稿保存成功|保存草稿成功|保存为草稿成功|保存成功|已保存(?:为|到)?草稿)[！!。]?$"
        if prepare_only else r"^(?:发布成功|投稿成功|提交成功|你的专栏已提交成功|已提交审核|发布成功，?等待审核)[！!。]?$"
    )
    await footer.get_by_role("button", name=label, exact=True).click(timeout=10000)
    clock = asyncio.get_running_loop().time
    deadline = clock() + 20
    while clock() < deadline:
        for scope in (page.main_frame, frame) if frame != page.main_frame else (frame,):
            status = scope.get_by_text(result).filter(visible=True)
            # Exclude article text itself from the result check.
            outside_editor = status.and_(scope.locator("body *:not(.eva3-editor, .eva3-editor *)"))
            try:
                if await outside_editor.count():
                    print("B 站专栏草稿已保存。" if prepare_only else "B 站已确认接收专栏投稿。", flush=True)
                    return
            except BrowserError:
                if page.is_closed():
                    raise
        await asyncio.sleep(0.25)
    raise RuntimeError(f"已点击 B 站「{label}」，平台结果未确认，请先在创作中心核对稿件")


@asynccontextmanager
async def open_article_editor(account_file, *, headless=True, preview=False):
    async with open_biliup_page(read_article_cookies(account_file), headless=headless) as page:
        if preview:
            start_task_browser_view(page, "bilibili")
        print("正在打开 B 站创作者中心，准备进入「投稿」。", flush=True)
        response = await page.goto(CREATOR_HOME, wait_until="domcontentloaded", timeout=35000)
        address = urlsplit(page.url)
        status = f" · HTTP {response.status}" if response is not None else ""
        print(f"B 站创作者中心当前路径：{address.path or '/'}{status}", flush=True)
        if address.hostname == "passport.bilibili.com":
            raise BilibiliLoginRequired("B 站专栏编辑器跳转到了登录页，请在账号集成中重新扫码")
        if address.scheme != "https" or address.netloc != "member.bilibili.com":
            raise RuntimeError("B 站专栏编辑器跳转到未知页面，无法确认登录状态")
        if response is not None and response.status >= 400:
            raise RuntimeError(f"B 站专栏编辑器返回 HTTP {response.status}")
        frame = await wait_for_article_editor(page)
        if frame.page != page and preview:
            await page.close()
            start_task_browser_view(frame.page, "bilibili")
        yield frame.page, frame


async def submit_article(account_file, *, title, content_file, cover=None, originality="none",
                         ai_generated=False, prepare_only=False, headless=True):
    document = load_article(content_file)
    async with open_article_editor(account_file, headless=headless, preview=True) as (page, frame):
        await fill_article(page, frame, title.strip(), document, cover, originality, ai_generated)
        await confirm_article(page, frame, prepare_only)
