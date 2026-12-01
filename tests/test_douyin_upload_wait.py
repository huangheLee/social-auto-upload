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
        with patch.object(douyin, "DOUYIN_VIDEO_UPLOAD_TIMEOUT", 0):
            with self.assertRaisesRegex(TimeoutError, "未点击发布"):
                await douyin.DouYinVideo.wait_for_video_upload(Mock(), page)

    def test_request_diagnostics_return_host_without_signed_url(self):
        request = Mock(method="PUT", url="https://upload.example.com/file?signature=test")
        self.assertEqual(douyin.DouYinVideo._upload_request_host(request), "upload.example.com")
        request.method = "GET"
        self.assertIsNone(douyin.DouYinVideo._upload_request_host(request))
