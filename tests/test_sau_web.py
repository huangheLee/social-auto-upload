import asyncio
from collections import deque
import io
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

try:
    from flask import Flask
except ModuleNotFoundError:
    Flask = None

if Flask is not None:
    from sau_backend import app
    from sau_cli import dispatch
    from sau_web import QR_LOGIN_PLATFORMS
    from utils.login_qrcode import WEB_LOGIN_QR_ENV
    from sau_web import command_args, command_catalog, jobs, login_qrcode_path


@unittest.skipUnless(Flask, "requires the web extra")
class WebWorkspaceTests(unittest.TestCase):
    headers = {"X-SAU-Web": "1"}

    def setUp(self):
        self.client = app.test_client()

    def test_catalog_uses_cli_commands(self):
        _, commands = command_catalog()
        catalog = self.client.get("/web/catalog").get_json()
        self.assertEqual(
            {item["key"]: {action["key"] for action in item["actions"]} for item in catalog},
            {platform: set(actions.choices) for platform, actions in commands.items()},
        )

    def test_multi_image_command_keeps_order_and_literal_title(self):
        parser, commands = command_catalog()
        with TemporaryDirectory() as path, app.test_request_context(
            method="POST", data={
                "account": "工作账号", "title": "--headless", "confirmed": "1",
                "images": [(io.BytesIO(b"a"), "a.jpg"), (io.BytesIO(b"b"), "b.jpg")],
            },
        ):
            command = commands["kuaishou"].choices["upload-note"]
            args = parser.parse_args(command_args("kuaishou", "upload-note", command, Path(path)))
            self.assertEqual(args.title, "--headless")
            self.assertEqual([image.name for image in args.images], ["a.jpg", "b.jpg"])

    def test_render_and_download_with_relative_attachments(self):
        response = self.client.post("/web/jobs", headers=self.headers, data={
            "platform": "article", "action": "render",
            "content_file": (io.BytesIO(b'<p>article</p><img src="img/a.png">'), "article.html"),
            "attachments": (io.BytesIO(b"a"), "img/a.png"),
        })
        self.assertEqual(response.status_code, 202)
        self.assertIn("服务器已接收任务", response.get_json()["log"])
        job_url = "/web/jobs/" + response.get_json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = self.client.get(job_url).get_json()
            if job["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(job["state"], "finished", job["log"])
        self.assertIn("CLI 已启动", job["log"])
        self.assertEqual(job["artifacts"], ["article.zip"])
        with self.client.get(job_url + "/files/article.zip") as download:
            with ZipFile(io.BytesIO(download.data)) as archive:
                self.assertIn(b'img/a.png', archive.read("sau-rendered.html"))
                self.assertEqual(archive.read("img/a.png"), b"a")

    def test_legacy_migration_uses_platform_and_preserves_existing_session(self):
        with TemporaryDirectory() as path:
            base = Path(path)
            (base / "db").mkdir()
            (base / "cookiesFile").mkdir()
            state = '{"cookies": [], "origins": []}'
            (base / "cookiesFile" / "legacy.json").write_text(state)
            with sqlite3.connect(base / "db" / "database.db") as connection:
                connection.execute("CREATE TABLE user_info (id, type, userName, filePath)")
                connection.execute("INSERT INTO user_info VALUES (1, 3, '别名', 'legacy.json')")
            data = {"id": 1, "account": "别名"}
            with patch("sau_web.BASE_DIR", base):
                url = "/web/legacy/accounts/douyin"
                self.assertEqual(self.client.post(url, json=data, headers=self.headers).status_code, 201)
                self.assertEqual(self.client.post(url, json=data, headers=self.headers).status_code, 409)
                self.assertEqual(self.client.get("/web/accounts/douyin").get_json(), ["别名"])
                self.assertEqual((base / "cookiesFile" / "legacy.json").read_text(), state)

    def test_jobs_require_local_origin_and_explicit_mutation_header(self):
        self.assertEqual(self.client.get("/web/catalog", headers={"Origin": "https://example.com"}).status_code, 403)
        self.assertEqual(self.client.post("/web/jobs", data={"platform": "article", "action": "themes"}).status_code, 403)

    def test_local_reverse_proxy_can_forward_public_domain(self):
        origin = "https://video.zijing.org.cn"
        for host in ("video.zijing.org.cn", "127.0.0.1:5409"):
            response = self.client.get("/web/catalog", headers={"Host": host, "Origin": origin})
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(
            "/web/catalog", headers={"Host": "video.zijing.org.cn", "Origin": "https://example.com"},
        ).status_code, 403)

        self.assertEqual(self.client.get(
            "/web/catalog", headers={"Host": "video.zijing.org.cn"},
            environ_overrides={"REMOTE_ADDR": "203.0.113.5"},
        ).status_code, 403)

    def test_platform_login_publishes_and_refreshes_job_qr(self):
        async def simulate_login(platform, setup_name):
            temp = TemporaryDirectory()
            with temp as directory:
                job = {"temp": temp, "state": "running",
                       "platform": platform, "action": "login", "code": None, "log": deque()}
                source = Path(directory) / "source.png"
                target = login_qrcode_path(job)
                url = "/web/jobs/test-login-qr"

                async def setup(*_args, qrcode_callback, **_kwargs):
                    versions = []
                    for index, image in enumerate((b"first image", b"\xff\xd8\xffrefreshed image"), 1):
                        source.write_bytes(image)
                        qrcode_callback({"image_path": source})
                        os.utime(target, (index, index))
                        versions.append(self.client.get(url).get_json()["qr_version"])
                        with self.client.get(url + "/login-qrcode") as response:
                            self.assertEqual(response.data, image)
                            self.assertEqual(response.mimetype, "image/png" if index == 1 else "image/jpeg")
                            self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertNotEqual(*versions)
                    return {"success": True, "account_file": "test.json"}

                with patch.dict(jobs, {"test-login-qr": job}), patch.dict(
                    os.environ, {WEB_LOGIN_QR_ENV: str(target)},
                ), patch(f"sau_commands.{platform}.{setup_name}", side_effect=setup):
                    parser, _ = command_catalog()
                    args = parser.parse_args([platform, "login", "--account", "test", "--headless"])
                    self.assertEqual(await dispatch(args), 0)
                    job["state"] = "finished"
                    self.assertEqual(self.client.get(url + "/login-qrcode").status_code, 404)

        setups = {
            "alipay": "alipay_setup", "baijiahao": "baijiahao_setup", "douyin": "douyin_setup",
            "hupu": "hupu_setup", "kuaishou": "ks_setup", "tencent": "tencent_setup",
            "weibo": "weibo_setup", "xiaohongshu": "xiaohongshu_setup",
        }
        self.assertEqual(set(setups), QR_LOGIN_PLATFORMS)
        for platform, setup_name in setups.items():
            with self.subTest(platform=platform):
                asyncio.run(simulate_login(platform, setup_name))

    def test_legacy_login_streams_refreshed_qr_and_registers_saved_session(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "db").mkdir()
            with sqlite3.connect(base / "db" / "database.db") as connection:
                connection.execute("CREATE TABLE user_info (type, filePath, userName, status)")

            async def handler(path, *, qrcode_callback, headless):
                self.assertTrue(headless)
                qrcode_callback({"image_data_url": "data:image/png;base64,first"})
                qrcode_callback({"image_data_url": "data:image/png;base64,second"})
                Path(path).write_text('{"cookies": [], "origins": []}')
                return {"success": True}

            with patch("sau_backend.BASE_DIR", base), patch("sau_backend.legacy_login_handler", return_value=handler):
                response = self.client.get("/login?type=3&id=test", buffered=True)

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data.splitlines()[::2], [
                b"data: data:image/png;base64,first",
                b"data: data:image/png;base64,second",
                b"data: 200",
            ])
            with sqlite3.connect(base / "db" / "database.db") as connection:
                row = connection.execute("SELECT type, filePath, userName, status FROM user_info").fetchone()
            self.assertEqual((row[0], row[2], row[3]), (3, "test", 1))
            self.assertTrue((base / "cookiesFile" / row[1]).is_file())

    def test_legacy_login_failure_ends_the_sse_stream(self):
        async def handler(*_args, **_kwargs):
            raise TimeoutError("platform page timed out")

        with TemporaryDirectory() as directory, patch("sau_backend.BASE_DIR", Path(directory)), patch(
            "sau_backend.legacy_login_handler", return_value=handler,
        ):
            response = self.client.get("/login?type=4&id=test", buffered=True)
        self.assertEqual(response.data, b"data: 500\n\n")
