"""微信公众号 uploader 的纯逻辑与 CLI 注册验证（不依赖真实浏览器）。"""
import json
import tempfile
import unittest
from base64 import b64decode
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call, patch

from patchright.async_api import Error as BrowserError, TimeoutError as BrowserTimeoutError

from sau_cli import build_parser
from uploader.wechat_uploader.article import (
    COVER_PREVIEW, EDUCATION_DIALOG, WechatArticle, build_article_url, confirm_wechat_cover_preview,
    confirm_wechat_cover_upload_ready,
    dismiss_wechat_editor_guide, find_recent_wechat_publication, log_wechat_failure_html, open_wechat_cover_library,
    set_wechat_source_declaration,
    prepare_wechat_square_cover, wait_for_wechat_cover_upload, wait_for_wechat_publish_button,
    wechat_body_image_clipboard,
)
from uploader.wechat_uploader.constants import WECHAT_ARTICLE_PATH
from uploader.wechat_uploader.session import (
    read_wechat_identity, read_wechat_token, wechat_collection_url, wechat_is_login_url, wechat_token_from_url,
)


class WechatUrlTests(unittest.TestCase):
    def test_token_from_valid_home_url(self):
        url = "https://mp.weixin.qq.com/cgi-bin/home?t=home/index&token=123456789&lang=zh_CN"
        self.assertEqual(wechat_token_from_url(url), "123456789")

    def test_token_missing_or_malformed_returns_none(self):
        self.assertIsNone(wechat_token_from_url("https://mp.weixin.qq.com/cgi-bin/home?lang=zh_CN"))
        self.assertIsNone(wechat_token_from_url("https://mp.weixin.qq.com/cgi-bin/home?token=abc"))
        self.assertIsNone(wechat_token_from_url("https://mp.weixin.qq.com/cgi-bin/home?token=12345&token=45678"))
        self.assertIsNone(wechat_token_from_url("https://example.com/cgi-bin/home?token=12345"))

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
    async def test_token_waits_for_client_side_redirect_from_homepage(self):
        page = Mock(url="https://mp.weixin.qq.com/", goto=AsyncMock(return_value=None))

        def redirect(predicate, **_):
            self.assertFalse(predicate(page.url))
            page.url = "https://mp.weixin.qq.com/cgi-bin/home?token=123456789"
            self.assertTrue(predicate(page.url))

        page.wait_for_url = AsyncMock(side_effect=redirect)
        self.assertEqual(await read_wechat_token(page), "123456789")
        page.wait_for_url.assert_awaited_once()

    async def test_collection_url_reads_current_token_and_checks_identity(self):
        page = Mock(url="https://mp.weixin.qq.com/cgi-bin/home?token=123456789", goto=AsyncMock(return_value=None))
        context = Mock(new_page=AsyncMock(return_value=page))
        browser = Mock(new_context=AsyncMock(return_value=context), close=AsyncMock())
        with (
            patch("uploader.wechat_uploader.session.async_playwright") as launch,
            patch("uploader.wechat_uploader.session.load_wechat_identity", return_value={"nickname": "示例公众号"}),
            patch("uploader.wechat_uploader.session.read_wechat_identity", new_callable=AsyncMock) as identity,
        ):
            launch.return_value.__aenter__.return_value.chromium.launch = AsyncMock(return_value=browser)
            def verify_identity(_):
                page.url = "https://mp.weixin.qq.com/cgi-bin/home?token=987654321"
                return {"nickname": "示例公众号"}

            identity.side_effect = verify_identity
            self.assertEqual(
                await wechat_collection_url(Path("wechat_creator.json")),
                "https://mp.weixin.qq.com/cgi-bin/appmsgalbummgr?action=list&token=987654321&lang=zh_CN",
            )
            context.new_page.assert_awaited_once()
            page.goto.assert_awaited_once()
            identity.side_effect = None
            identity.return_value = {"nickname": "另一个公众号"}
            with self.assertRaisesRegex(RuntimeError, "与本地绑定不一致"):
                await wechat_collection_url(Path("wechat_creator.json"))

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


class WechatPublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_confirms_when_notification_is_already_checked(self):
        await self.check_publication_confirmation(broadcast=True)

    async def test_turns_off_notification_before_confirming(self):
        await self.check_publication_confirmation(broadcast=False)

    async def test_resumes_checking_success_after_scan_redirect(self):
        await self.check_publication_confirmation(broadcast=True, scan_redirect=True)

    async def test_exhausted_quota_skips_notifications_when_broadcast_requested(self):
        await self.check_publication_confirmation(broadcast=True, quota_exhausted=True)

    async def test_exhausted_quota_allows_publishing_when_notifications_are_off(self):
        await self.check_publication_confirmation(broadcast=False, quota_exhausted=True)

    async def test_notification_toggle_failure_still_publishes_when_unchecked(self):
        await self.check_publication_confirmation(broadcast=True, toggle_failed=True)

    async def test_scan_can_finish_from_published_record_without_success_toast(self):
        await self.check_publication_confirmation(broadcast=False, published_record=True)

    async def test_publication_lookup_ignores_older_articles_and_non_article_links(self):
        url = "https://mp.weixin.qq.com/s/current"

        def record(time, title, link):
            return {"publish_info": json.dumps({
                "sent_info": {"time": time}, "appmsgex": [{"title": title, "link": link}],
            })}

        records = [
            record(100, "文章 &amp; 标题", "https://mp.weixin.qq.com/s/old"),
            record(200, "别的文章", "https://mp.weixin.qq.com/s/other"),
            record(200, "文章 &amp; 标题", "https://mp.weixin.qq.com/cgi-bin/appmsg"),
            record(200, "文章 &amp; 标题", url),
        ]
        response = Mock(ok=True, dispose=AsyncMock(), json=AsyncMock(side_effect=[
            {"publish_page": json.dumps({"publish_list": records[:-1]})},
            {"publish_page": json.dumps({"publish_list": records})},
        ]))
        page = Mock(request=Mock(get=AsyncMock(return_value=response)))
        self.assertIsNone(await find_recent_wechat_publication(page, "123456", "文章 & 标题", 190))
        self.assertEqual(await find_recent_wechat_publication(page, "123456", "文章 & 标题", 190), url)
        self.assertEqual(response.dispose.await_count, 2)

    async def check_publication_confirmation(self, broadcast, scan_redirect=False, quota_exhausted=False,
                                             toggle_failed=False, published_record=False):
        page = Mock()
        dialogs, modal, footer, field_errors = (Mock() for _ in range(4))
        page.locator.side_effect = [dialogs, footer, modal, field_errors]
        modal.filter.return_value.count = AsyncMock(return_value=1)
        dialog = modal.filter.return_value
        footer_in_dialog, switch = Mock(), Mock()
        dialog.locator.side_effect = [footer_in_dialog, switch]
        qr_hint, success = Mock(), Mock()
        page.get_by_text.side_effect = [qr_hint, success]
        qr_hint.filter.return_value.count = AsyncMock(return_value=0)
        success.filter.return_value.count = AsyncMock(side_effect=[0, 1])
        if scan_redirect:
            qr_hint.filter.return_value.count.side_effect = [0, 1, 0]
            success.filter.return_value.count.side_effect = [
                0, 0, BrowserError("Locator.count: Execution context was destroyed, most likely because of a navigation."),
                0, 1,
            ]
        if published_record:
            qr_hint.filter.return_value.count.side_effect = [0, 1, 0]
            success.filter.return_value.count.side_effect = None
            success.filter.return_value.count.return_value = 0

        button = footer_in_dialog.get_by_role.return_value
        button.click = AsyncMock()
        checkbox = Mock(
            is_checked=AsyncMock(return_value=not (quota_exhausted or toggle_failed)),
            is_enabled=AsyncMock(return_value=not quota_exhausted),
        )
        switch_box = Mock(click=AsyncMock())
        switch.locator.side_effect = [checkbox, switch_box]
        uploader = WechatArticle.__new__(WechatArticle)
        uploader.originality = "none"
        uploader.broadcast = broadcast
        uploader.qr_timeout = 30
        uploader.title = "示例文章"

        output = StringIO()
        public_url = "https://mp.weixin.qq.com/s/current"
        with patch("uploader.wechat_uploader.article.expect") as expect, patch(
            "uploader.wechat_uploader.article.find_recent_wechat_publication", AsyncMock(return_value=public_url),
        ) as lookup, redirect_stdout(output):
            check_state = expect.return_value.to_be_checked = AsyncMock()
            if toggle_failed:
                check_state.side_effect = AssertionError("checkbox stayed unchecked")
            result = {}
            await uploader.confirm_publication(page, result, Mock(), Mock(), token="123456" if published_record else "")
            if published_record:
                self.assertEqual(result["public_url"], public_url)
                lookup.assert_awaited_once()
            self.assertEqual(result["broadcast"], broadcast and not (quota_exhausted or toggle_failed))
            if broadcast and (quota_exhausted or toggle_failed):
                self.assertIn("已跳过通知", output.getvalue())
            if (broadcast or quota_exhausted) and not toggle_failed:
                expect.assert_not_called()
                switch_box.click.assert_not_awaited()
            else:
                expect.assert_called_once_with(checkbox)
                check_state.assert_awaited_once_with(checked=broadcast, timeout=5000)
                switch_box.click.assert_awaited_once()

        modal.filter.assert_called_once_with(has=footer)
        footer_in_dialog.get_by_role.assert_called_once_with("button", name="发表", exact=True)
        button.click.assert_awaited_once()


class WechatEditorGuideTests(unittest.IsolatedAsyncioTestCase):
    async def test_failure_html_appears_in_the_log_without_session_token(self):
        html = '<div><a href="/cgi-bin/test?token=secret-token&amp;lang=zh_CN">确认</a>' + "x" * 9000 + "</div>"
        page = Mock(evaluate=AsyncMock(return_value={"html": html, "section": "当前弹窗"}))
        output = StringIO()
        with redirect_stdout(output):
            await log_wechat_failure_html(page)
        log = output.getvalue()
        self.assertIn("失败页面 HTML 开始 · 当前弹窗", log)
        self.assertIn("失败页面 HTML 结束", log)
        self.assertIn("lang=zh_CN", log)
        self.assertIn("确认", log)
        self.assertNotIn("secret-token", log)
        self.assertLessEqual(max(map(len, log.splitlines())), 3000)

    async def test_source_declaration_selects_exact_option_in_the_editor(self):
        page = Mock()
        select = page.locator.return_value.filter.return_value
        select.count = AsyncMock(return_value=1)
        select.select_option = AsyncMock()
        await set_wechat_source_declaration(page, "个人观点，仅供参考")
        select.select_option.assert_awaited_once_with(label="个人观点，仅供参考", timeout=5000)

    async def test_source_declaration_reports_missing_radio_and_visible_controls(self):
        page = Mock()
        selectors = page.locator.return_value.filter.return_value
        selectors.count = AsyncMock(side_effect=[0, 1])
        selectors.all_text_contents = AsyncMock(return_value=["创作来源", "原创声明"])
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock(side_effect=AssertionError("单选项不可见"))
            with self.assertRaisesRegex(RuntimeError, "查找声明类型单选项.*创作来源、原创声明"):
                await set_wechat_source_declaration(page, "个人观点，仅供参考")

    async def test_source_declaration_opens_checkbox_dialog_checks_exact_radio_and_confirms(self):
        page = Mock()
        dialog = Mock(
            count=AsyncMock(return_value=0),
            wait_for=AsyncMock(side_effect=[BrowserTimeoutError("复选框只启用声明"), None]),
        )
        option = Mock(click=AsyncMock())
        radio = Mock(is_checked=AsyncMock(return_value=False))
        option.locator.return_value = radio
        confirm = Mock(click=AsyncMock())
        dialog.locator.side_effect = [Mock(**{"filter.return_value": option}), Mock(**{"get_by_role.return_value": confirm})]
        checkbox = Mock(count=AsyncMock(return_value=1), is_checked=AsyncMock(return_value=False), press=AsyncMock())
        edit = Mock(click=AsyncMock())
        content = Mock()
        page.locator.side_effect = {
            ".weui-desktop-dialog:visible": Mock(**{"filter.return_value": dialog}),
            "form.claim-source_dialog_panel": Mock(),
            "select:visible": Mock(**{"filter.return_value.count": AsyncMock(return_value=0)}),
            "option": Mock(),
            'label.claim_source_label_wrapper input.js_claim_source[name="claim_source"]': checkbox,
            "label.claim_source_label_wrapper .js_claim_source_desc": Mock(**{"filter.return_value": edit}),
            ".weui-desktop-form__check-content": content,
        }.__getitem__
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock()
            expect.return_value.to_be_checked = AsyncMock()
            expect.return_value.to_be_enabled = AsyncMock()
            await set_wechat_source_declaration(page, "个人观点，仅供参考")
        self.assertIsNotNone(content.filter.call_args.kwargs["has_text"].fullmatch("个人观点，仅供参考"))
        expect.return_value.to_be_enabled.assert_awaited_once()
        checkbox.press.assert_awaited_once_with("Space", timeout=5000)
        edit.click.assert_awaited_once_with(timeout=5000)
        option.click.assert_awaited_once()
        self.assertEqual(expect.return_value.to_be_checked.await_count, 2)
        confirm.click.assert_awaited_once()
        dialog.wait_for.assert_awaited_with(state="hidden", timeout=8000)

    async def test_cover_upload_keeps_waiting_after_first_poll_times_out(self):
        library = Mock()
        library.get_by_text.return_value.filter.return_value.count = AsyncMock(return_value=0)
        ready = Mock()
        ready.first.wait_for = AsyncMock(side_effect=[BrowserTimeoutError("仍在上传"), None])
        with patch("uploader.wechat_uploader.article.asyncio.sleep", new_callable=AsyncMock):
            await wait_for_wechat_cover_upload(library, ready)
        self.assertEqual(ready.first.wait_for.await_count, 2)

    async def test_publish_uses_the_actionable_editor_button_and_checks_for_overlays(self):
        page = Mock(evaluate=AsyncMock())
        page.locator.return_value.filter.return_value.count = AsyncMock(return_value=0)
        buttons = page.get_by_role.return_value.or_.return_value.and_.return_value.filter.return_value
        buttons.evaluate_all = AsyncMock(return_value=["可用", "不可用"])
        candidate = buttons.nth.return_value
        candidate.evaluate = AsyncMock(return_value={"clipped": False, "top": 400, "bottom": 432, "viewportHeight": 900})
        candidate.click = AsyncMock()
        self.assertEqual(await wait_for_wechat_publish_button(page), (candidate, None, False))
        buttons.nth.assert_called_once_with(0)
        self.assertIn("scrollIntoView", candidate.evaluate.await_args.args[0])
        self.assertEqual(candidate.evaluate.await_args.args[1], "center")
        candidate.click.assert_awaited_once_with(trial=True, timeout=3000)

    async def test_publish_uses_a_hit_tested_point_when_button_center_is_covered(self):
        page = Mock(evaluate=AsyncMock())
        page.locator.return_value.filter.return_value.count = AsyncMock(return_value=0)
        buttons = page.get_by_role.return_value.or_.return_value.and_.return_value.filter.return_value
        buttons.evaluate_all = AsyncMock(return_value=["可用"])
        position = {"x": 15, "y": 20}
        candidate = buttons.nth.return_value
        candidate.evaluate = AsyncMock(side_effect=[
            {"clipped": False, "top": 400, "bottom": 432, "viewportHeight": 900},
            {"point": position, "blocker": "div.guide"},
        ])
        candidate.click = AsyncMock(side_effect=[BrowserTimeoutError("intercepts pointer events"), None])
        with patch("uploader.wechat_uploader.article.dismiss_wechat_editor_guide", new_callable=AsyncMock, return_value=False):
            self.assertEqual(await wait_for_wechat_publish_button(page), (candidate, position, False))
        candidate.click.assert_awaited_with(trial=True, position=position, timeout=1800)

    async def test_publish_reports_the_actual_intercepting_element(self):
        page = Mock(evaluate=AsyncMock())
        page.locator.return_value.filter.return_value.count = AsyncMock(return_value=0)
        buttons = page.get_by_role.return_value.or_.return_value.and_.return_value.filter.return_value
        buttons.evaluate_all = AsyncMock(return_value=["可用"])
        candidate = buttons.nth.return_value
        candidate.evaluate = AsyncMock(side_effect=[
            {"clipped": False, "top": 400, "bottom": 432, "viewportHeight": 900},
            {"point": None, "blocker": "div.cover-mask"},
        ])
        candidate.click = AsyncMock(side_effect=BrowserTimeoutError("intercepts pointer events"))
        page.locator.return_value.all_text_contents = AsyncMock(return_value=[])
        with self.assertRaisesRegex(RuntimeError, "拦截元素：div.cover-mask"):
            await wait_for_wechat_publish_button(page, timeout=0)

    async def test_publish_can_use_keyboard_when_the_native_button_is_visible_and_focused(self):
        page = Mock(evaluate=AsyncMock())
        buttons = page.locator.return_value.filter.return_value
        buttons.count = AsyncMock(return_value=1)
        buttons.evaluate_all = AsyncMock(return_value=["可用"])
        candidate = buttons.nth.return_value
        candidate.evaluate = AsyncMock(side_effect=[
            {"clipped": False, "top": 670, "bottom": 704, "viewportHeight": 720},
            {"point": {"x": 20, "y": 15}, "blocker": "", "keyboardReady": True},
            True,
        ])
        candidate.click = AsyncMock(side_effect=BrowserTimeoutError("鼠标点击检查超时"))
        candidate.press = AsyncMock()
        with patch("uploader.wechat_uploader.article.dismiss_wechat_editor_guide", new_callable=AsyncMock, return_value=False):
            self.assertEqual(await wait_for_wechat_publish_button(page), (candidate, None, True))
        self.assertIn("node.focus", candidate.evaluate.await_args.args[0])
        candidate.press.assert_not_awaited()

    async def test_publish_retries_bottom_alignment_if_center_is_clipped(self):
        page = Mock(evaluate=AsyncMock())
        page.locator.return_value.filter.return_value.count = AsyncMock(return_value=0)
        buttons = page.get_by_role.return_value.or_.return_value.and_.return_value.filter.return_value
        buttons.evaluate_all = AsyncMock(return_value=["可用"])
        candidate = buttons.nth.return_value
        candidate.evaluate = AsyncMock(side_effect=[
            {"clipped": True, "top": 890, "bottom": 922, "viewportHeight": 900},
            {"point": None, "blocker": ""},
            {"clipped": False, "top": 860, "bottom": 892, "viewportHeight": 900},
        ])
        candidate.click = AsyncMock(side_effect=[BrowserTimeoutError("outside of the viewport"), None])
        with (
            patch("uploader.wechat_uploader.article.dismiss_wechat_editor_guide", new_callable=AsyncMock, return_value=False),
            patch("uploader.wechat_uploader.article.asyncio.sleep", new_callable=AsyncMock),
        ):
            self.assertEqual(await wait_for_wechat_publish_button(page), (candidate, None, False))
        scrolls = [call.args[1] for call in candidate.evaluate.await_args_list if len(call.args) > 1]
        self.assertEqual(scrolls, ["center", "end"])

    async def test_disabled_publish_reports_the_platform_validation_message(self):
        page = Mock(evaluate=AsyncMock())
        page.locator.return_value.filter.return_value.count = AsyncMock(return_value=0)
        buttons = page.get_by_role.return_value.or_.return_value.and_.return_value.filter.return_value
        buttons.evaluate_all = AsyncMock(return_value=["不可用"])
        page.locator.return_value.all_text_contents = AsyncMock(return_value=["请补充摘要", " 请补充摘要 "])
        with self.assertRaisesRegex(RuntimeError, r"按钮均不可用。页面提示：请补充摘要$"):
            await wait_for_wechat_publish_button(page, timeout=0)
        buttons.nth.assert_not_called()

    async def test_cover_preview_waits_for_new_image_after_crop_confirmation(self):
        page = Mock()
        dialogs = page.locator.return_value
        crop = dialogs.filter.return_value.or_.return_value
        crop.count = AsyncMock(side_effect=[0, 1, 0])
        footer = crop.locator.return_value
        confirm = footer.get_by_role.return_value.filter.return_value
        confirm.count = AsyncMock(return_value=1)
        confirm.is_enabled = AsyncMock(return_value=True)
        confirm.inner_text = AsyncMock(return_value="确认")
        confirm.click = AsyncMock()
        preview = Mock(evaluate_all=AsyncMock(side_effect=[["placeholder.svg"], ["https://example.com/cover.jpg"]]))
        with (
            patch("uploader.wechat_uploader.article.asyncio.sleep", new_callable=AsyncMock),
            patch("uploader.wechat_uploader.article.prepare_wechat_square_cover", new_callable=AsyncMock) as prepare_square,
        ):
            await confirm_wechat_cover_preview(page, preview, {"placeholder.svg"})
        prepare_square.assert_awaited_once_with(page, crop)
        crop.locator.assert_called_once_with(".weui-desktop-dialog__ft")
        self.assertIsNotNone(footer.get_by_role.call_args.kwargs["name"].fullmatch("确认"))
        self.assertIsNone(footer.get_by_role.call_args.kwargs["name"].fullmatch("下一步"))
        confirm.click.assert_awaited_once()
        self.assertEqual(preview.evaluate_all.await_count, 2)
        preview.evaluate_all.assert_awaited_with(COVER_PREVIEW)

    async def test_square_cover_switches_to_forward_card_and_moves_crop(self):
        page = Mock(wait_for_function=AsyncMock())
        page.mouse = Mock(move=AsyncMock(), down=AsyncMock(), up=AsyncMock())
        dialog = Mock()
        square = dialog.locator.return_value.filter.return_value
        square.count = AsyncMock(return_value=1)
        active = Mock(count=AsyncMock(return_value=0))
        card = Mock(click=AsyncMock())
        square.locator.side_effect = [active, card]
        square.evaluate = AsyncMock(return_value={"x": 300, "y": 180, "dx": 2, "dy": 0})
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock()
            expect.return_value.to_be_visible = AsyncMock()
            await prepare_wechat_square_cover(page, dialog)
        card.click.assert_awaited_once()
        page.wait_for_function.assert_awaited_once()
        page.mouse.down.assert_awaited_once()
        page.mouse.move.assert_awaited_with(302, 180, steps=4)
        page.mouse.up.assert_awaited_once()

    async def test_cover_library_selects_existing_file_by_name(self):
        page = Mock()
        library = page.locator.return_value.filter.return_value
        library.wait_for = AsyncMock()
        cards = library.locator.return_value
        named = cards.filter.return_value
        named.first.wait_for = AsyncMock()
        named.count = AsyncMock(return_value=3)
        named.and_.return_value.count = AsyncMock(return_value=0)
        cards.and_.return_value.evaluate_all = AsyncMock(return_value=[["Snipaste_261204_173635.jpg", "thumbnail"]])
        thumb = named.first.locator.return_value
        thumb.click = AsyncMock()
        next_step = cards.get_by_role.return_value
        next_step.click = AsyncMock()
        article = Mock(cover=Path("Snipaste_261204_173635.jpg"), upload_cover_to_library=AsyncMock())
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock()
            await WechatArticle.select_uploaded_cover(article, page)
        thumb.click.assert_awaited_once()
        cards.get_by_role.assert_called_once_with("button", name="下一步", exact=True)
        next_step.click.assert_awaited_once()
        article.upload_cover_to_library.assert_not_awaited()

    async def test_cover_library_advances_when_upload_has_already_selected_the_card(self):
        page = Mock()
        library = page.locator.return_value.filter.return_value
        library.wait_for = AsyncMock()
        cards = Mock()
        footer = Mock()
        file_input = Mock(count=AsyncMock(return_value=1), set_input_files=AsyncMock())
        library.locator.side_effect = [cards, file_input, footer, Mock(count=AsyncMock(return_value=0))]
        library.get_by_text.return_value.filter.return_value.count = AsyncMock(return_value=0)
        named = cards.filter.return_value
        named.first.wait_for = AsyncMock(side_effect=BrowserTimeoutError("没有同名封面"))
        named.or_.return_value.first.wait_for = AsyncMock()
        named.count = AsyncMock(return_value=1)
        selected = cards.and_.return_value
        selected.count = AsyncMock(return_value=0)
        selected.evaluate_all = AsyncMock(return_value=[["封面.jpg", "thumbnail"]])
        named.and_.return_value.count = AsyncMock(return_value=1)
        footer.get_by_role.return_value.click = AsyncMock()
        footer.get_by_role.return_value.is_enabled = AsyncMock(return_value=True)
        article = WechatArticle(title="标题", content_file=Path("正文.txt"), account_file=Path("account.json"),
                                cover=Path("封面.jpg"))
        with (
            patch("uploader.wechat_uploader.article.expect") as expect,
            patch("uploader.wechat_uploader.article.asyncio.sleep", new_callable=AsyncMock),
        ):
            expect.return_value.to_have_count = AsyncMock()
            await article.select_uploaded_cover(page)
        file_input.set_input_files.assert_awaited_once_with(str(article.cover))
        named.first.locator.assert_not_called()
        footer.get_by_role.return_value.click.assert_awaited_once()

    async def test_cover_upload_readiness_waits_for_three_stable_checks(self):
        library = Mock()
        progress = library.get_by_text.return_value.filter.return_value
        progress.count = AsyncMock(side_effect=[1, 0, 0, 0, 0])
        library.locator.return_value.count = AsyncMock(return_value=0)
        selected = [["封面.jpg", "background-image: url(cover.jpg)"]]
        cards = Mock(evaluate_all=AsyncMock(return_value=selected))
        next_step = Mock(is_enabled=AsyncMock(side_effect=[False, True, True, True]))
        with patch("uploader.wechat_uploader.article.asyncio.sleep", new_callable=AsyncMock):
            self.assertEqual(await confirm_wechat_cover_upload_ready(library, cards, next_step, "selection"), selected)
        self.assertEqual(cards.evaluate_all.await_count, 5)

    async def test_cover_library_retries_next_when_same_selection_is_still_visible(self):
        page = Mock()
        library = page.locator.return_value.filter.return_value
        library.is_visible = AsyncMock(return_value=True)
        library.wait_for = AsyncMock(side_effect=[BrowserTimeoutError("仍在选择图片"), None])
        cards, footer, mask = Mock(), Mock(), Mock(count=AsyncMock(return_value=1))
        library.locator.side_effect = [cards, footer, mask]
        named = cards.filter.return_value
        named.first.wait_for = AsyncMock()
        named.count = AsyncMock(return_value=1)
        named.and_.return_value.count = AsyncMock(return_value=1)
        cards.and_.return_value.evaluate_all = AsyncMock(return_value=[["封面.jpg", "thumbnail"]])
        next_step = footer.get_by_role.return_value
        next_step.click = AsyncMock()
        article = Mock(cover=Path("封面.jpg"), upload_cover_to_library=AsyncMock())
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock()
            await WechatArticle.select_uploaded_cover(article, page)
        self.assertEqual(next_step.click.await_count, 2)
        article.upload_cover_to_library.assert_not_awaited()

    async def test_cover_library_prefers_the_visible_link_inside_the_cover_picker(self):
        page = Mock()
        cover = Mock(click=AsyncMock())
        local = Mock(count=AsyncMock(return_value=1), click=AsyncMock())
        cover.locator.return_value.filter.return_value = local
        trigger = cover.get_by_text.return_value.filter.return_value
        trigger.count = AsyncMock(return_value=1)
        trigger.click = AsyncMock()
        with patch("uploader.wechat_uploader.article.expect") as expect:
            expect.return_value.to_have_count = AsyncMock()
            await open_wechat_cover_library(page, cover)
        expect.assert_called_once_with(local)
        trigger.click.assert_awaited_once()
        self.assertIsNotNone(cover.get_by_text.call_args.args[0].fullmatch("拖拽或选择封面"))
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


class WechatBodyImageTests(unittest.IsolatedAsyncioTestCase):
    async def test_jpeg_and_webp_are_pasted_at_the_marker_and_checked(self):
        from cv2 import imencode
        from numpy import zeros

        uploader = WechatArticle.__new__(WechatArticle)
        with tempfile.TemporaryDirectory() as directory:
            for suffix in (".jpg", ".webp"):
                with self.subTest(suffix=suffix):
                    image = Path(directory) / f"正文图{suffix}"
                    ok, data = imencode(suffix, zeros((4, 6, 3), dtype="uint8"))
                    self.assertTrue(ok)
                    image.write_bytes(data.tobytes())

                    page = Mock(evaluate=AsyncMock())
                    body = Mock(press=AsyncMock(), evaluate=AsyncMock())
                    images = body.locator.return_value
                    images.count = AsyncMock(return_value=2)
                    with patch("uploader.wechat_uploader.article.expect") as expect:
                        check = expect.return_value
                        check.to_contain_text = AsyncMock()
                        check.not_to_contain_text = AsyncMock()
                        check.to_have_count = AsyncMock()
                        await uploader.insert_body_image(page, body, "IMAGE_MARKER", image)

                    self.assertTrue(b64decode(page.evaluate.await_args.args[1]).startswith(b"\x89PNG\r\n\x1a\n"))
                    self.assertEqual(body.evaluate.await_args.args[1], "IMAGE_MARKER")
                    self.assertEqual(body.press.await_args_list, [call("Backspace"), call("ControlOrMeta+V")])
                    check.to_have_count.assert_awaited_once_with(3, timeout=30000)
                    check.not_to_contain_text.assert_awaited_once_with("IMAGE_MARKER")

    def test_gif_clipboard_preserves_original_file(self):
        raw = b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "正文图.gif"
            image.write_bytes(raw)
            mime, payload = wechat_body_image_clipboard(image)
        self.assertEqual(mime, "image/gif")
        self.assertEqual(b64decode(payload), raw)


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
        self.assertEqual(args.source_declaration, "个人观点，仅供参考")


if __name__ == "__main__":
    unittest.main()
