import asyncio

from patchright.async_api import async_playwright

from uploader.ks_uploader.main import _click_visible_publish_confirm


def test_click_visible_publish_confirm_uses_modal_primary_button():
    async def scenario():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True, channel="chrome")
            page = await browser.new_page()
            await page.set_content(
                """
                <div class="ant-modal-confirm-centered">
                  <button type="button">取消</button>
                  <button type="button" class="ant-btn-primary">确认发布</button>
                </div>
                """
            )
            await page.locator("button.ant-btn-primary").evaluate(
                "button => button.addEventListener('click', () => window.publishConfirmed = true)"
            )

            assert await _click_visible_publish_confirm(page) is True
            assert await page.evaluate("window.publishConfirmed") is True
            await browser.close()

    asyncio.run(scenario())


def test_click_visible_publish_confirm_is_noop_without_modal():
    async def scenario():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True, channel="chrome")
            page = await browser.new_page()
            await page.set_content("<button>发布</button>")

            assert await _click_visible_publish_confirm(page) is False
            await browser.close()

    asyncio.run(scenario())


def test_login_checks_changed_session_without_waiting_for_qr_form_to_disappear():
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, Mock, patch

    from uploader.ks_uploader import main as kuaishou

    async def scenario():
        login_page = AsyncMock()
        login_page.url = kuaishou.KUAISHOU_LOGIN_URL
        probe = AsyncMock()
        probe.url = kuaishou.KUAISHOU_UPLOAD_URL
        context = AsyncMock()
        context.new_page.side_effect = [login_page, probe, probe]
        cookie = {"domain": ".kuaishou.com", "path": "/", "name": "session", "value": "new"}
        context.cookies.side_effect = [[], [cookie], [cookie]]
        browser = AsyncMock()
        browser.new_context.return_value = context

        @asynccontextmanager
        async def playwright():
            yield Mock(chromium=Mock(launch=AsyncMock(return_value=browser)))

        account_file = "kuaishou_test.json"
        with (
            patch.object(kuaishou, "async_playwright", playwright),
            patch.object(kuaishou, "set_init_script", AsyncMock(return_value=context)),
            patch.object(kuaishou, "_save_ks_qrcode", AsyncMock(return_value={"image_path": "test-qr.png"})),
            patch.object(kuaishou, "remove_qrcode_file", return_value=True),
            patch.object(kuaishou, "_is_ks_login_page_gone", AsyncMock(return_value=False)),
            patch.object(kuaishou, "_is_ks_qrcode_expired", AsyncMock(return_value=False)),
            patch.object(kuaishou, "_has_ks_upload_controls", AsyncMock(side_effect=[False, True])),
        ):
            result = await kuaishou.get_ks_cookie(account_file, headless=True, poll_interval=0, max_checks=4)

        assert result["success"]
        context.storage_state.assert_awaited_once_with(path=account_file)
        assert probe.close.await_count == 2
        assert login_page.url == kuaishou.KUAISHOU_LOGIN_URL

    asyncio.run(scenario())



def test_note_description_uses_the_editor_counter_and_fails_before_submit():
    from unittest.mock import AsyncMock, Mock

    from uploader.ks_uploader.main import KSNote

    async def scenario():
        page = Mock(evaluate=AsyncMock(side_effect=[[501, 500], [500, 500]]))
        uploader = KSNote.__new__(KSNote)
        uploader.note_description_error = Mock(return_value=Mock(count=AsyncMock(return_value=0)))

        try:
            await uploader.check_note_description(page, "正文")
        except ValueError as exc:
            assert "最多 500 字（含话题），当前 501 字" in str(exc)
        else:
            raise AssertionError("超限描述应停止发布")
        await uploader.check_note_description(page, "正文")

    asyncio.run(scenario())
