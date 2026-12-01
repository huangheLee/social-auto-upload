import asyncio

from patchright.async_api import async_playwright

from uploader.douyin_uploader.main import DOUYIN_UPLOAD_INPUT, DouYinBaseUploader, DouYinVideo, _douyin_form_diagnostics


def test_douyin_title_accepts_editable_new_editor_and_ignores_readonly_placeholder():
    async def scenario():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome", headless=True)
            try:
                page = await browser.new_page()
                for field in (
                    '<input id="title" placeholder="请输入视频标题（选填）">',
                    '<label for="title">作品标题</label><textarea id="title"></textarea>',
                    '<div id="title" contenteditable="true" data-placeholder="请输入标题"></div>',
                ):
                    await page.set_content(
                        '<input placeholder="填写作品标题" value="只读" readonly>'
                        '<input placeholder="填写作品短标题" value="旧短标题">'
                        + field
                        + '<div class="zone-container" contenteditable="true"></div>'
                    )
                    await DouYinBaseUploader.fill_title_and_description(None, page, "测试标题", "视频正文")
                    assert await page.locator("#title").evaluate("(el) => el.value ?? el.textContent") == "测试标题"
                    assert await page.locator("[readonly]").input_value() == "只读"
                    assert await page.get_by_placeholder("填写作品短标题").input_value() == "旧短标题"
                    assert await page.locator(".zone-container").inner_text() == "视频正文"
                await page.set_content('<input id="title" placeholder="填写作品标题">')
                await DouYinBaseUploader.fill_title_and_description(None, page, "只有标题", "")
                assert await page.locator("#title").input_value() == "只有标题"
                await page.set_content(
                    '<div id="root"><input placeholder="作品标题"><textarea aria-label="视频简介"></textarea>'
                    '<input type="file" accept=".mp4" hidden></div>'
                )
                await DouYinBaseUploader.fill_title_and_description(None, page, "新标题", "新正文")
                assert await page.get_by_role("textbox", name="视频简介").input_value() == "新正文"
                assert await page.locator(DOUYIN_UPLOAD_INPUT).count() == 1
                diagnostics = await _douyin_form_diagnostics(page)
                assert diagnostics["rootChildren"] == 3
                assert diagnostics["fields"][-1]["accept"] == ".mp4"
                assert "新正文" not in str(diagnostics)
                await page.set_content('<div class="progress-div">上传中 42%</div><progress value="42" max="100"></progress>')
                assert await DouYinVideo._read_upload_progress(page) == "上传中、42%"
            finally:
                await browser.close()

    asyncio.run(scenario())
