import io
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
    from sau_web import command_args, command_catalog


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
        job_url = "/web/jobs/" + response.get_json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = self.client.get(job_url).get_json()
            if job["state"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(job["state"], "finished", job["log"])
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
