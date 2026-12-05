import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from uploader.douyin_uploader import main as douyin


class DouyinLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_navigation_retries_and_preserves_browser_view(self):
        for retry_succeeds in (True, False):
            with self.subTest(retry_succeeds=retry_succeeds):
                await self.check_login_navigation_retry(retry_succeeds)

    async def check_login_navigation_retry(self, retry_succeeds):
        page = Mock(url="https://creator.douyin.com/", is_closed=Mock(return_value=False))
        page.goto = AsyncMock(side_effect=[asyncio.TimeoutError(), None if retry_succeeds else asyncio.TimeoutError()])
        context = Mock(new_page=AsyncMock(return_value=page), add_init_script=AsyncMock(),
                       close=AsyncMock(), storage_state=AsyncMock())
        browser = Mock(new_context=AsyncMock(return_value=context), close=AsyncMock())
        manager = Mock()
        manager.__aenter__ = AsyncMock(return_value=Mock(chromium=Mock(launch=AsyncMock(return_value=browser))))
        manager.__aexit__ = AsyncMock(return_value=False)
        with patch.dict(douyin.os.environ, {}, clear=True), patch.object(
            douyin, "async_playwright", return_value=manager,
        ), patch.object(douyin, "start_login_view") as view, patch.object(
            douyin, "_save_douyin_qrcode", AsyncMock(return_value={"image_path": ""}),
        ) as save_qr, patch.object(
            douyin, "_wait_for_douyin_login", AsyncMock(return_value={"success": True, "qrcode": None}),
        ):
            async def navigate(*args, **kwargs):
                view.assert_called_once_with(page, "douyin")
                return await go_to(*args, **kwargs)

            go_to = page.goto
            page.goto = navigate
            result = await douyin.douyin_cookie_gen("account.json")

        self.assertEqual(go_to.await_count, 2)
        go_to.assert_awaited_with("https://creator.douyin.com/", wait_until="commit", timeout=25000)
        self.assertEqual(result["success"], retry_succeeds)
        if retry_succeeds:
            save_qr.assert_awaited_once()
            context.storage_state.assert_awaited_once_with(path="account.json")
        else:
            save_qr.assert_not_awaited()
            self.assertEqual(result["status"], "timeout")
            self.assertIn("打开抖音创作者中心登录页", result["message"])
        context.close.assert_awaited_once()
        browser.close.assert_awaited_once()

    async def test_container_login_sets_fullscreen_before_capturing_scan_page(self):
        from utils.login_browser_view import LoginScreen

        session = Mock(send=AsyncMock(side_effect=[{"windowId": 17}, None, None, None, None]), detach=AsyncMock())
        page = Mock(bring_to_front=AsyncMock())
        page.context.new_cdp_session = AsyncMock(return_value=session)
        with patch.object(douyin, "focused_douyin_window", AsyncMock(side_effect=[
            LoginScreen("42", -100, -40, 1800, 1080, 1600, 1000),
            LoginScreen("42", 0, 0, 1600, 1000, 1600, 1000),
        ])):
            self.assertTrue(await douyin._fit_douyin_login_window(page))
        session.send.assert_any_await("Browser.setWindowBounds", {
            "windowId": 17, "bounds": {"left": 0, "top": 0, "width": 1600, "height": 1000},
        })
        session.send.assert_awaited_with("Browser.setWindowBounds", {
            "windowId": 17, "bounds": {"windowState": "fullscreen"},
        })
        session.detach.assert_awaited_once()

    async def test_login_can_center_and_capture_canvas_qrcode(self):
        page = Mock()
        qrcode = page.locator.return_value.filter.return_value.first
        qrcode.wait_for = AsyncMock()
        qrcode.get_attribute = AsyncMock(return_value=None)
        qrcode.scroll_into_view_if_needed = AsyncMock()
        qrcode.screenshot = AsyncMock(return_value=b"png")
        with patch.dict(douyin.os.environ, {douyin.LOGIN_BROWSER_ENV: "/tmp/login"}):
            self.assertEqual(await douyin._extract_douyin_qrcode_src(page), "data:image/png;base64,cG5n")
        qrcode.wait_for.assert_awaited_once_with(state="visible", timeout=25000)
        qrcode.scroll_into_view_if_needed.assert_awaited_once_with(timeout=1500)
        qrcode.screenshot.assert_awaited_once_with(type="png", timeout=3000)

    async def test_existing_creator_page_can_confirm_login_without_opening_an_upload_tab(self):
        page = Mock(url="https://creator.douyin.com/creator-micro/home")
        page.context.cookies = AsyncMock(side_effect=TimeoutError)
        page.context.new_page = AsyncMock()
        page.get_by_text.return_value.first.is_visible = AsyncMock(return_value=False)
        page.locator.side_effect = lambda selector: Mock(count=AsyncMock(return_value=int(
            "#douyin-creator-master-side-upload:visible" in selector
            or "#douyin-creator-master-menu-nav-content:visible" in selector
        )))

        result = await douyin._wait_for_douyin_login(page, "account.json", {}, poll_interval=0, max_checks=1)

        self.assertTrue(result["success"])
        page.context.cookies.assert_not_awaited()
        page.context.new_page.assert_not_awaited()

    async def test_login_retries_verification_without_waiting_for_qr_page_redirect(self):
        page = Mock(url="https://creator.douyin.com/")
        cookie = {"name": "sessionid_ss", "value": "valid"}
        page.context.cookies = AsyncMock(side_effect=[[], [cookie], [cookie]])
        page.context.request.get = AsyncMock(return_value=Mock(ok=False, dispose=AsyncMock()))
        page.get_by_text.return_value.first.is_visible = AsyncMock(return_value=False)
        sms = Mock(count=AsyncMock(return_value=0))
        page.locator.return_value = sms
        expired = Mock(is_visible=AsyncMock(return_value=False))
        page.get_by_text.return_value.locator.return_value.first = expired
        probe = Mock(url=douyin.DOUYIN_UPLOAD_URL, goto=AsyncMock(return_value=None), close=AsyncMock())
        control = Mock(wait_for=AsyncMock(side_effect=[TimeoutError(), None]))
        probe.locator.return_value.first = control
        page.context.new_page = AsyncMock(return_value=probe)

        result = await douyin._wait_for_douyin_login(
            page, "account.json", {}, poll_interval=0, max_checks=10,
        )

        self.assertTrue(result["success"])
        self.assertEqual(page.url, "https://creator.douyin.com/")
        self.assertEqual(control.wait_for.await_count, 2)
        self.assertEqual(probe.close.await_count, 2)

    async def test_creator_account_response_confirms_login_without_opening_tab(self):
        page = Mock()
        response = Mock(ok=True, json=AsyncMock(return_value={
            "status_code": 0, "user": {"uid": "123456"},
        }), dispose=AsyncMock())
        page.context.request.get = AsyncMock(return_value=response)
        page.context.new_page = AsyncMock()
        self.assertTrue(await douyin._verify_douyin_login_in_context(page, has_session=True))
        page.context.new_page.assert_not_awaited()
        response.dispose.assert_awaited_once()
        response.json.return_value = {"status_code": 0, "user": {}}
        self.assertFalse(await douyin._douyin_account_confirms_login(page.context))

    async def test_sms_input_without_challenge_heading_is_not_security_verification(self):
        await self._check_sms_prompt(heading_visible=False, message="未报告扫码")

    async def test_real_sms_prompt_does_not_count_as_success(self):
        await self._check_sms_prompt(heading_visible=True, message="安全验证")

    async def _check_sms_prompt(self, heading_visible, message):
        page = Mock(url="https://creator.douyin.com/")
        page.context.cookies = AsyncMock(return_value=[])
        page.context.new_page = AsyncMock()
        challenge = Mock(first=Mock(is_visible=AsyncMock(return_value=heading_visible)))
        no_scan = Mock(first=Mock(is_visible=AsyncMock(return_value=False)))
        unexpired = Mock(first=Mock(is_visible=AsyncMock(return_value=False)))
        page.get_by_text.side_effect = [challenge, no_scan, unexpired]
        page.locator.return_value.count = AsyncMock(return_value=1)

        result = await douyin._wait_for_douyin_login(
            page, "account.json", {}, poll_interval=0, max_checks=1,
        )

        self.assertFalse(result["success"])
        self.assertIn(message, result["message"])
        page.context.new_page.assert_not_awaited()

    async def test_periodic_probe_can_confirm_session_without_qr_feedback_or_cookie_signal(self):
        page = Mock(url="https://creator.douyin.com/")
        page.context.cookies = AsyncMock(return_value=[])
        page.locator.return_value.count = AsyncMock(return_value=0)
        page.get_by_text.return_value.first.is_visible = AsyncMock(return_value=False)
        page.get_by_text.return_value.locator.return_value.first.is_visible = AsyncMock(return_value=False)
        probe = Mock(url=douyin.DOUYIN_UPLOAD_URL, goto=AsyncMock(return_value=None), close=AsyncMock())
        probe.locator.return_value.first.wait_for = AsyncMock()
        page.context.new_page = AsyncMock(return_value=probe)

        result = await douyin._wait_for_douyin_login(
            page, "account.json", {}, poll_interval=0, max_checks=8,
        )

        self.assertTrue(result["success"])
        page.context.new_page.assert_awaited_once()
        probe.close.assert_awaited_once()


    async def test_probe_redirect_does_not_wait_for_upload_controls(self):
        page = Mock()
        probe = Mock(url="https://creator.douyin.com/", goto=AsyncMock(return_value=None), close=AsyncMock())
        page.context.new_page = AsyncMock(return_value=probe)

        self.assertFalse(await douyin._verify_douyin_login_in_context(page))
        probe.locator.assert_not_called()
        probe.close.assert_awaited_once()

    async def test_headless_login_stops_with_manual_verification_result(self):
        page = Mock(url="https://creator.douyin.com/")
        page.context.cookies = AsyncMock(return_value=[])
        page.context.new_page = AsyncMock()
        page.locator.return_value.count = AsyncMock(return_value=1)
        visible = Mock(first=Mock(is_visible=AsyncMock(return_value=True)))
        hidden = Mock(first=Mock(is_visible=AsyncMock(return_value=False)))
        unexpired = hidden
        page.get_by_text.side_effect = [visible, hidden, unexpired, visible]

        result = await douyin._wait_for_douyin_login(
            page, "account.json", {}, poll_interval=0, max_checks=5, headless=True,
        )

        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "manual_verification_required")
        self.assertIn("--headed", result["message"])
        page.context.new_page.assert_not_awaited()

    async def test_expired_qrcode_is_refreshed_once_while_expiry_message_remains(self):
        page = Mock(url="https://creator.douyin.com/")
        page.context.cookies = AsyncMock(return_value=[])
        ordinary = Mock(first=Mock(is_visible=AsyncMock(return_value=False)))
        expiry = Mock(first=Mock(is_visible=AsyncMock(return_value=True)))
        page.get_by_text.side_effect = lambda text, **_: expiry if text == "二维码失效" else ordinary
        with patch.object(douyin, "_refresh_expired_douyin_qrcode", AsyncMock(return_value=None)) as refresh:
            result = await douyin._wait_for_douyin_login(
                page, "account.json", {"image_data_url": "old"}, poll_interval=0, max_checks=4,
            )
        self.assertFalse(result["success"])
        refresh.assert_awaited_once_with(page, expiry.first, "old")

    async def test_web_login_waits_for_manual_verification_and_then_checks_session(self):
        page = Mock(url="https://creator.douyin.com/", is_closed=Mock(return_value=False))
        page.locator.return_value.count = AsyncMock(return_value=0)
        page.get_by_text.return_value.first.is_visible = AsyncMock(side_effect=[
            douyin.PlaywrightError("Locator.is_visible: value: expected boolean, got object"), False,
        ])
        page.context.cookies = AsyncMock(return_value=[])
        with patch.dict(douyin.os.environ, {douyin.LOGIN_BROWSER_ENV: "/browser"}), patch.object(
            douyin, "_has_douyin_login_challenge", AsyncMock(side_effect=[True, True, False, False, False]),
        ) as challenge, patch.object(
            douyin, "_verify_douyin_login_in_context", AsyncMock(return_value=True),
        ) as verify:
            result = await douyin._wait_for_douyin_login(
                page, "account.json", {}, poll_interval=0, max_checks=5, headless=True,
            )
        self.assertTrue(result["success"])
        self.assertEqual(challenge.await_count, 5)
        page.context.cookies.assert_awaited_once()
        verify.assert_awaited_once_with(page, has_session=False)

    async def test_web_login_pauses_traffic_while_douyin_reports_busy(self):
        page = Mock(url="https://creator.douyin.com/")
        page.locator.return_value.count = AsyncMock(return_value=1)
        with patch.dict(douyin.os.environ, {douyin.LOGIN_BROWSER_ENV: "/browser"}):
            result = await douyin._wait_for_douyin_login(
                page, "account.json", {}, poll_interval=0, max_checks=9,
            )
        self.assertIn("系统繁忙", result["message"])
        page.context.cookies.assert_not_called()
        page.context.new_page.assert_not_called()
        page.get_by_text.assert_not_called()


class DouyinCookieCheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_browser_start_timeout_is_reported_instead_of_marking_cookie_expired(self):
        from contextlib import asynccontextmanager
        from unittest.mock import patch

        launch = AsyncMock(side_effect=TimeoutError())

        @asynccontextmanager
        async def playwright():
            yield Mock(chromium=Mock(launch=launch))

        with patch.object(douyin.os.path, "exists", return_value=True), patch.object(
            douyin, "async_playwright", playwright,
        ):
            with self.assertRaisesRegex(RuntimeError, "启动浏览器.*超时"):
                await douyin.cookie_auth("account.json")
        launch.assert_awaited_once()

    async def test_browser_network_timeout_is_reported_and_browser_is_closed(self):
        from contextlib import asynccontextmanager
        from unittest.mock import patch

        page = Mock(goto=AsyncMock(side_effect=douyin.PlaywrightTimeoutError("slow navigation")))
        context = Mock(new_page=AsyncMock(return_value=page))
        context.request.get = AsyncMock(return_value=Mock(ok=False, dispose=AsyncMock()))
        browser = Mock(new_context=AsyncMock(return_value=context), close=AsyncMock())
        launch = AsyncMock(return_value=browser)

        @asynccontextmanager
        async def playwright():
            yield Mock(chromium=Mock(launch=launch))

        with patch.object(douyin.os.path, "exists", return_value=True), patch.object(
            douyin, "async_playwright", playwright,
        ), patch.object(douyin, "set_init_script", AsyncMock(return_value=context)):
            with self.assertRaisesRegex(RuntimeError, "加载抖音创作者中心.*超时"):
                await douyin.cookie_auth("account.json")
        launch.assert_awaited_once()
        browser.close.assert_awaited_once()
