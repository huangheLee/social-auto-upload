import unittest
from unittest.mock import AsyncMock, Mock, patch

from uploader.douyin_uploader import main as douyin


class DouyinUploadWaitTests(unittest.IsolatedAsyncioTestCase):
    async def test_second_failure_stops_without_publish(self):
        uploader = Mock(handle_upload_error=AsyncMock())
        failure = Mock(
            is_visible=AsyncMock(return_value=True),
            inner_text=AsyncMock(return_value="上传失败，网络异常"),
            wait_for=AsyncMock(),
        )
        page = Mock()
        page.locator.return_value.filter.return_value.first = failure
        with patch.object(douyin.asyncio, "sleep", AsyncMock()):
            with self.assertRaisesRegex(RuntimeError, "重试后仍失败.*网络异常"):
                await douyin.DouYinVideo.wait_for_video_upload(uploader, page)
        uploader.handle_upload_error.assert_awaited_once_with(page)

    async def test_missing_completion_is_bounded(self):
        page = Mock()
        uploader = Mock(_read_upload_progress=AsyncMock(return_value="转码中"))
        with patch.object(douyin, "DOUYIN_VIDEO_UPLOAD_TIMEOUT", 0):
            with self.assertRaisesRegex(TimeoutError, "未点击发布.*转码中"):
                await douyin.DouYinVideo.wait_for_video_upload(uploader, page)

    def test_request_diagnostics_return_host_without_signed_url(self):
        request = Mock(method="PUT", url="https://upload.example.com/file?signature=test")
        self.assertEqual(douyin.DouYinVideo._upload_request_host(request), "upload.example.com")
        request.method = "GET"
        self.assertIsNone(douyin.DouYinVideo._upload_request_host(request))

    async def test_video_validation_does_not_launch_a_separate_browser(self):
        uploader = douyin.DouYinVideo("标题", "video.mp4", [], 0, "account.json")
        browser = Mock(close=AsyncMock())
        launch = AsyncMock(return_value=browser)
        playwright = Mock(chromium=Mock(launch=launch))

        with (
            patch.object(douyin.os.path, "exists", return_value=True),
            patch.object(douyin, "cookie_auth", AsyncMock()) as cookie_auth,
            patch.object(uploader, "validate_video_file", return_value="video.mp4"),
            patch.object(uploader, "_upload_video_in_browser", AsyncMock(side_effect=RuntimeError("upload failed"))),
        ):
            with self.assertRaisesRegex(RuntimeError, "upload failed"):
                await uploader.upload(playwright)

        cookie_auth.assert_not_awaited()
        launch.assert_awaited_once()
        browser.close.assert_awaited_once()

    async def test_video_flow_skips_declaration_when_omitted(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            video_file = Path(directory) / "video.mp4"
            video_file.touch()
            uploader = douyin.DouYinVideo("标题", str(video_file), [], 0, "account.json", collection_name="合集")
            browser = Mock(new_context=AsyncMock())
            page = Mock(wait_for_url=AsyncMock())
            page.locator.return_value.first.set_input_files = AsyncMock()
            page.locator.return_value.first.wait_for = AsyncMock()

            with (
                patch.object(douyin, "set_init_script", AsyncMock()),
                patch.object(uploader, "open_upload_page", AsyncMock(return_value=page)),
                patch.object(uploader, "wait_for_video_upload", AsyncMock()),
                patch.object(uploader, "fill_title_and_description", AsyncMock()),
                patch.object(uploader, "apply_self_declaration", AsyncMock()) as declaration,
                patch.object(uploader, "apply_collection", AsyncMock(side_effect=RuntimeError("end of test"))),
            ):
                with self.assertRaisesRegex(RuntimeError, "end of test"):
                    await uploader._upload_video_in_browser(browser)
            declaration.assert_not_awaited()
            self.assertIsNone(uploader.declaration)

    async def test_delayed_publish_navigation_does_not_click_twice(self):
        uploader = Mock(handle_auto_video_cover=AsyncMock(return_value=False))
        publish_button = Mock(count=AsyncMock(return_value=1), click=AsyncMock())
        page = Mock(evaluate=AsyncMock(), get_by_role=Mock(return_value=publish_button))
        page.locator.return_value.first.count = AsyncMock(return_value=0)
        page.wait_for_url = AsyncMock(side_effect=[douyin.PlaywrightTimeoutError("pending"), None])

        with patch.object(douyin.asyncio, "sleep", AsyncMock()):
            await douyin.DouYinVideo._submit_video(uploader, page)

        publish_button.click.assert_awaited_once()
        self.assertEqual(page.wait_for_url.await_count, 2)
        pattern = page.wait_for_url.await_args.args[0]
        self.assertIsNotNone(pattern.match("https://creator.douyin.com/creator-micro/work-management/work-detail/123"))
        self.assertIsNone(pattern.match("https://creator.douyin.com/creator-micro/content/post/video"))
