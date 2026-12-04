"""微信公众号图文发布：标题、摘要、正文、封面与多步发表确认。

微信公众号正文编辑器（UEditor / ProseMirror）会过滤外部样式，且发表前需要连过
创作来源声明、发表方式、群发确认和管理员扫码验证。扫码验证只能由账号管理员
本人完成，本模块在检测到验证二维码后暂停并明确提示，不代劳、不绕过。
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from patchright.async_api import Page, TimeoutError as BrowserTimeoutError, async_playwright, expect

from utils.login_browser_view import start_task_browser_view
from utils.article_render import load_article
from uploader.wechat_uploader.constants import (
    WECHAT_ARTICLE_PATH, WECHAT_ARTICLE_TITLE_MAX, WECHAT_AUTHOR_MAX,
    WECHAT_DIGEST_MAX, WECHAT_IMAGE_SUFFIXES, WECHAT_TIMEZONE, WECHAT_ORIGINALITY,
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
COVER_NOTICE = re.compile(
    r"公共(?:图片库|图库|图片).{0,45}(?:下线|关闭|停用)|(?:下线|停用).{0,30}公共(?:图片库|图库|图片)",
    re.S,
)
COVER_DIALOG_ANCESTOR = (
    "xpath=ancestor::*[@role='dialog' or contains(concat(' ', normalize-space(@class), ' '), "
    "' weui-desktop-dialog__wrp ') or contains(concat(' ', normalize-space(@class), ' '), "
    "' weui-desktop-dialog ') or contains(concat(' ', normalize-space(@class), ' '), ' dialog ')][1]"
)
BODY_EDITOR = (
    '#ueditor_0 .ProseMirror[contenteditable="true"], '
    '.ProseMirror[contenteditable="true"]:not(.title-editor__input, .title-editor__input *, #title-editor *)'
)
DIGEST_INPUT = '#js_description'
COVER_DIALOG = (
    '[role="dialog"]:visible, .weui-desktop-dialog__wrp:visible, '
    '.weui-desktop-dialog:visible, .dialog:visible'
)
BODY_COVER_ENTRY = re.compile(r"^(?:从|在)正文(?:中)?(?:选择|选取)(?:图片|封面)?$")


class CoverLibraryUnavailable(RuntimeError):
    """The library closed or did not expose an upload control."""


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


async def open_wechat_cover_library(page: Page, cover: Path | None = None) -> bool:
    cover_box = await find_wechat_cover_box(page)
    if cover is not None:
        print(f"正在点击摘要左侧的「选择封面」，本地文件：{cover.name}", flush=True)
        trigger = cover_box.get_by_text(COVER_TRIGGER).filter(visible=True)
        try:
            async with page.expect_file_chooser(timeout=1800) as chooser:
                if await trigger.count() == 1:
                    await trigger.click(timeout=5000)
                else:
                    await cover_box.click(position={"x": 20, "y": 20}, timeout=5000)
        except BrowserTimeoutError:
            # The cover button can open a menu instead of a native picker.
            pass
        else:
            await (await chooser.value).set_files(str(cover))
            print("已将本地封面交给微信公众号文件选择器。", flush=True)
            return True
        input_file = cover_box.locator('input[type="file"][accept*="image"]')
        if await input_file.count() == 1:
            await input_file.set_input_files(str(cover))
            print("已将本地封面交给微信公众号封面上传控件。", flush=True)
            return True
        upload_label = re.compile(
            r"^(?:本地上传|本地图片|上传本地图片|选择本地图片|上传图片|上传封面|从本地上传|从电脑上传|从本地选择)$"
        )
        upload = cover_box.get_by_text(upload_label).filter(visible=True)
        if not await upload.count():
            upload = page.locator(".pop-opr__button").filter(has_text=upload_label, visible=True)
        if await upload.count() == 1:
            async with page.expect_file_chooser(timeout=8000) as chooser:
                await upload.click(timeout=5000)
            await (await chooser.value).set_files(str(cover))
            print("已通过「本地上传」选择原始封面文件。", flush=True)
            return True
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
        raise CoverLibraryUnavailable("微信公众号封面弹层没有唯一可见的「从图片库选择」入口") from exc
    await entry.click(timeout=5000)
    return False


async def dismiss_wechat_cover_notice(page: Page) -> bool:
    notice = page.get_by_text(COVER_NOTICE).filter(visible=True)
    if not await notice.count():
        return False
    dialog = notice.locator(COVER_DIALOG_ANCESTOR).filter(visible=True)
    if await dialog.count() != 1:
        raise RuntimeError("微信公众号提示公共图片库已下线，但无法定位提示弹窗")
    dismiss = dialog.get_by_text(re.compile(r"^(?:我知道了|知道了|好的|我已了解)$")).filter(visible=True)
    if not await dismiss.count():
        dismiss = dialog.get_by_text(
            re.compile(r"^(?:取消|关闭|暂不使用|暂不体验|稍后再说|以后再说)$")
        ).filter(visible=True)
    if await dismiss.count() != 1:
        dismiss = dialog.locator(
            '.weui-desktop-dialog__close-btn, [aria-label="关闭"], [title="关闭"]'
        ).filter(visible=True)
    if not await dismiss.count() and not await dialog.locator(".js_upload_btn_container").count():
        dismiss = dialog.get_by_text("确定", exact=True).filter(visible=True)
    if await dismiss.count() != 1:
        raise RuntimeError("微信公众号提示公共图片库已下线，未找到唯一的关闭入口")
    await dismiss.click(timeout=5000)
    await expect(notice).to_have_count(0, timeout=5000)
    print("已关闭公众号公共图片库下线提示，继续处理自有封面。", flush=True)
    return True


def build_article_url(token: str) -> str:
    """用当前会话 token 构造新建图文地址。"""
    return (f"https://mp.weixin.qq.com{WECHAT_ARTICLE_PATH}"
            f"?t=media/appmsg_edit_v2&action=edit&isNew=1&type=77"
            f"&createType=0&token={token}&lang=zh_CN")


class WechatArticle:
    """按原稿填写图文并核对；发表只触发一次，扫码验证交给管理员。"""

    def __init__(self, title, content_file, account_file, digest=None, author=None,
                 cover=None, originality="none", broadcast=True, prepare_only=False,
                 headless=False, debug=False, qr_timeout=600):
        self.title = title
        self.content_file = Path(content_file).expanduser().resolve()
        self.account_file = Path(account_file).resolve()
        self.digest = digest
        self.author = author
        self.cover = Path(cover).expanduser().resolve() if cover else None
        self.originality = originality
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
        if self.originality not in WECHAT_ORIGINALITY:
            raise ValueError(f"创作来源声明必须为: {', '.join(WECHAT_ORIGINALITY)}")
        if self.qr_timeout <= 0:
            raise ValueError("扫码验证期限必须大于 0 秒")
        self.document = load_article(self.content_file)
        if not "".join(self.document.text).strip():
            raise ValueError("微信公众号文章正文不能为空")
        if not self.account_file.is_file():
            raise FileNotFoundError("请先执行 sau wechat login 保存账号")
        self.identity = load_wechat_identity(self.account_file)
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
            await expect(body).to_contain_text(marker, timeout=15000)
            await body.evaluate("""(body, marker) => {
                body.focus(); const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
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
            if image.suffix.lower() == ".png":
                await page.evaluate("""async encoded => {
                    const bytes = Uint8Array.from(atob(encoded), c => c.charCodeAt(0));
                    await navigator.clipboard.write([
                        new ClipboardItem({'image/png': new Blob([bytes], {type: 'image/png'})})
                    ]);
                }""", base64.b64encode(image.read_bytes()).decode("ascii"))
                await body.press("ControlOrMeta+A")
                # 撤销全选对正文的影响：重新把光标放回标记处再粘贴。
                await body.evaluate("""(body, marker) => {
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
                }""", marker)
                await body.press("Backspace")
                await body.press("ControlOrMeta+V")
            else:
                image_input = page.locator('input[type="file"][accept*="image"]').last
                await image_input.set_input_files(str(image))
            await expect(body).not_to_contain_text(marker, timeout=30000)
            self.uploaded_images.append(str(image))

        await self.verify_form(page, title, body)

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
        """通过图片库上传独立封面；封面为可选项，失败时明确报错。"""
        if self.cover is None:
            return
        cover_box = await find_wechat_cover_box(page)
        applied = cover_box.locator("img[src]:visible")
        existing = await applied.evaluate_all("(images) => images.map(image => image.getAttribute('src'))")
        if existing:
            excluded = ", ".join(f"[src={json.dumps(src, ensure_ascii=False)}]" for src in set(existing))
            applied = applied.and_(page.locator(f"img:not({excluded})"))
        temporary_src = None
        try:
            if not await open_wechat_cover_library(page, self.cover):
                await self.select_uploaded_cover(page)
        except CoverLibraryUnavailable:
            temporary_src = await self.select_cover_from_body(page)
        # 等待异步出现的裁剪弹窗或已应用的封面。
        crop = page.locator(COVER_DIALOG).filter(
            has_text=re.compile(r"裁剪|选择封面尺寸")
        ).locator("button, a").filter(
            has_text=re.compile(r"^(?:确认|确定|完成)$"), visible=True,
        )
        try:
            await crop.or_(applied).first.wait_for(state="visible", timeout=10000)
            if await crop.count() == 1:
                await crop.click(timeout=5000)
            await applied.first.wait_for(state="visible", timeout=10000)
        except BrowserTimeoutError as exc:
            raise RuntimeError("微信公众号上传封面后未看到裁剪确认或封面预览") from exc
        if temporary_src:
            cover_src = await applied.first.get_attribute("src")
            await self.fill_article_form(page)
            body = page.locator(BODY_EDITOR).first
            await expect(body.locator(f"img[src={json.dumps(temporary_src)}]")).to_have_count(0, timeout=10000)
            await expect(applied.first).to_have_attribute("src", cover_src, timeout=10000)
            print("已通过正文选图设置封面，并恢复原稿正文。", flush=True)
        else:
            print("微信公众号编辑器已显示封面预览。", flush=True)

    async def select_cover_from_body(self, page: Page) -> str:
        """Use the supplied cover as a temporary editor image, then select that exact image."""
        print("公众号图片库没有可用的上传入口，改用「从正文选择」。", flush=True)
        body = page.locator(BODY_EDITOR).first
        cover_box = await find_wechat_cover_box(page)
        step = "将封面粘贴到正文"
        try:
            # Some editor versions only show the body picker after an image
            # is available. Insert the image before opening the cover menu.
            await body.click(timeout=5000)
            body_images = body.locator('img[src^="https://"], img[src^="//"], img[src^="http://"]')
            original = await body_images.evaluate_all("(images) => images.map(image => image.getAttribute('src'))")
            await body.evaluate("""node => {
                const range = document.createRange();
                range.selectNodeContents(node);
                range.collapse(false);
                const selection = node.ownerDocument.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
            }""")
            await body.press("Enter")
            # Clipboard image uploads use PNG in Chromium. Decode the supplied
            # image in the browser so JPEG and other accepted formats also work.
            await page.evaluate("""async encoded => {
                const bytes = Uint8Array.from(atob(encoded), byte => byte.charCodeAt(0));
                const image = await createImageBitmap(new Blob([bytes]));
                const canvas = document.createElement('canvas');
                canvas.width = image.width;
                canvas.height = image.height;
                canvas.getContext('2d').drawImage(image, 0, 0);
                image.close();
                const png = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
                await navigator.clipboard.write([new ClipboardItem({'image/png': png})]);
            }""", base64.b64encode(self.cover.read_bytes()).decode("ascii"))
            await body.press("ControlOrMeta+V")
            step = "等待临时封面上传到正文"
            if original:
                excluded = ", ".join(f"[src={json.dumps(src, ensure_ascii=False)}]" for src in set(original))
                body_images = body_images.and_(page.locator(f"img:not({excluded})"))
            await expect(body_images).to_have_count(1, timeout=30000)
            src = await body_images.get_attribute("src")
            step = "打开「从正文选择」"
            await cover_box.click(position={"x": 20, "y": 20}, timeout=5000)
            body_entry = page.locator(".pop-opr__button:visible").filter(has_text=BODY_COVER_ENTRY)
            if not await body_entry.count():
                body_entry = page.get_by_text(BODY_COVER_ENTRY).filter(visible=True)
            await expect(body_entry).to_have_count(1, timeout=5000)
            await body_entry.click(timeout=5000)
            step = "查找本次上传的封面缩略图"
            dialog = page.locator(COVER_DIALOG)
            # WeChat can resize the same CDN asset for the picker thumbnail.
            asset = re.search(r"/mmbiz_[a-z]+/[^/?]+/", src)
            source = json.dumps(asset.group() if asset else src)
            match = "*=" if asset else "="
            image = dialog.locator(
                f'img:is([src{match}{source}], [data-src{match}{source}]), [style*={source}]:not(img)'
            ).filter(visible=True)
            await expect(image).to_have_count(1, timeout=10000)
            step = "确认正文封面"
            picker = image.locator(COVER_DIALOG_ANCESTOR)
            await image.click(timeout=5000)
            confirm = picker.locator("button, a, [role='button']").filter(
                has_text=re.compile(r"^(?:确定|确认|下一步)(?:\s*[（(]\s*1(?:\s*/\s*1)?\s*[）)])?$"),
                visible=True,
            )
            # Some pickers advance to cropping immediately after clicking.
            if await image.count():
                await confirm.click(timeout=5000)
            return src
        except (AssertionError, BrowserTimeoutError) as exc:
            detail = str(exc).strip().partition("\n")[0]
            raise RuntimeError(f"微信公众号从正文选封面失败（{step}），已停止提交。{detail}") from exc

    async def select_uploaded_cover(self, page: Page) -> None:
        file_input = page.locator('.js_upload_btn_container:visible input[type="file"]')
        notice = page.get_by_text(COVER_NOTICE).filter(visible=True)
        try:
            await file_input.or_(notice).first.wait_for(state="attached", timeout=15000)
        except BrowserTimeoutError as exc:
            raise CoverLibraryUnavailable("微信公众号未打开封面图片库") from exc
        if await dismiss_wechat_cover_notice(page):
            personal_library = page.get_by_role(
                "tab", name=re.compile(r"^(?:我的图片|我的图库|个人图库|我的素材|本地素材)$"), selected=False
            ).filter(visible=True)
            if await personal_library.count() == 1:
                await personal_library.click(timeout=5000)
        try:
            await expect(file_input).to_have_count(1, timeout=15000)
        except AssertionError as exc:
            raise CoverLibraryUnavailable("微信公众号没有打开可上传的自有图片库") from exc
        library = page.locator(".js_upload_btn_container:visible").locator(COVER_DIALOG_ANCESTOR)
        thumbnails = library.locator(
            '.img_item img[src]:visible, .media_item img[src]:visible, [role="option"] img[src]:visible'
        )
        previous = await thumbnails.evaluate_all("(images) => images.map(image => image.getAttribute('src'))")
        new_thumbnails = None
        if previous:
            exclusions = ", ".join(f"[src={json.dumps(src, ensure_ascii=False)}]" for src in set(previous))
            new_thumbnails = thumbnails.and_(page.locator(f"img:not({exclusions})"))
        await file_input.set_input_files(str(self.cover))
        # The library can remount the upload input and render the selected
        # image as a thumbnail without any visible filename.
        selected_confirm = page.get_by_text(
            re.compile(r"^确定\s*[（(]\s*1(?:\s*/\s*1)?\s*[）)]$")
        ).filter(visible=True)
        filename = re.compile(rf"^{re.escape(self.cover.name)}$")
        preview = library.get_by_text(filename).or_(library.get_by_title(filename)).or_(
            library.get_by_alt_text(filename)
        ).filter(visible=True).first
        try:
            uploaded = selected_confirm.or_(preview)
            if new_thumbnails is not None:
                uploaded = uploaded.or_(new_thumbnails)
            await uploaded.or_(notice).first.wait_for(state="visible", timeout=30000)
            if await dismiss_wechat_cover_notice(page):
                if not await file_input.count() and not await uploaded.count():
                    raise CoverLibraryUnavailable("微信公众号下线提示关闭了封面图片库")
                await uploaded.first.wait_for(state="visible", timeout=30000)
            confirmation = selected_confirm
            if not await selected_confirm.count():
                candidate = new_thumbnails if new_thumbnails is not None and not await preview.count() else preview
                await expect(candidate).to_have_count(1, timeout=5000)
                selected_item = candidate.locator(
                    "xpath=ancestor-or-self::*[@aria-selected='true' or @aria-checked='true' "
                    "or contains(concat(' ', normalize-space(@class), ' '), ' selected ') "
                    "or contains(concat(' ', normalize-space(@class), ' '), ' img_item_selected ')][1]"
                )
                if not await selected_item.count() and not await selected_confirm.count():
                    await candidate.click(timeout=5000)
                plain_confirm = library.get_by_text("确定", exact=True).filter(visible=True)
                if await selected_item.count():
                    confirmation = selected_confirm.or_(plain_confirm)
            await expect(confirmation).to_have_count(1, timeout=5000)
            await confirmation.click(timeout=5000)
        except (AssertionError, BrowserTimeoutError) as exc:
            raise RuntimeError("微信公众号图片库未确认已选中一张封面，已停止发表") from exc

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
            "originality": self.originality, "broadcast": self.broadcast,
            "identity": self.identity, "result_file": str(result_file),
        }

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(**browser_launch_kwargs(self.headless))
            page = None
            submitted = False
            try:
                context = await browser.new_context(
                    storage_state=str(self.account_file), timezone_id="Asia/Shanghai")
                page = await context.new_page()
                start_task_browser_view(page, "wechat")
                token = await read_wechat_token(page)
                result["token_prefix"] = token[:4] + "***"
                article_url = build_article_url(token)
                response = await page.goto(article_url, wait_until="domcontentloaded", timeout=45000)
                if response is not None and response.status >= 400:
                    raise RuntimeError(f"微信公众号图文编辑器访问失败，HTTP {response.status}")
                if await read_wechat_identity(page) != self.identity:
                    raise RuntimeError("微信公众号编辑器账号与本地绑定不一致")

                await self.fill_article_form(page)
                await self.upload_cover(page)
                result.update(images=self.uploaded_images, manifest=self.document.manifest,
                              editor_url=page.url)
                result["status"] = "prepared"
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                screenshot = result_file.with_suffix(".png")
                await page.screenshot(path=str(screenshot), full_page=True)
                result["screenshot"] = str(screenshot)
                if self.prepare_only:
                    return result

                # 发表后依次处理创作来源声明、发表方式与群发确认；每步只点一次。
                publish = page.get_by_role("button", name="发表", exact=True).last
                await expect(publish).to_be_enabled(timeout=30000)
                result["status"] = "submission_unknown"
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                await publish.click()

                # 创作来源声明：按用户选择处理，不擅自替作者声明原创。
                try:
                    declare = page.get_by_role("button", name=re.compile("声明|原创|不声明|无需声明"))
                    if await declare.count() and await declare.first.is_visible(timeout=5000):
                        if self.originality == "original":
                            await page.get_by_role("button", name=re.compile("声明原创")).first.click()
                        else:
                            await page.get_by_role("button", name=re.compile("无需声明|不声明")).first.click()
                except Exception:
                    pass

                # 发表方式弹窗：群发通知开关按 --broadcast 决定。
                try:
                    if await page.get_by_text("发表方式", exact=False).count():
                        if self.broadcast:
                            toggle = page.locator('.weui-desktop-switch, [role="switch"]').first
                            if await toggle.count() and "on" not in (await toggle.get_attribute("class") or ""):
                                await toggle.click()
                        await page.get_by_role("button", name="发表", exact=True).last.click()
                        # 已开启群发通知的二次确认。
                        continue_btn = page.get_by_role("button", name=re.compile("继续发表"))
                        if await continue_btn.count() and await continue_btn.last.is_visible(timeout=5000):
                            await continue_btn.last.click()
                except Exception:
                    pass

                submitted = True
                # 管理员扫码验证：检测到二维码后暂停等待，超时则如实报告未知。
                try:
                    qr_hint = page.get_by_text(re.compile("扫码.*验证|管理员.*验证"))
                    if await qr_hint.count() and await qr_hint.first.is_visible(timeout=5000):
                        result["status"] = "awaiting_admin_qr"
                        result["message"] = "请用管理员微信扫码完成验证"
                        result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                        print("请用管理员微信扫描页面二维码完成验证；程序正在等待...", flush=True)
                        await expect(page).to_have_url(
                            re.compile(r"mp\.weixin\.qq\.com.*(home|appmsg)"),
                            timeout=self.qr_timeout * 1000)
                except Exception:
                    pass

                await page.wait_for_timeout(3000)
                result["status"] = "submitted"
                result["message"] = ("已提交发表；如触发扫码验证请确认已完成，"
                                     "并到「已发表」核实发布结果")
                result["success"] = True
                await page.screenshot(path=str(result_file.with_suffix(".submitted.png")), full_page=True)
                return result
            except Exception as exc:
                result["error"] = str(exc)
                if submitted:
                    result["status"] = "submission_unknown"
                elif result["status"] == "preparing":
                    result["status"] = "failed_before_submit"
                if self.debug and page is not None:
                    screenshot = result_file.with_suffix(".error.png")
                    await page.screenshot(path=str(screenshot), full_page=True)
                    result["screenshot"] = str(screenshot)
                detail = str(exc).strip().partition("\n")[0] or type(exc).__name__
                raise RuntimeError(f"微信公众号阶段={result['status']}，原因：{detail}\n结果文件={result_file}") from exc
            finally:
                result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                await browser.close()
