import sau_commands.arguments
import sau_commands.bilibili
import asyncio
import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import sau_cli
from uploader.bilibili_uploader import collection
from uploader.bilibili_uploader.article import (
    CREATOR_HOME, choose_image, read_article_cookies, submit_article, upload_article_cover, wait_for_article_editor,
)
from uploader.bilibili_uploader.session import PROFILE_LINK, check_biliup_browser_session


class BilibiliArticleTests(unittest.IsolatedAsyncioTestCase):
    async def test_article_editor_refreshes_once_when_only_the_outer_page_loaded(self):
        page = Mock(url="https://member.bilibili.com/platform/upload/text/new-edit", is_closed=Mock(return_value=False))
        outer = Mock(url=page.url)
        field = outer.locator.return_value
        field.is_visible = AsyncMock(return_value=False)
        iframe = Mock(url="https://member.bilibili.com/york/read-editor")
        iframe.locator.return_value.is_visible = AsyncMock(return_value=True)
        page.frames = [outer]
        page.context.pages = [page]

        async def reload(**kwargs):
            page.frames.append(iframe)

        page.reload = AsyncMock(side_effect=reload)
        self.assertIs(await wait_for_article_editor(page, reload_after=0), iframe)
        page.reload.assert_awaited_once_with(wait_until="domcontentloaded", timeout=12000)

    async def test_cover_upload_enables_the_custom_cover_switch_before_choosing_file(self):
        page, frame, cover = Mock(), Mock(), Path("cover.jpg")
        switch = Mock(wait_for=AsyncMock(), get_attribute=AsyncMock(return_value="false"), click=AsyncMock())
        upload = Mock(click=AsyncMock())
        settings = frame.locator.return_value.filter.return_value
        settings.locator.side_effect = [switch, upload, Mock()]
        local_upload = settings.get_by_text.return_value
        settings.wait_for = AsyncMock()
        crop_confirm = settings.get_by_role.return_value
        crop_confirm.click = AsyncMock()

        async def select_file(*args):
            switch.click.assert_awaited_once()
            upload.click.assert_awaited_once_with(timeout=10000)
            self.assertEqual(args, (page, local_upload, cover))

        module = "uploader.bilibili_uploader.article"
        with patch(f"{module}.expect") as expect, patch(f"{module}.choose_image", AsyncMock(side_effect=select_file)) as choose:
            expect.return_value.to_have_attribute = AsyncMock()
            expect.return_value.to_be_hidden = AsyncMock()
            await upload_article_cover(page, frame, cover)
        frame.locator.assert_any_call(".vui_popover:visible .select-method")
        settings.get_by_text.assert_called_once_with("本地上传", exact=True)
        choose.assert_awaited_once()
        settings.wait_for.assert_awaited_once_with(state="visible", timeout=15000)
        crop_confirm.click.assert_awaited_once_with(timeout=10000)

    async def test_account_check_uses_homepage_identity_without_editor(self):
        from contextlib import asynccontextmanager

        page = Mock(url="https://www.bilibili.com/", goto=AsyncMock(return_value=None))
        avatar = Mock(count=AsyncMock(return_value=1))
        avatar.first.evaluate = AsyncMock(return_value="https://space.bilibili.com/123456")
        avatar.or_.return_value.first.wait_for = AsyncMock()
        login = Mock(count=AsyncMock(return_value=1))
        locator = Mock()
        locator.filter.return_value = login
        page.locator.side_effect = lambda selector: avatar if "a.header-entry-mini[href]:visible" in selector else locator

        @asynccontextmanager
        async def open_page(cookies):
            yield page

        module = "uploader.bilibili_uploader.session"
        with patch(f"{module}.open_biliup_page", open_page), patch(
            f"{module}.read_biliup_cookies", return_value={"SESSDATA": "test", "DedeUserID": "123456"},
        ):
            self.assertTrue(await check_biliup_browser_session("account.json"))
            avatar.count.return_value = 0
            self.assertFalse(await check_biliup_browser_session("account.json"))
            page.goto.return_value = Mock(status=412)
            with self.assertRaisesRegex(RuntimeError, "首页返回 HTTP 412"):
                await check_biliup_browser_session("account.json")
        self.assertTrue(all(call.args[0] == "https://www.bilibili.com/" for call in page.goto.await_args_list))
        page.locator.assert_any_call(PROFILE_LINK)

    async def test_failed_task_reports_latest_html_after_browser_closes(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from utils.task_diagnostics import TaskBrowserDiagnostics

        frame = Mock(url="https://member.bilibili.com/platform/home?token=do-not-log")
        frame.evaluate = AsyncMock(return_value='<main><button>专栏投稿</button><span token="hide-me"></span></main>')
        page = Mock(frames=[frame], is_closed=Mock(return_value=False))
        diagnostics = TaskBrowserDiagnostics()
        diagnostics.track(page)
        await diagnostics.capture(page)
        page.is_closed.return_value = True
        output = StringIO()
        try:
            with redirect_stdout(output):
                await diagnostics.report()
        finally:
            await diagnostics.close()
        self.assertIn("失败页面 HTML 开始 · member.bilibili.com/platform/home", output.getvalue())
        self.assertIn("<button>专栏投稿</button>", output.getvalue())
        self.assertNotIn("do-not-log", output.getvalue())
        self.assertNotIn("hide-me", output.getvalue())

    async def test_article_editor_can_be_inside_the_creator_iframe(self):
        main = Mock(url=CREATOR_HOME)
        field = Mock(is_visible=AsyncMock(return_value=False))
        entry = Mock(inner_text=AsyncMock(return_value="投稿"))
        main.locator.side_effect = lambda selector: Mock(all=AsyncMock(return_value=[entry])) if selector.startswith("#nav_upload_btn") else field
        article_tab = Mock(inner_text=AsyncMock(return_value="专栏投稿"))
        main.get_by_text.side_effect = lambda label: Mock(
            filter=Mock(return_value=Mock(all=AsyncMock(return_value=[article_tab] if label.fullmatch("专栏投稿") else []))),
        )
        main.get_by_role.return_value.filter.return_value.all = AsyncMock(return_value=[])
        draft = Mock(url="https://member.bilibili.com/york/read-draft")
        draft.locator.return_value.is_visible = AsyncMock(return_value=False)
        new_article = Mock(inner_text=AsyncMock(return_value="新的创作"))
        draft.get_by_role.return_value.filter.return_value.all = AsyncMock(return_value=[new_article])
        iframe = Mock(url="https://member.bilibili.com/york/read-editor?mode=edit")
        iframe.locator.return_value.is_visible = AsyncMock(return_value=True)
        page = Mock(url=CREATOR_HOME, frames=[main], is_closed=Mock(return_value=False))
        page.context.pages = [page]

        async def navigate_to_upload(**kwargs):
            main.url = "https://member.bilibili.com/platform/upload/video/frame"

        async def open_drafts(**kwargs):
            main.url = "https://member.bilibili.com/platform/upload/text/new-article"
            page.frames.append(draft)

        async def open_editor(**kwargs):
            page.frames.remove(draft)
            page.frames.append(iframe)

        entry.click = AsyncMock(side_effect=navigate_to_upload)
        article_tab.click = AsyncMock(side_effect=open_drafts)
        new_article.click = AsyncMock(side_effect=open_editor)
        self.assertIs(await wait_for_article_editor(page), iframe)
        entry.click.assert_awaited_once()
        article_tab.click.assert_awaited_once()
        new_article.click.assert_awaited_once()
        draft.get_by_role.assert_called_once_with("button", name="新的创作", exact=True)
        self.assertEqual(iframe.locator.return_value.is_visible.await_count, 2)

    async def test_article_launches_bundled_chromium_in_container(self):
        from contextlib import asynccontextmanager

        page = Mock(url=CREATOR_HOME, goto=AsyncMock(return_value=None))
        context = Mock(add_cookies=AsyncMock(), new_page=AsyncMock(return_value=page))
        browser = Mock(new_context=AsyncMock(return_value=context), close=AsyncMock())
        launch = AsyncMock(return_value=browser)

        @asynccontextmanager
        async def playwright():
            yield Mock(chromium=Mock(launch=launch))

        module = "uploader.bilibili_uploader.article"
        with patch.dict(os.environ, {"SAU_WEB_CONTAINER": "1"}), patch("uploader.bilibili_uploader.session.LOCAL_CHROME_PATH", None), patch(
            "uploader.bilibili_uploader.session.async_playwright", playwright,
        ), patch(f"{module}.load_article"), patch(f"{module}.read_article_cookies", return_value=[]), patch(
            f"{module}.wait_for_article_editor", AsyncMock(return_value=Mock(page=page)),
        ), patch(
            f"{module}.fill_article", AsyncMock(),
        ), patch(f"{module}.confirm_article", AsyncMock()):
            await submit_article(Path("account.json"), title="测试文章", content_file=Path("article.txt"))
        launch.assert_awaited_once_with(channel="chromium", executable_path=None, headless=True)
        page.goto.assert_awaited_once_with(CREATOR_HOME, wait_until="domcontentloaded", timeout=35000)
        browser.close.assert_awaited_once()

    async def test_image_is_passed_to_file_chooser_from_editor(self):
        from contextlib import asynccontextmanager

        control = Mock(click=AsyncMock())
        file_chooser = Mock(set_files=AsyncMock())

        @asynccontextmanager
        async def open_chooser(*, timeout):
            self.assertEqual(timeout, 8000)
            yield SimpleNamespace(value=asyncio.sleep(0, result=file_chooser))

        page = Mock(expect_file_chooser=open_chooser)
        local = page.get_by_text.return_value.filter.return_value.first
        local.wait_for = AsyncMock()
        local.click = AsyncMock()
        await choose_image(page, control, Path("photo.png"), menu_frame=page)
        control.click.assert_awaited_once()
        local.click.assert_awaited_once()
        file_chooser.set_files.assert_awaited_once_with("photo.png")

    def test_article_browser_uses_existing_biliup_session(self):
        with tempfile.TemporaryDirectory() as directory:
            account = Path(directory) / "account.json"
            account.write_text(json.dumps({"cookie_info": {"cookies": [
                {"name": "SESSDATA", "value": "session"}, {"name": "bili_jct", "value": "csrf"},
            ]}}), encoding="utf-8")
            cookies = read_article_cookies(account)
        self.assertEqual({item["name"] for item in cookies}, {"SESSDATA", "bili_jct"})
        self.assertTrue(all(item["domain"] == ".bilibili.com" and item["secure"] for item in cookies))


class BilibiliCliTests(unittest.TestCase):
    def test_check_uses_saved_session_without_biliup_and_distinguishes_network_errors(self):
        import requests

        with tempfile.TemporaryDirectory() as directory:
            account = Path(directory) / "account.json"
            original = json.dumps({"cookie_info": {"cookies": [{"name": "SESSDATA", "value": "test-only"}]}})
            account.write_text(original, encoding="utf-8")
            with patch("sau_commands.bilibili.resolve_account_file", return_value=account), patch(
                "sau_commands.bilibili.run_biliup_command",
            ) as biliup, patch("uploader.bilibili_uploader.session.requests.get") as get, patch(
                "sau_commands.bilibili.check_biliup_browser_session", new=AsyncMock(return_value=True),
            ) as browser_check:
                get.side_effect = [
                    Mock(status_code=200, json=Mock(return_value={"code": 0, "data": {"isLogin": True}})),
                    Mock(status_code=200, json=Mock(return_value={"code": -101})),
                    requests.ConnectionError(),
                    Mock(status_code=412),
                ]
                self.assertTrue(asyncio.run(sau_commands.bilibili.check_bilibili_account("test")))
                self.assertFalse(asyncio.run(sau_commands.bilibili.check_bilibili_account("test")))
                with self.assertRaisesRegex(RuntimeError, "服务器网络"):
                    asyncio.run(sau_commands.bilibili.check_bilibili_account("test"))
                browser_check.assert_not_awaited()
                self.assertTrue(asyncio.run(sau_commands.bilibili.check_bilibili_account("test")))
                browser_check.assert_awaited_once_with(account)
                biliup.assert_not_called()
            self.assertEqual(account.read_text(encoding="utf-8"), original)

    def test_build_parser_accepts_bilibili_login(self):
        parser = sau_cli.build_parser()
        args = parser.parse_args(["bilibili", "login", "--account", "creator"])
        self.assertEqual(args.platform, "bilibili")
        self.assertEqual(args.action, "login")

    def test_build_parser_requires_tid_for_upload_video(self):
        parser = sau_cli.build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(
                [
                    "bilibili",
                    "upload-video",
                    "--account",
                    "creator",
                    "--file",
                    "demo.mp4",
                    "--title",
                    "hello",
                    "--desc",
                    "hello",
                ]
            )

    def test_dispatch_bilibili_check_prints_valid(self):
        args = Namespace(platform="bilibili", action="check", account="creator")
        with patch("sau_commands.bilibili.check_bilibili_account", new=AsyncMock(return_value=True)):
            code = asyncio.run(sau_cli.dispatch(args))
        self.assertEqual(code, 0)

    def test_login_bilibili_account_returns_friendly_message_without_terminal(self):
        with patch("sau_commands.bilibili.has_interactive_terminal", return_value=False):
            result = asyncio.run(sau_commands.bilibili.login_bilibili_account("creator"))
        self.assertFalse(result["success"])
        self.assertIn("local interactive terminal", result["message"].lower())
        self.assertIn("qrcode.png", result["message"].lower())

    @unittest.skipUnless(os.name == "posix", "requires a Unix terminal")
    def test_web_bilibili_login_publishes_qr_and_saves_the_session(self):
        from utils.login_qrcode import WEB_LOGIN_QR_ENV

        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            binary = folder / "biliup"
            png = b"\x89PNG\r\n\x1a\nIEND\xaeB\x60\x82"
            binary.write_text(f"""#!{sys.executable}
import os
import sys
import tty
from pathlib import Path
tty.setraw(0)
os.write(1, '选择一种登录方式\\r\\n  账号密码\\r\\n❯ 短信登录\\r\\n  扫码登录\\r\\n  浏览器登录\\r\\n  网页Cookie登录1\\r\\n  网页Cookie登录2\\r\\n'.encode())
keys = b''
while not keys.endswith(b'\\r'):
    keys += os.read(0, 10)
assert keys == b'\\x1b[B\\r', keys
Path('qrcode.png').write_bytes({png!r})
Path(sys.argv[2]).write_text('{{"cookie_info": {{}}}}')
""", encoding="utf-8")
            binary.chmod(0o700)
            qr = folder / "login-qrcode.png"
            account = folder / "bilibili_creator.json"
            with patch.dict(os.environ, {WEB_LOGIN_QR_ENV: str(qr)}), patch(
                "sau_commands.bilibili.resolve_account_file", return_value=account,
            ), patch("uploader.bilibili_uploader.web_login.ensure_biliup_binary", return_value=binary):
                result = asyncio.run(sau_commands.bilibili.login_bilibili_account("creator"))
            self.assertTrue(result["success"])
            self.assertEqual(qr.read_bytes(), png)
            self.assertEqual(account.read_text(), '{"cookie_info": {}}')

    def test_upload_bilibili_video_passes_thumbnail_to_biliup(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            account_file = Path(temp_dir) / "account.json"
            account_file.write_text("{}", encoding="utf-8")
            request = sau_commands.bilibili.BilibiliVideoUploadRequest("creator", Path("demo.mp4"), "hello", "hello", 249, ["test"], 0, Path("cover.png"))
            with patch("sau_commands.bilibili.resolve_account_file", return_value=account_file), patch("sau_commands.bilibili.run_biliup_command", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")) as run_biliup:
                asyncio.run(sau_commands.bilibili.upload_bilibili_video(request))
        self.assertIn("--cover", run_biliup.call_args.args[0])
        self.assertIn("cover.png", run_biliup.call_args.args[0])

    def test_bilibili_original_video_is_submitted_then_added_by_returned_id(self):
        with tempfile.TemporaryDirectory() as directory:
            account = Path(directory) / "account.json"
            account.touch()
            request = sau_commands.bilibili.BilibiliVideoUploadRequest(
                "creator", Path("demo.mp4"), "标题", "介绍", 249, [], 0,
                originality="yes", author_declaration="个人观点，仅供参考", collection="系列",
            )
            season_list = json.dumps([{"season": {"title": "系列"}, "sections": {"sections": [
                {"id": 7, "title": "预告"}, {"id": 8, "title": "正片"},
            ]}}], ensure_ascii=False)
            receipt = 'INFO ResponseData { code: 0, data: Some(Object {"aid": Number(123), "bvid": String("BV1xx411c7mD")}) }'
            with patch("sau_commands.bilibili.resolve_account_file", return_value=account), patch(
                "sau_commands.bilibili.run_biliup_command",
                return_value=SimpleNamespace(returncode=0, stdout=receipt, stderr=None),
            ) as upload, patch(
                "uploader.bilibili_uploader.collection.run_biliup_command",
                side_effect=[SimpleNamespace(returncode=0, stdout=season_list, stderr=None),
                             SimpleNamespace(returncode=0, stdout="", stderr=None)],
            ) as season, patch(
                "uploader.bilibili_uploader.collection.add_from_creator_archive", return_value=False,
            ):
                asyncio.run(sau_commands.bilibili.upload_bilibili_video(request))
            arguments = upload.call_args.args[0]
            self.assertEqual(arguments[arguments.index("--copyright") + 1], "1")
            self.assertEqual(json.loads(arguments[arguments.index("--extra-fields") + 1]), {"creation_statement": {"id": 4}})
            self.assertEqual(season.call_args_list[0].args[0][-3:], ["season", "list", "--json"])
            self.assertEqual(season.call_args_list[1].args[0][-5:], ["season", "add", "8", "--vid", "BV1xx411c7mD"])

    def test_bilibili_explicit_original_takes_precedence_over_saved_repost_declaration(self):
        from utils.video_platform_options import BILIBILI_REPOST, platform_defaults, publish_arguments

        options = {**platform_defaults("bilibili"), "originality": "yes", "author_declaration": BILIBILI_REPOST}
        self.assertIn("--author-declaration=none", publish_arguments("bilibili", options))
        with tempfile.TemporaryDirectory() as directory:
            account = Path(directory) / "account.json"
            account.touch()
            request = sau_commands.bilibili.BilibiliVideoUploadRequest(
                "creator", Path("demo.mp4"), "标题", "介绍", 249, [], 0,
                originality="yes", author_declaration=BILIBILI_REPOST, source="旧转载来源",
            )
            with patch("sau_commands.bilibili.resolve_account_file", return_value=account), patch(
                "sau_commands.bilibili.run_biliup_command",
                return_value=SimpleNamespace(returncode=0, stdout="", stderr=None),
            ) as upload:
                asyncio.run(sau_commands.bilibili.upload_bilibili_video(request))
            arguments = upload.call_args.args[0]
            self.assertEqual(arguments[arguments.index("--copyright") + 1], "1")
            self.assertNotIn("--source", arguments)

    def test_bilibili_non_original_ai_video_accepts_optional_source(self):
        with tempfile.TemporaryDirectory() as directory:
            account = Path(directory) / "account.json"
            account.touch()
            for source in (None, " https://example.com/video "):
                with self.subTest(source=source), patch(
                    "sau_commands.bilibili.resolve_account_file", return_value=account,
                ), patch(
                    "sau_commands.bilibili.run_biliup_command",
                    return_value=SimpleNamespace(returncode=0, stdout="", stderr=None),
                ) as upload:
                    request = sau_commands.bilibili.BilibiliVideoUploadRequest(
                        "creator", Path("demo.mp4"), "标题", "介绍", 249, [], 0,
                        originality="no", author_declaration="含AI生成内容", source=source,
                    )
                    asyncio.run(sau_commands.bilibili.upload_bilibili_video(request))
                    arguments = upload.call_args.args[0]
                    self.assertEqual(arguments[arguments.index("--copyright") + 1], "2")
                    self.assertEqual(json.loads(arguments[arguments.index("--extra-fields") + 1]),
                                     {"creation_statement": {"id": 1}})
                    if source:
                        self.assertEqual(arguments[arguments.index("--source") + 1], source.strip())
                    else:
                        self.assertNotIn("--source", arguments)

    def test_bilibili_can_add_a_video_before_the_public_archive_is_visible(self):
        with patch.object(collection, "read_biliup_cookies", return_value={"SESSDATA": "test", "bili_jct": "test"}), patch.object(
            collection.requests, "Session",
        ) as make_session:
            session = make_session.return_value.__enter__.return_value
            session.get.return_value.json.return_value = {"code": 0, "data": {
                "archive": {"aid": 123, "title": "新稿件"}, "videos": [{"cid": 45}],
            }}
            session.post.return_value.status_code = 200
            session.post.return_value.json.return_value = {"code": 0}
            self.assertTrue(collection.add_from_creator_archive(Path("account.json"), 8, 123))
            self.assertEqual(session.post.call_args.kwargs["json"]["sectionId"], 8)
            self.assertEqual(session.post.call_args.kwargs["json"]["episodes"][0]["cid"], 45)
