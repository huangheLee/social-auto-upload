"""微信公众号 uploader 的纯逻辑与 CLI 注册验证（不依赖真实浏览器）。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from sau_cli import build_parser
from uploader.wechat_uploader.article import (
    BODY_EDITOR, COVER_BOX, EDUCATION_DIALOG, CoverLibraryUnavailable, WechatArticle, build_article_url, dismiss_wechat_editor_guide,
    open_wechat_cover_library,
)
from uploader.wechat_uploader.constants import WECHAT_ARTICLE_PATH
from uploader.wechat_uploader.session import read_wechat_identity, wechat_is_login_url, wechat_token_from_url


class WechatUrlTests(unittest.TestCase):
    def test_token_from_valid_home_url(self):
        url = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456789&lang=zh_CN"
        self.assertEqual(wechat_token_from_url(url), "123456789")

    def test_token_missing_or_malformed_returns_none(self):
        self.assertIsNone(wechat_token_from_url("https://mp.weixin.qq.com/cgi-bin/home?lang=zh_CN"))
        self.assertIsNone(wechat_token_from_url("https://mp.weixin.qq.com/cgi-bin/home?token=abc"))

    def test_article_url_contains_current_token_and_new_params(self):
        url = build_article_url("123456789")
        self.assertIn(WECHAT_ARTICLE_PATH, url)
        self.assertIn("token=123456789", url)
        self.assertIn("isNew=1", url)
        self.assertIn("type=77", url)
        self.assertNotIn("token=987654321", url)

    def test_login_url_detection(self):
        self.assertTrue(wechat_is_login_url("https://mp.weixin.qq.com/"))
        self.assertTrue(wechat_is_login_url("https://mp.weixin.qq.com/cgi-bin/loginpage"))
        self.assertFalse(wechat_is_login_url(
            "https://mp.weixin.qq.com/cgi-bin/home?token=123456789"))


class WechatIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_identity_waits_for_account_metadata_after_login_redirect(self):
        page = Mock(url="https://mp.weixin.qq.com/cgi-bin/home?token=123456789")
        page.locator.return_value.filter.return_value.count = AsyncMock(return_value=0)
        page.evaluate = AsyncMock(side_effect=["", " 示例公众号 "])
        page.title = AsyncMock(return_value="微信公众号后台")
        self.assertEqual(await read_wechat_identity(page, timeout=2), {"nickname": "示例公众号"})
        self.assertFalse(page.evaluate.await_args.kwargs["isolated_context"])

    async def test_identity_timeout_reports_that_the_session_was_not_bound(self):
        page = Mock(url="https://mp.weixin.qq.com/cgi-bin/home?token=123456789")
        page.locator.return_value.filter.return_value.count = AsyncMock(return_value=0)
        page.evaluate = AsyncMock(return_value="")
        page.title = AsyncMock(return_value="微信公众号后台")
        with self.assertRaisesRegex(RuntimeError, "会话尚未绑定"):
            await read_wechat_identity(page, timeout=0.02)


class WechatEditorGuideTests(unittest.IsolatedAsyncioTestCase):
    async def test_body_cover_is_uploaded_before_opening_the_picker(self):
        page = Mock(evaluate=AsyncMock())
        body = Mock(click=AsyncMock(), evaluate=AsyncMock(), press=AsyncMock())
        body.locator.return_value.evaluate_all = AsyncMock(return_value=[])
        body.locator.return_value.get_attribute = AsyncMock(return_value="https://example.com/cover.png")
        cover_box = Mock()
        picker = Mock()
        picker.filter.return_value.count = AsyncMock(return_value=1)

        async def open_menu(**kwargs):
            body.press.assert_awaited_with("ControlOrMeta+V")

        cover_box.filter.return_value.first.click = AsyncMock(side_effect=open_menu)
        cover_box.filter.return_value.evaluate_all = AsyncMock(return_value=[0])
        cover_box.filter.return_value.nth.return_value = cover_box.filter.return_value.first
        page.locator.side_effect = {
            BODY_EDITOR: Mock(first=body), COVER_BOX: cover_box, ".pop-opr__button:visible": picker,
        }.__getitem__
        picker.filter.return_value.click = AsyncMock(side_effect=AssertionError("菜单被遮挡"))
        with tempfile.TemporaryDirectory() as directory:
            cover = Path(directory) / "cover.png"
            cover.write_bytes(b"image")
            with patch("uploader.wechat_uploader.article.expect") as expect:
                expect.return_value.to_have_count = AsyncMock()
                with self.assertRaisesRegex(RuntimeError, "打开「从正文选择」.*菜单被遮挡"):
                    await WechatArticle.select_cover_from_body(Mock(cover=cover), page)
        cover_box.filter.return_value.first.click.assert_awaited_once()

    async def test_cover_uses_body_picker_and_refills_the_article_when_library_is_unavailable(self):
        page = Mock()
        selector = page.locator.return_value
        selector.filter.return_value.evaluate_all = AsyncMock(return_value=[0])
        selector.filter.return_value.nth.return_value = selector.filter.return_value.first
        applied = selector.filter.return_value.first.locator.return_value
        applied.evaluate_all = AsyncMock(return_value=[])
        applied.first.wait_for = AsyncMock()
        applied.first.get_attribute = AsyncMock(return_value="https://example.com/cover-crop")
        crop = selector.filter.return_value.locator.return_value.filter.return_value
        crop.or_.return_value.first.wait_for = AsyncMock()
        crop.count = AsyncMock(return_value=0)
        article = Mock(cover=Path("封面.png"))
        article.select_uploaded_cover = AsyncMock(side_effect=CoverLibraryUnavailable())
        article.select_cover_from_body = AsyncMock(return_value="https://example.com/temporary-cover")
        article.fill_article_form = AsyncMock()
        with (
            patch("uploader.wechat_uploader.article.open_wechat_cover_library", new_callable=AsyncMock, return_value=False),
            patch("uploader.wechat_uploader.article.expect") as expect,
        ):
            expect.return_value.to_have_count = AsyncMock()
            expect.return_value.to_have_attribute = AsyncMock()
            await WechatArticle.upload_cover(article, page)
        article.select_cover_from_body.assert_awaited_once_with(page)
        article.fill_article_form.assert_awaited_once_with(page)
        expect.return_value.to_have_count.assert_awaited_once_with(0, timeout=10000)
        expect.return_value.to_have_attribute.assert_awaited_once_with(
            "src", "https://example.com/cover-crop", timeout=10000,
        )

    async def test_cover_supplies_the_local_file_to_the_picker_opened_by_select_cover(self):
        page = Mock()
        boxes = page.locator.return_value.filter.return_value
        boxes.evaluate_all = AsyncMock(return_value=[1, 0])
        box = boxes.nth.return_value
        trigger = box.get_by_text.return_value.filter.return_value
        trigger.count = AsyncMock(return_value=1)
        trigger.click = AsyncMock()
        chooser = Mock(set_files=AsyncMock())
        context = page.expect_file_chooser.return_value = AsyncMock()
        chooser_event = Mock()
        chooser_event.value = AsyncMock(return_value=chooser)()
        context.__aenter__.return_value = chooser_event
        self.assertTrue(await open_wechat_cover_library(page, Path("封面.png")))
        chooser.set_files.assert_awaited_once_with("封面.png")
        boxes.nth.assert_called_once_with(1)
        self.assertIsNotNone(box.get_by_text.call_args.args[0].fullmatch("拖拽或选择封面"))
        trigger.click.assert_awaited_once()

    async def test_cover_confirms_a_selected_thumbnail_without_a_visible_filename(self):
        page = Mock()
        file_input, upload_container, notice, selected = Mock(), Mock(), Mock(), Mock()
        file_input.set_input_files = AsyncMock()
        file_input.or_.return_value.first.wait_for = AsyncMock()
        file_input.count = AsyncMock(return_value=1)
        upload_container.locator.return_value.locator.return_value.evaluate_all = AsyncMock(return_value=[])
        selected.count = AsyncMock(return_value=1)
        selected.click = AsyncMock()
        selected.or_.return_value.or_.return_value.first.wait_for = AsyncMock()
        page.locator.side_effect = [file_input, upload_container]
        notice_text, selection_text = Mock(), Mock()
        notice_text.filter.return_value = notice
        selection_text.filter.return_value = selected
        page.get_by_text.side_effect = [notice_text, selection_text]
        article = WechatArticle(title="测试", content_file=Path("正文.txt"), account_file=Path("account.json"),
                                cover=Path("Snipaste.jpg"))
        with (
            patch("uploader.wechat_uploader.article.dismiss_wechat_cover_notice", new_callable=AsyncMock, return_value=False),
            patch("uploader.wechat_uploader.article.expect") as expect,
        ):
            expect.return_value.to_have_count = AsyncMock()
            await article.select_uploaded_cover(page)
        file_input.set_input_files.assert_awaited_once_with(str(article.cover))
        selected.click.assert_awaited_once()

    async def test_cover_library_prefers_the_visible_link_inside_the_cover_picker(self):
        page = Mock()
        cover = Mock(click=AsyncMock())
        local = Mock(count=AsyncMock(return_value=1), click=AsyncMock())
        cover.locator.return_value.filter.return_value = local
        cover_selector = Mock()
        cover_selector.filter.return_value.first = cover
        cover_selector.filter.return_value.evaluate_all = AsyncMock(return_value=[0])
        cover_selector.filter.return_value.nth.return_value = cover
        global_selector = Mock()
        page.locator.side_effect = [cover_selector, global_selector]
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock()
            await open_wechat_cover_library(page)
        expect.assert_called_once_with(local)
        cover.click.assert_awaited_once()
        local.click.assert_awaited_once()
        self.assertTrue(cover.locator.return_value.filter.call_args.kwargs["visible"])

    async def test_dismisses_only_the_editor_guide(self):
        page = Mock()
        dialog = page.locator.return_value.filter.return_value
        dialog.count = AsyncMock(return_value=1)
        close = dialog.first.locator.return_value.filter.return_value
        close.count = AsyncMock(return_value=1)
        close.click = AsyncMock()
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock()
            self.assertTrue(await dismiss_wechat_editor_guide(page))
        page.locator.assert_called_once_with(EDUCATION_DIALOG)
        close.click.assert_awaited_once()
        expect.return_value.to_have_count.assert_awaited_once_with(0, timeout=5000)


class WechatArticleValidationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.content = self.root / "article.txt"
        self.content.write_text("正文第一段，用来验证校验逻辑。", encoding="utf-8")

    def _article(self, **kwargs):
        options = dict(title="标题", content_file=self.content, account_file=self.root / "wechat_a.json")
        options.update(kwargs)
        return WechatArticle(**options)

    def test_validate_rejects_overlong_title_and_digest(self):
        with self.assertRaises(ValueError):
            self._article(title="字" * 65).validate_upload_args()
        with self.assertRaises(ValueError):
            self._article(digest="字" * 121).validate_upload_args()

    def test_validate_rejects_invalid_originality(self):
        with self.assertRaises(ValueError):
            self._article(originality="unknown").validate_upload_args()

    def test_validate_rejects_missing_account(self):
        with self.assertRaises(FileNotFoundError):
            self._article().validate_upload_args()


class WechatCliTests(unittest.TestCase):
    def test_wechat_commands_registered(self):
        parser = build_parser()
        args = parser.parse_args(["wechat", "login", "--account", "creator"])
        self.assertEqual(args.platform, "wechat")
        self.assertEqual(args.action, "login")

    def test_upload_article_flags(self):
        parser = build_parser()
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as handle:
            handle.write("正文")
            content_path = handle.name
        self.addCleanup(lambda: Path(content_path).unlink(missing_ok=True))
        args = parser.parse_args([
            "wechat", "upload-article", "--account", "creator",
            "--title", "标题", "--content-file", content_path,
            "--no-broadcast", "--prepare-only", "--originality", "original",
        ])
        self.assertTrue(args.no_broadcast)
        self.assertTrue(args.prepare_only)
        self.assertEqual(args.originality, "original")


if __name__ == "__main__":
    unittest.main()
