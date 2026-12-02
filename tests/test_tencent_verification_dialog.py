import asyncio
from pathlib import Path

from patchright.async_api import async_playwright

from uploader.tencent_uploader.main import TencentBaseUploader


def test_wait_for_realtime_verification_saves_qr_and_resumes(tmp_path: Path):
    async def scenario():
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True, channel="chrome")
            page = await browser.new_page()
            await page.set_content(
                """
                <div class="weui-desktop-dialog__wrp">
                  <div>为保障账号安全，需用管理员微信扫码完成实名验证后才能继续发表</div>
                  <div class="qr">QR</div>
                </div>
                """
            )
            uploader = TencentBaseUploader(publish_date=0, account_file="unused")
            qr_path = tmp_path / "verification.png"

            async def dismiss_dialog():
                await page.wait_for_timeout(150)
                await page.locator("div.weui-desktop-dialog__wrp").evaluate("el => el.remove()")

            dismiss_task = asyncio.create_task(dismiss_dialog())
            result = await uploader.wait_for_realtime_verification(
                page,
                qr_path=qr_path,
                timeout_seconds=2,
                poll_interval_seconds=0.05,
            )
            await dismiss_task
            await browser.close()

            assert result == qr_path
            assert qr_path.is_file()
            assert qr_path.stat().st_size > 0

    asyncio.run(scenario())


def test_login_verifies_session_changes_in_the_original_tab():
    from unittest.mock import AsyncMock, Mock, patch

    from uploader.tencent_uploader import main as tencent

    async def scenario():
        page = Mock(url=tencent.TENCENT_LOGIN_URL)
        cookies = AsyncMock(side_effect=[{"changed"}, {"changed"}])
        verify = AsyncMock(return_value=True)
        with (
            patch.object(tencent, "time", Mock(monotonic=Mock(side_effect=[0, 0, 6]))),
            patch.object(tencent, "_is_tencent_qrcode_scanned", AsyncMock(return_value=False)),
            patch.object(tencent, "_tencent_login_cookies", cookies),
            patch.object(tencent, "_is_tencent_qrcode_expired", AsyncMock(return_value=False)),
            patch.object(tencent, "_verify_tencent_creator_page", verify),
        ):
            result = await tencent._wait_for_tencent_login(
                page, "session.json", None, poll_interval=0, max_checks=2, initial_cookies=set(),
            )
        assert result["success"]
        verify.assert_awaited_once_with(page)
        page.context.new_page.assert_not_called()

    asyncio.run(scenario())


def test_login_keeps_existing_qr_while_waiting_for_browser_authorization():
    from unittest.mock import AsyncMock, Mock, patch

    from uploader.tencent_uploader import main as tencent

    async def scenario():
        page = Mock(url=tencent.TENCENT_LOGIN_URL)
        verify = AsyncMock()
        with (
            patch.object(tencent, "_is_tencent_qrcode_scanned", AsyncMock(return_value=True)),
            patch.object(tencent, "_tencent_login_cookies", AsyncMock(return_value=set())),
            patch.object(tencent, "_is_tencent_qrcode_expired", AsyncMock(return_value=False)),
            patch.object(tencent, "_verify_tencent_creator_page", verify),
        ):
            result = await tencent._wait_for_tencent_login(page, "session.json", None, poll_interval=0, max_checks=2)
        assert result["status"] == "timeout"
        verify.assert_not_awaited()
        page.goto.assert_not_called()
        page.context.new_page.assert_not_called()

    asyncio.run(scenario())


def test_login_keeps_current_session_after_creator_page_timeout():
    from unittest.mock import AsyncMock, Mock, patch

    from uploader.tencent_uploader import main as tencent

    async def scenario():
        page = Mock(url=tencent.TENCENT_LOGIN_URL, goto=AsyncMock(side_effect=TimeoutError))
        with (
            patch.object(tencent, "time", Mock(monotonic=Mock(side_effect=[0, 6, 6, 26, 26]))),
            patch.object(tencent, "_is_tencent_qrcode_scanned", AsyncMock(return_value=False)),
            patch.object(tencent, "_tencent_login_cookies", AsyncMock(side_effect=[set(), {"changed"}])),
            patch.object(tencent, "_is_tencent_qrcode_expired", AsyncMock(return_value=False)),
            patch.object(tencent, "_save_tencent_qrcode", AsyncMock()) as save_qr,
        ):
            result = await tencent._wait_for_tencent_login(page, "session.json", None, poll_interval=0, max_checks=1)
        assert result["status"] == "timeout"
        page.goto.assert_awaited_once_with(tencent.TENCENT_HOME_URL, wait_until="commit", timeout=20000)
        save_qr.assert_not_awaited()

    asyncio.run(scenario())


def test_login_can_finish_after_initial_cookie_read_times_out():
    from unittest.mock import AsyncMock, Mock, patch

    from uploader.tencent_uploader import main as tencent

    async def scenario():
        page = Mock(url=tencent.TENCENT_HOME_URL)
        for timeout in (asyncio.TimeoutError(), tencent.BrowserTimeoutError("Browser operation timed out")):
            with (
                patch.object(tencent, "_tencent_login_cookies", AsyncMock(side_effect=timeout)),
                patch.object(tencent, "_is_tencent_login_completed", AsyncMock(return_value=True)),
            ):
                result = await tencent._wait_for_tencent_login(page, "session.json", None, max_checks=1)
            assert result["success"]

    asyncio.run(scenario())


def test_login_preserves_existing_cookie_when_saving_times_out():
    from tempfile import TemporaryDirectory
    from unittest.mock import AsyncMock, Mock

    from uploader.tencent_uploader import main as tencent

    async def scenario():
        with TemporaryDirectory() as directory:
            target = Path(directory) / "session.json"
            target.write_text("existing session", encoding="utf-8")
            context = Mock(storage_state=AsyncMock(side_effect=asyncio.TimeoutError))
            try:
                await tencent._save_tencent_login_state(context, target)
            except RuntimeError as exc:
                assert "保存会话超过 20 秒" in str(exc)
            else:
                raise AssertionError("会话保存超时应返回明确错误")
            assert target.read_text(encoding="utf-8") == "existing session"
            assert list(target.parent.iterdir()) == [target]

    asyncio.run(scenario())
