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


def test_login_verifies_creator_center_when_qr_tab_stays_open():
    from unittest.mock import AsyncMock, Mock, patch

    from uploader.tencent_uploader import main as tencent

    async def scenario():
        page = Mock(url=tencent.TENCENT_LOGIN_URL)
        probe = AsyncMock()
        probe.url = tencent.TENCENT_HOME_URL + "/?from=login"
        probe.is_closed = Mock(return_value=False)
        probe.goto.return_value = None
        marker = Mock(wait_for=AsyncMock(), is_visible=AsyncMock(side_effect=[False, True]))
        probe.get_by_role = Mock(return_value=Mock(first=marker))
        page.context = Mock(new_page=AsyncMock(return_value=probe))
        with (
            patch.object(tencent, "_is_tencent_qrcode_scanned", AsyncMock(return_value=True)),
            patch.object(tencent, "_tencent_login_cookies", AsyncMock(return_value=set())),
            patch.object(tencent, "_is_tencent_qrcode_expired", AsyncMock(return_value=False)),
        ):
            result = await tencent._wait_for_tencent_login(page, "session.json", None, max_checks=1)

        assert result["success"]
        assert page.url == tencent.TENCENT_LOGIN_URL
        probe.goto.assert_awaited_once_with(tencent.TENCENT_HOME_URL, wait_until="domcontentloaded", timeout=12000)
        marker.wait_for.assert_awaited_once_with(state="visible", timeout=8000)
        probe.close.assert_awaited_once()

    asyncio.run(scenario())


def test_login_checks_home_even_when_scan_and_cookie_changes_are_not_detected():
    from unittest.mock import AsyncMock, Mock, patch

    from uploader.tencent_uploader import main as tencent

    async def scenario():
        page = Mock(url=tencent.TENCENT_LOGIN_URL)
        verify = AsyncMock(return_value=True)
        with (
            patch.object(tencent, "time", Mock(monotonic=Mock(side_effect=[0, 12]))),
            patch.object(tencent, "_is_tencent_login_completed", AsyncMock(return_value=False)),
            patch.object(tencent, "_is_tencent_qrcode_scanned", AsyncMock(return_value=False)),
            patch.object(tencent, "_tencent_login_cookies", AsyncMock(return_value=set())),
            patch.object(tencent, "_verify_tencent_login_in_context", verify),
        ):
            result = await tencent._wait_for_tencent_login(page, "session.json", None, max_checks=1)
        assert result["success"]
        verify.assert_awaited_once_with(page)

    asyncio.run(scenario())
