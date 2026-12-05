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
from uploader.bilibili_uploader.article import CREATIVE_API, UPLOAD_IMAGE_API, submit_article, upload_article_image


class BilibiliCliTests(unittest.TestCase):
    def test_article_image_uses_multipart_and_reports_412(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "封面.webp"
            image.write_bytes(b"image")

            def post(url, *, files, data, **kwargs):
                name, stream, mime = files["file_up"]
                self.assertEqual(url, UPLOAD_IMAGE_API)
                self.assertEqual((name, stream.read(), mime), (image.name, b"image", "image/webp"))
                self.assertEqual(data, {"csrf": "csrf", "biz": "new_dyn", "category": "daily"})
                return Mock(status_code=412)

            session = Mock(post=Mock(side_effect=post))
            with self.assertRaisesRegex(RuntimeError, "HTTP 412"):
                upload_article_image(session, image, "csrf")
            session.post.assert_called_once()

    def test_article_submission_keeps_inline_images_and_submits_saved_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            account = base / "account.json"
            account.write_text(json.dumps({"cookie_info": {"cookies": [
                {"name": "SESSDATA", "value": "session"}, {"name": "bili_jct", "value": "csrf"},
            ]}}), encoding="utf-8")
            body = base / "article.html"
            body.write_text('<p>正文开头</p><img src="photo.png" alt="配图"><p>正文结尾</p>', encoding="utf-8")
            cover = base / "photo.png"
            cover.write_bytes(b"image")
            with patch("uploader.bilibili_uploader.article.article_request", side_effect=[
                {"image_url": "http://i0.hdslb.com/photo.png"}, {"aid": 11}, {"view_url": "https://www.bilibili.com/read/cv12"},
            ]) as send:
                submit_article(account, title="测试标题", content_file=body, cover=cover, category=34)
            image, draft, publication = send.call_args_list
            self.assertEqual(image.args[1], UPLOAD_IMAGE_API)
            self.assertEqual(draft.args[1], CREATIVE_API + "draft/addupdate")
            self.assertEqual(draft.kwargs["content"], '<p>正文开头</p><img src="https://i0.hdslb.com/photo.png" alt="配图"><p>正文结尾</p>')
            self.assertEqual(draft.kwargs["banner_url"], "https://i0.hdslb.com/photo.png")
            self.assertEqual(publication.args[1], CREATIVE_API + "article/submit")
            self.assertEqual(publication.kwargs["aid"], 11)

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
