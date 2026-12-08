import asyncio
from collections import deque
import io
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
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

    def test_task_queue_recovers_and_keeps_soft_deleted_records(self):
        import sau_web

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), \
                patch("sau_web.jobs", {}) as history, patch("sau_web.Thread") as worker:
            base = Path(directory)
            cookies = base / "cookies"
            cookies.mkdir()
            (cookies / "douyin_creator.json").touch()
            config = {
                "platforms": ["douyin"], "groups": [0], "targets": [["douyin", "creator"]],
                "rows": [{"title": "运行中"}, {"title": "排队中"}],
            }
            submitted = self.client.post("/web/video-batches", headers=self.headers, data={
                "config": json.dumps(config), "confirmed": "1",
                "video.0": (io.BytesIO(b"first"), "first.mp4"),
                "video.1": (io.BytesIO(b"second"), "second.mp4"),
            })
            self.assertEqual(submitted.status_code, 202, submitted.get_json())
            running, queued = [entry["id"] for entry in submitted.get_json()]
            deleted_media = history[running]["video_path"]
            media = history[queued]["video_path"]
            history.clear()
            worker.reset_mock()

            sau_web.restore_task_queue()

            self.assertEqual(history[running]["state"], "failed")
            self.assertIn("任务执行中断", "".join(history[running]["log"]))
            self.assertEqual(history[queued]["state"], "running")
            self.assertEqual(history[queued]["video_path"].read_bytes(), b"second")
            worker.assert_called_once()
            self.assertEqual(self.client.delete(f"/web/jobs/{queued}", headers=self.headers).status_code, 409)
            self.assertEqual(self.client.delete(f"/web/jobs/{running}", headers=self.headers).status_code, 204)
            self.assertEqual(self.client.get(f"/web/jobs/{running}").status_code, 404)
            self.assertTrue(deleted_media.is_file())
            self.assertEqual(history[queued]["video_path"], media)
            history.clear()
            sau_web.restore_task_queue()
            self.assertNotIn(running, history)
            with sqlite3.connect(base / "db" / "web_tasks.db") as connection:
                deleted_at, payload = connection.execute(
                    "SELECT deleted_at, payload FROM tasks WHERE id = ?", (running,),
                ).fetchone()
            self.assertIsNotNone(deleted_at)
            self.assertEqual(json.loads(payload)["title"], "运行中")

    def test_restart_operations_requires_admin_and_uses_fixed_host_commands(self):
        endpoint = "/web/operations/restart"
        with TemporaryDirectory() as base, patch("sau_backend.BASE_DIR", Path(base)), patch.dict(
            os.environ, {"SAU_WEB_USERNAME": "admin", "SAU_WEB_PASSWORD": "admin-password"},
        ), patch("sau_backend.socket") as socket_api:
            worker = socket_api.socket.return_value.__enter__.return_value
            stream = worker.makefile.return_value.__enter__.return_value
            stream.readline.return_value = b'{"state":"running","log":"building"}\n'
            self.assertEqual(self.client.get(endpoint).status_code, 401)
            self.assertEqual(self.client.post("/sign-in", data={
                "username": "admin", "password": "admin-password",
            }).status_code, 303)
            self.assertEqual(self.client.post(endpoint).status_code, 403)
            self.assertEqual(self.client.post(endpoint, headers=self.headers, json={
                "command": "ignored",
            }).status_code, 202)
            worker.sendall.assert_called_with(b"restart\n")
            self.assertEqual(self.client.get(endpoint).get_json()["log"], "building")
            worker.sendall.assert_called_with(b"status\n")
            cleanup = "/web/operations/stop-browsers"
            self.assertEqual(self.client.post(cleanup).status_code, 403)
            self.assertEqual(self.client.post(cleanup, headers=self.headers).status_code, 202)
            worker.sendall.assert_called_with(b"stop-browsers\n")

    def test_copied_publish_command_reuses_only_its_job_without_a_session(self):
        from sau_web import jobs_lock

        with TemporaryDirectory() as base, TemporaryDirectory() as source, patch(
            "sau_backend.BASE_DIR", Path(base),
        ), patch("sau_web.BASE_DIR", Path(base)), patch.dict(os.environ, {
            "SAU_WEB_USERNAME": "admin", "SAU_WEB_PASSWORD": "admin-password",
        }), patch("sau_web.start_next_publish_batch"), patch("sau_web.account_aliases", return_value=["黄河"]):
            folder = Path(source)
            article = folder / "article" / "story.html"
            article.parent.mkdir()
            article.write_text("<p>原文</p>", encoding="utf-8")
            (article.parent / "image.png").write_bytes(b"image")
            cover = folder / "cover.png"
            cover.write_bytes(b"cover")
            argv = ["wechat", "upload-article", "--account=黄河", "--title=测试文章",
                    "--content-file", str(article), "--cover", str(cover)]
            with jobs_lock:
                saved = dict(jobs)
                jobs.clear()
                jobs["source"] = {
                    "platform": "wechat", "action": "publish-note", "state": "finished",
                    "code": 0, "temp": SimpleNamespace(name=source), "title": "测试文章",
                    "publish_commands": [("wechat", "黄河", argv)],
                }
            try:
                path = "/web/jobs/source/publish-command"
                anonymous = app.test_client()
                self.assertEqual(anonymous.post(path, headers=self.headers).status_code, 401)
                self.client.post("/sign-in", data={"username": "admin", "password": "admin-password"})
                exported = self.client.post(path, headers=self.headers)
                self.assertEqual(exported.status_code, 200)
                grant = exported.get_json()
                headers = {**self.headers, "X-SAU-Publish-Token": grant["token"]}
                form = {"confirmed": "1", "config": json.dumps(grant["config"])}
                self.assertEqual(anonymous.post("/web/video-batches", headers=headers, data=form).status_code, 401)
                self.assertEqual(anonymous.post("/web/note-batches", headers=self.headers, data=form).status_code, 401)
                response = anonymous.post("/web/note-batches", headers=headers, data=form)
                self.assertEqual(response.status_code, 202, response.get_json())
                replay = jobs[response.get_json()["id"]]
                new_args = replay["commands"][0][2]
                new_article = Path(new_args[new_args.index("--content-file") + 1])
                self.assertNotEqual(new_article, article)
                self.assertEqual(new_article.read_text(encoding="utf-8"), "<p>原文</p>")
                self.assertEqual((new_article.parent / "image.png").read_bytes(), b"image")
                self.assertIn("--account=黄河", new_args)
                self.assertEqual(anonymous.post("/web/note-batches", headers=headers, data=form).status_code, 401)

                video = folder / "video.mp4"
                video.write_bytes(b"video")
                jobs["source"].update(
                    platform="douyin", action="upload-video", video_path=video, duration=4,
                    publish_commands=[("douyin", "黄河", ["douyin", "upload-video", "--account=黄河",
                                      "--title=测试视频", "--file", str(video)])],
                )
                grant = self.client.post(path, headers=self.headers).get_json()
                response = anonymous.post(f"/web/{grant['endpoint']}", headers={
                    **self.headers, "X-SAU-Publish-Token": grant["token"],
                }, data={"confirmed": "1", "config": json.dumps(grant["config"])})
                self.assertEqual(response.status_code, 202, response.get_json())
                replay = jobs[response.get_json()[0]["id"]]
                self.assertNotEqual(replay["video_path"], video)
                self.assertEqual(replay["video_path"].read_bytes(), b"video")
            finally:
                with jobs_lock:
                    for job_id in jobs.keys() - {"source"}:
                        jobs[job_id]["temp"].cleanup()
                    jobs.clear()
                    jobs.update(saved)

    def test_catalog_uses_cli_commands(self):
        _, commands = command_catalog()
        catalog = self.client.get("/web/catalog").get_json()
        self.assertEqual([item["key"] for item in catalog[:5]], ["tencent", "wechat", "douyin", "xiaohongshu", "kuaishou"])
        preferences = self.client.get("/web/video-platform-preferences").get_json()["platforms"]
        self.assertEqual([item["key"] for item in preferences[:2]], ["tencent", "wechat"])
        self.assertEqual(
            {item["key"]: {action["key"] for action in item["actions"]} for item in catalog},
            {platform: set(actions.choices) for platform, actions in commands.items()},
        )

    def test_kuaishou_note_budget_counts_topics_after_replacement(self):
        from utils.publish_rules import prepare_publish_fields

        operation = ("kuaishou", "upload-note")
        self.assertEqual(prepare_publish_fields(*operation, {"note": "字" * 496, "tags": "话"}, {})["note"], "字" * 496)
        with self.assertRaisesRegex(ValueError, "当前 501 字"):
            prepare_publish_fields(*operation, {"note": "字" * 497, "tags": "话"}, {})
        with self.assertRaisesRegex(ValueError, "当前 3480 字"):
            prepare_publish_fields(*operation, {"note": "字" * 3480}, {})
        updated = prepare_publish_fields(
            *operation, {"note": "字" * 501, "tags": ""},
            {"note": {"replacements": [["字字", "字"]]}},
        )
        self.assertEqual(len(updated["note"]), 251)

    def test_publish_rule_metadata_matches_video_and_article_validation(self):
        from utils.publish_rules import format_tencent_short_title, validate_publish_fields

        platforms = self.client.get("/web/catalog").get_json()
        actions = {(platform["key"], action["key"]): action for platform in platforms for action in platform["actions"]}
        video = actions["tencent", "upload-video"]
        short = next(field for field in video["fields"] if field["key"] == "short_title")
        self.assertIn("逗号统一替换为空格", short["rule"])
        self.assertIn("℃", short["constraints"]["symbols"])
        generated = format_tencent_short_title("测试,，20°C")
        self.assertEqual(generated, "测试 20℃精")
        self.assertEqual(format_tencent_short_title("a")[0], "a")
        self.assertNotIn("，", format_tencent_short_title("a"))
        with self.assertRaisesRegex(ValueError, "短标题含不支持的符号"):
            validate_publish_fields("tencent", "upload-video", {"short_title": "测试！温度"})
        for platform, action, value in [
            ("wechat", "upload-article", "微" * 65),
            ("douyin", "upload-note", "图" * 21),
            ("zhihu", "upload-video", "短" * 4),
        ]:
            rule = next(field for field in actions[platform, action]["fields"] if field["key"] == "title")
            self.assertIsNotNone(rule["constraints"])
            with self.assertRaisesRegex(ValueError, "标题需满足"):
                validate_publish_fields(platform, action, {"title": value})

    def test_douyin_web_login_can_use_the_container_display(self):
        from utils.login_browser_view import LOGIN_BROWSER_ENV, web_login_launch_options

        with patch.dict(os.environ, {LOGIN_BROWSER_ENV: "/tmp/login", "SAU_WEB_CONTAINER": "1", "DISPLAY": ":99"}):
            self.assertFalse(web_login_launch_options(use_container_display=True, headless=True)["headless"])
            self.assertTrue(web_login_launch_options(headless=False)["headless"])
        with patch.dict(os.environ, {LOGIN_BROWSER_ENV: "/tmp/login", "SAU_WEB_CONTAINER": "1", "DISPLAY": ""}):
            self.assertTrue(web_login_launch_options(use_container_display=True, headless=False)["headless"])

    def test_douyin_login_captures_the_full_x11_screen(self):
        from utils.login_browser_view import LoginScreen, capture_login_screen

        process = Mock(returncode=0, communicate=AsyncMock(return_value=(b"jpeg", None)))
        with patch.dict(os.environ, {"DISPLAY": ":99"}), patch(
            "utils.login_browser_view.asyncio.create_subprocess_exec", return_value=process,
        ) as spawn:
            self.assertEqual(asyncio.run(capture_login_screen(LoginScreen("42", 120, 30, 1050, 980, 1600, 1000))), b"jpeg")
        args = spawn.await_args.args
        self.assertNotIn("-window_id", args)
        self.assertEqual(args[args.index("-video_size") + 1], "1600x1000")
        self.assertEqual(args[args.index("-i") + 1], ":99+0,0")

    def test_douyin_login_sends_click_in_full_x11_frame_coordinates(self):
        from utils.login_browser_view import LoginScreen, apply_login_input

        window = LoginScreen("42", 120, 30, 1050, 940, 1600, 1000)
        page = Mock(viewport_size={"width": 1042, "height": 889}, bring_to_front=AsyncMock(),
                    mouse=Mock(click=AsyncMock()))
        mouse = Mock(wait=AsyncMock(return_value=0))
        with patch("utils.login_browser_view.focused_douyin_window", AsyncMock(return_value=window)), patch(
            "utils.login_browser_view.asyncio.create_subprocess_exec", return_value=mouse,
        ) as spawn:
            result = asyncio.run(apply_login_input(page, {"x": 0.25, "y": 0.5}, focus_page=True, window=window))
            with self.assertRaisesRegex(RuntimeError, "登录网页"):
                asyncio.run(apply_login_input(page, {"x": 0.25, "y": 0.01}, focus_page=True, window=window))
        self.assertEqual(result, "x11")
        spawn.assert_awaited_once()
        self.assertEqual(spawn.await_args.args[:4], ("xdotool", "mousemove", "400", "500"))
        page.mouse.click.assert_not_awaited()

    def test_douyin_click_diagnostics_checks_iframes_without_logging_page_content(self):
        from utils.login_browser_view import report_douyin_click

        main = Mock(evaluate=AsyncMock(return_value=None))
        frame = Mock(evaluate=AsyncMock(return_value={"at": 200, "tag": "button", "control": True, "secret": "not logged"}))
        page = Mock(frames=[main, frame], url="https://creator.douyin.com/")
        with patch("builtins.print") as log:
            asyncio.run(report_douyin_click(page, "x11", 100, page.url))
        self.assertFalse(frame.evaluate.await_args.kwargs["isolated_context"])
        log.assert_called_once_with("抖音验证点击诊断：容器鼠标，页面收到原生点击，目标为 button（控件）", flush=True)

    def test_login_browser_reports_click_delivery(self):
        from utils.login_browser_view import process_login_input

        with TemporaryDirectory() as temp, patch.dict(jobs, {
            "login-test": {"state": "running", "action": "login", "platform": "douyin",
                           "temp": SimpleNamespace(name=temp)},
        }):
            directory = Path(temp)
            route = "creator.douyin.com/"
            (directory / "browser-route").write_text(route)
            (directory / "browser.jpg").write_bytes(b"frame")
            endpoint = "/web/jobs/login-test/login-browser"
            response = self.client.post(endpoint, json={"route": route, "x": 0.25, "y": 0.5}, headers=self.headers)
            self.assertEqual(response.status_code, 202)
            event_id = response.get_json()["id"]
            page = Mock(viewport_size={"width": 1280, "height": 720}, bring_to_front=AsyncMock(),
                        mouse=Mock(move=AsyncMock(), click=AsyncMock()))
            asyncio.run(process_login_input(
                page, route, directory / "browser-click.json", directory / "browser-click-processing.json",
                directory / "browser-input-result.json",
                focus_page=True,
            ))
            page.bring_to_front.assert_awaited_once()
            page.mouse.move.assert_awaited_once_with(320.0, 360.0)
            page.mouse.click.assert_awaited_once_with(320.0, 360.0, delay=100)
            with self.client.get(endpoint) as frame:
                self.assertEqual(json.loads(frame.headers["X-SAU-Browser-Input-Result"]),
                                 {"id": event_id, "delivered": True})
            (directory / "browser-unavailable").touch()
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, 204)
            self.assertEqual(response.headers["X-SAU-Browser-Unavailable"], "external-page")
            response = self.client.post(endpoint, json={"route": route, "x": 0.25, "y": 0.5}, headers=self.headers)
            self.assertEqual(response.status_code, 409)

    def test_end_authentication_before_cli_start(self):
        from sau_web import run_job

        with TemporaryDirectory() as temp, patch.dict(jobs, {
            "login-test": {"state": "running", "action": "login", "platform": "douyin",
                           "code": None, "log": deque(), "temp": SimpleNamespace(name=temp)},
        }):
            endpoint = "/web/jobs/login-test/cancel-login"
            self.assertEqual(self.client.post(endpoint).status_code, 403)
            self.assertEqual(self.client.post(endpoint, headers=self.headers).status_code, 202)
            self.assertEqual(self.client.post(endpoint, headers=self.headers).status_code, 202)
            with patch("sau_web.subprocess.Popen") as launch:
                run_job(jobs["login-test"], [])
            launch.assert_not_called()
            result = self.client.get("/web/jobs/login-test").get_json()
            self.assertEqual(result["state"], "cancelled")
            self.assertIn("认证已结束", result["log"])

    def test_workbench_cli_enables_debug_and_redacts_credentials(self):
        from sau_web import execute_cli
        from utils.task_diagnostics import TASK_DEBUG_ENV

        with TemporaryDirectory() as temp, patch("sau_web.subprocess.Popen") as launch:
            process = launch.return_value.__enter__.return_value
            process.stdout = [
                "\x1b[32mhttps://mp.weixin.qq.com/?token=example-secret&lang=zh_CN\x1b[0m\n",
                "Cookie: session=example-cookie\n",
            ]
            process.wait.return_value = 0
            for argv, flag_supported in (
                (["wechat", "upload-article", "--account=test"], True),
                (["wechat", "login", "--account=test"], False),
            ):
                job = {"action": argv[1], "log": deque(), "temp": SimpleNamespace(name=temp)}
                self.assertEqual(execute_cli(job, argv, {}), 0)
                self.assertEqual(launch.call_args.kwargs["env"][TASK_DEBUG_ENV], "1")
                self.assertEqual("--debug" in launch.call_args.args[0], flag_supported)
                output = "".join(job["log"])
                self.assertIn("DEBUG", output)
                self.assertIn("lang=zh_CN", output)
                self.assertNotIn("example-secret", output)
                self.assertNotIn("example-cookie", output)

    def test_remove_integrated_account_and_clear_only_completed_account_jobs(self):
        with TemporaryDirectory() as temp, patch("sau_web.BASE_DIR", Path(temp)), patch("sau_web.jobs", {}) as history:
            cookies = Path(temp) / "cookies"
            group = cookies / "旧目录"
            group.mkdir(parents=True)
            files = [cookies / "douyin_old.json", group / "douyin_old.json", group / "douyin_old.identity.json"]
            other = group / "douyin_keep.json"
            for path in [*files, other]:
                path.touch()
            endpoint = "/web/account-maintenance"
            response = self.client.delete(endpoint + "/account", json={"platform": "douyin", "alias": "old"},
                                          headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(any(path.exists() for path in files))
            self.assertTrue(other.exists())

            removed = Mock()
            history.update({
                "done": {"action": "login", "state": "failed", "temp": removed},
                "active": {"action": "check", "state": "running"},
                "published": {"action": "upload-video", "state": "finished"},
            })
            response = self.client.delete(endpoint + "/jobs", headers=self.headers)
            self.assertEqual(response.get_json()["removed"], ["done"])
            self.assertEqual(set(history), {"active", "published"})
            removed.cleanup.assert_called_once()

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
                self.assertEqual((base / "cookies" / "未分组" / "douyin_别名.json").read_text(), state)
                self.assertEqual((base / "cookiesFile" / "legacy.json").read_text(), state)

    def test_jobs_require_local_origin_and_explicit_mutation_header(self):
        self.assertEqual(self.client.get("/web/catalog", headers={"Origin": "https://example.com"}).status_code, 403)
        self.assertEqual(self.client.post("/web/jobs", data={"platform": "article", "action": "themes"}).status_code, 403)

    def test_managed_users_are_scoped_to_granted_menus_groups_and_jobs(self):
        with TemporaryDirectory() as directory, patch("sau_backend.BASE_DIR", Path(directory)), patch(
            "sau_web.BASE_DIR", Path(directory),
        ), patch.dict(os.environ, {"SAU_WEB_USERNAME": "admin", "SAU_WEB_PASSWORD": "admin-password"}):
            base = Path(directory)
            cookies = base / "cookies"
            cookies.mkdir()
            (cookies / "douyin_allowed.json").touch()
            (cookies / "douyin_private.json").touch()
            admin = app.test_client()
            first = app.test_client()
            self.assertEqual(admin.post("/sign-in", data={"username": "admin", "password": "admin-password"}).status_code, 303)
            root = "/web/account-maintenance"
            visible = admin.post(root + "/groups", json={"name": "允许分组", "remark": "运营分组"}, headers=self.headers).get_json()
            hidden = admin.post(root + "/groups", json={"name": "受限分组"}, headers=self.headers).get_json()
            self.assertEqual(visible["remark"], "运营分组")
            for group, alias in [(visible, "allowed"), (hidden, "private")]:
                self.assertEqual(admin.put(root + "/membership", headers=self.headers, json={
                    "platform": "douyin", "alias": alias, "group_id": group["id"],
                }).status_code, 200)

            grants = {
                "username": "publisher", "password": "member-password",
                "menus": ["/publish-video", "/accounts", "/groups", "/collections"], "group_ids": [visible["id"]],
                "default_group_id": visible["id"],
            }
            self.assertEqual(admin.post("/web/users", json={
                **grants, "default_group_id": hidden["id"],
            }, headers=self.headers).status_code, 400)
            response = admin.post("/web/users", json=grants, headers=self.headers)
            self.assertEqual(response.status_code, 201, response.get_json())
            user = response.get_json()
            self.assertNotIn("password", user)
            self.assertNotIn("password_hash", admin.get("/web/users").get_json()["users"][0])
            self.assertEqual(first.post("/sign-in", data={"username": grants["username"], "password": grants["password"]}).status_code, 303)
            self.assertEqual(first.get("/web/access").headers["X-SAU-Role"], "member")
            self.assertEqual(json.loads(first.get("/web/access").headers["X-SAU-Menus"]), grants["menus"])
            self.assertEqual(json.loads(first.get("/web/access").headers["X-SAU-Default-Group"]), visible["id"])
            self.assertEqual(first.get("/web/users").status_code, 403)
            self.assertEqual(first.get("/getAccounts").status_code, 403)
            self.assertEqual(first.get("/web/legacy/accounts/douyin").status_code, 403)
            self.assertEqual(first.post("/web/collections", headers=self.headers, json={}).status_code, 403)
            self.assertEqual(first.post(root + "/groups", headers=self.headers, json={"name": "另一个组"}).status_code, 403)
            remark_endpoint = f"{root}/groups/{visible['id']}/remark"
            self.assertEqual(first.put(remark_endpoint, headers=self.headers, json={"remark": "不可修改"}).status_code, 403)
            self.assertEqual(first.post("/web/note-batches", headers=self.headers).status_code, 403)
            self.assertEqual(first.get("/web/accounts/douyin").get_json(), ["allowed"])
            maintenance = first.get(root).get_json()
            self.assertEqual(maintenance["groups"], [visible])
            self.assertFalse(maintenance["allow_ungrouped"])
            self.assertEqual(admin.put(remark_endpoint, headers=self.headers, json={"remark": " 更新备注 "}).get_json(),
                             {"remark": "更新备注"})
            self.assertEqual(first.get(root).get_json()["groups"][0]["remark"], "更新备注")
            self.assertEqual(admin.put(remark_endpoint, headers=self.headers, json={"remark": ""}).status_code, 200)
            self.assertEqual(first.get(root).get_json()["groups"][0]["remark"], "")
            self.assertEqual([account["alias"] for account in maintenance["accounts"]], ["allowed"])
            self.assertEqual(first.put(root + "/membership", headers=self.headers, json={
                "platform": "douyin", "alias": "allowed", "group_id": hidden["id"],
            }).status_code, 403)
            self.assertEqual(first.put(root + "/remark", headers=self.headers, json={
                "platform": "douyin", "alias": "private", "remark": "不得修改",
            }).status_code, 403)
            self.assertEqual(first.post("/web/video-batches", headers=self.headers, data={
                "confirmed": "1", "config": json.dumps({"groups": [hidden["id"]]}),
            }).status_code, 403)
            with patch("sau_web.jobs", {
                "owned": {"action": "upload-video", "platform": "batch", "state": "queued", "code": None,
                          "temp": SimpleNamespace(name=directory), "log": deque(["private"]),
                          "owner_id": user["id"], "group_ids": [visible["id"]]},
                "other": {"action": "upload-video", "platform": "batch", "state": "queued", "code": None,
                          "temp": SimpleNamespace(name=directory), "log": deque(["unrelated"])},
            }):
                self.assertEqual([job["id"] for job in first.get("/web/jobs").get_json()], ["owned"])
                self.assertEqual(first.get("/web/jobs/other").status_code, 404)
                self.assertEqual(first.get("/web/jobs/owned").status_code, 200)
                self.assertEqual(first.get("/web/jobs/other/task-browser").status_code, 404)
                self.assertEqual(first.get("/web/video-batches/other/video").status_code, 404)
                endpoint = f"/web/users/{user['id']}"
                self.assertEqual(admin.put(endpoint, headers=self.headers, json={
                    **grants, "password": "", "group_ids": [visible["id"], 0], "default_group_id": 0,
                }).get_json()["default_group_id"], 0)
                self.assertEqual(json.loads(first.get("/web/access").headers["X-SAU-Default-Group"]), 0)
                self.assertEqual(admin.put(endpoint, headers=self.headers, json={
                    **grants, "password": "", "group_ids": [], "default_group_id": None,
                }).status_code, 200)
                self.assertEqual(first.get("/web/jobs/owned").status_code, 404)
            self.assertEqual(admin.put(endpoint, headers=self.headers, json={
                **grants, "password": "changed-password",
            }).status_code, 200)
            self.assertEqual(first.get("/web/access").status_code, 401)
            self.assertEqual(first.post("/sign-in", data={
                "username": "publisher", "password": "changed-password",
            }).status_code, 303)
            self.assertEqual(admin.delete(endpoint, headers=self.headers).status_code, 204)
            self.assertEqual(first.get("/web/access").status_code, 401)

    def test_local_reverse_proxy_can_forward_public_domain(self):
        host = "publish.zijing.org.cn"
        with patch.dict(os.environ, {"SAU_WEB_USERNAME": "", "SAU_WEB_PASSWORD": ""}):
            self.assertEqual(self.client.get("/", headers={"Host": host}).status_code, 503)

        with patch.dict(os.environ, {"SAU_WEB_USERNAME": "operator", "SAU_WEB_PASSWORD": "test-password"}):
            for scheme in ("http", "https"):
                with self.subTest(scheme=scheme):
                    public = {"Host": host, "Origin": f"{scheme}://{host}", "X-Forwarded-Proto": scheme}
                    landing = self.client.get("/", headers=public)
                    self.assertEqual((landing.status_code, landing.location), (302, "/sign-in"))
                    page = self.client.get("/sign-in", headers=public)
                    self.assertEqual(page.status_code, 200)
                    self.assertIn('name="password"', page.get_data(as_text=True))
                    for url in ("/web/catalog", "/web/jobs", "/getFile?filename=cover.png", "/assets/file.js"):
                        anonymous = self.client.get(url, headers=public)
                        self.assertEqual(anonymous.status_code, 401)
                        self.assertNotIn("WWW-Authenticate", anonymous.headers)
                    wrong = self.client.post("/sign-in", data={"username": "operator", "password": "wrong"}, headers=public)
                    self.assertEqual(wrong.status_code, 401)
                    self.assertIn("账号或密码错误", wrong.get_data(as_text=True))
                    signed_in = self.client.post("/sign-in", data={"username": "operator", "password": "test-password"}, headers=public)
                    self.assertEqual((signed_in.status_code, signed_in.location), (303, "/"))
                    cookie = signed_in.headers["Set-Cookie"]
                    self.assertIn("HttpOnly", cookie)
                    self.assertIn("SameSite=Lax", cookie)
                    self.assertEqual("Secure" in cookie, scheme == "https")
                    self.assertEqual(self.client.get("/web/catalog", headers=public).status_code, 200)
                    signed_out = self.client.post("/sign-out", headers=public)
                    self.assertEqual((signed_out.status_code, signed_out.location), (303, "/sign-in"))
                    self.assertEqual(self.client.get("/web/catalog", headers=public).status_code, 401)
            self.assertEqual(self.client.get("/web/health").status_code, 204)
            self.assertEqual(self.client.get("/web/health", headers={"Host": host}).status_code, 401)
        self.assertEqual(self.client.get(
            "/web/catalog", headers={"Host": host, "Origin": "https://example.com"},
        ).status_code, 403)

        self.assertEqual(self.client.get(
            "/web/catalog", headers={"Host": host},
            environ_overrides={"REMOTE_ADDR": "203.0.113.5"},
        ).status_code, 403)
        with patch.dict(os.environ, {"SAU_WEB_PUBLIC_HOST": "custom.example.com",
                                     "SAU_WEB_USERNAME": "operator", "SAU_WEB_PASSWORD": "test-password"}):
            allowed = self.client.get("/", headers={"Host": "custom.example.com"})
            self.assertEqual((allowed.status_code, allowed.location), (302, "/sign-in"))
            self.assertEqual(self.client.get("/", headers={"Host": host}).status_code, 403)
            self.assertEqual(self.client.get("/web/catalog", headers={"Host": "custom.example.com"}).status_code, 401)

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
        self.assertEqual(set(setups) | {"bilibili"}, QR_LOGIN_PLATFORMS)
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

    def test_account_group_persists_and_sidecar_is_not_listed(self):
        from sau_accounts import record_check

        with TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "cookies").mkdir()
            (base / "cookies" / "douyin_test.json").touch()
            (base / "cookies" / "douyin_test.identity.json").touch()
            with patch("sau_web.BASE_DIR", base):
                endpoint = "/web/account-maintenance"
                created = self.client.post(endpoint + "/groups", json={"name": "工作账号"}, headers=self.headers)
                self.assertEqual(created.status_code, 201)
                group_id = created.get_json()["id"]
                moved = self.client.put(endpoint + "/membership", json={
                    "platform": "douyin", "alias": "test", "group_id": group_id,
                }, headers=self.headers)
                self.assertEqual(moved.status_code, 200)
                group_url = f"{endpoint}/groups/{group_id}"
                self.assertEqual(self.client.delete(group_url, headers=self.headers).status_code, 409)
                empty = self.client.post(endpoint + "/groups", json={"name": "空分组"}, headers=self.headers)
                empty_url = f"{endpoint}/groups/{empty.get_json()['id']}"
                self.assertEqual(self.client.delete(empty_url).status_code, 403)
                self.assertEqual(self.client.delete(empty_url, headers=self.headers).status_code, 200)
                self.assertEqual(self.client.delete(empty_url, headers=self.headers).status_code, 404)
                self.assertEqual(self.client.delete(endpoint + "/groups/0", headers=self.headers).status_code, 400)
                destination = base / "cookies" / "工作账号"
                self.assertTrue((destination / "douyin_test.json").is_file())
                self.assertTrue((destination / "douyin_test.identity.json").is_file())
                self.assertFalse((base / "cookies" / "douyin_test.json").exists())
                record_check(base, "douyin", "test", "valid")
                body = {"platform": "douyin", "alias": "test", "remark": " 工作备注 "}
                remark = self.client.put(endpoint + "/remark", json=body, headers=self.headers)
                self.assertEqual(remark.get_json(), {"remark": "工作备注"})
                rows = self.client.get(endpoint).get_json()["accounts"]
                self.assertEqual(rows[0]["remark"], "工作备注")
                self.assertEqual([(row["alias"], row["group_id"], row["state"]) for row in rows],
                                 [("test", group_id, "valid")])
                self.client.put(endpoint + "/remark", json={**body, "remark": ""}, headers=self.headers)
                self.assertEqual(self.client.get(endpoint).get_json()["accounts"][0]["remark"], "")
                self.assertEqual(self.client.get("/web/accounts/douyin").get_json(), ["test"])
                from sau_commands.arguments import resolve_account_file
                with patch("sau_commands.arguments.BASE_DIR", base):
                    self.assertEqual(resolve_account_file("douyin", "test"), destination / "douyin_test.json")

    def test_account_checks_are_due_every_hour_and_after_login(self):
        from sau_accounts import record_check, record_login
        from sau_web import next_account_check

        with TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "cookies").mkdir()
            for name in ("douyin_existing.json", "douyin_new.json"):
                (base / "cookies" / name).touch()
            with patch("sau_web.BASE_DIR", base), patch("sau_accounts.time", return_value=10_000):
                record_check(base, "douyin", "existing", "valid")
                record_login(base, "douyin", "new", 0)
                with patch("sau_web.time", return_value=13_599):
                    self.assertEqual(next_account_check(), ("douyin", "new"))
                    record_check(base, "douyin", "new", "valid")
                    self.assertIsNone(next_account_check())
                with patch("sau_web.time", return_value=13_600):
                    self.assertEqual(next_account_check(), ("douyin", "existing"))

    def test_automatic_check_exposes_sanitized_debug_output_in_account_history(self):
        from sau_web import check_account_in_background
        from utils.task_diagnostics import TASK_DEBUG_ENV

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), patch(
            "sau_web.account_activities", {},
        ), patch("sau_web.subprocess.Popen") as launch:
            process = launch.return_value.__enter__.return_value
            process.communicate.return_value = ("加载成功 token=private-token\ninvalid\n", None)
            process.returncode = 1
            check_account_in_background("douyin", "检测账号")
            self.assertEqual(launch.call_args.kwargs["env"][TASK_DEBUG_ENV], "1")
            results = self.client.get("/web/jobs").get_json()
            job = next(result for result in results if result.get("origin") == "automatic")
            self.assertEqual(job["state"], "failed")
            details = self.client.get(f"/web/jobs/{job['id']}").get_json()
            self.assertIn("登录失效", details["log"])
            self.assertNotIn("private-token", details["log"])
            cleared = self.client.delete("/web/account-maintenance/jobs", headers=self.headers).get_json()
            self.assertIn(job["id"], cleared["removed"])

    def test_check_classifies_expired_and_execution_failures_separately(self):
        from sau_web import check_state

        self.assertEqual(check_state(0, "valid"), "valid")
        self.assertEqual(check_state(1, "platform response\ninvalid\n"), "invalid")
        self.assertEqual(check_state(1, "network timeout"), "error")

    def test_stopping_active_note_prevents_remaining_account_publications(self):
        from sau_web import run_publish_batch

        with TemporaryDirectory() as directory, patch("sau_web.jobs", {}) as history:
            commands = [("kuaishou", "first", ["first"]), ("wechat", "second", ["second"])]
            job = {"platform": "batch", "action": "publish-note", "state": "running", "code": None,
                   "temp": SimpleNamespace(name=directory), "log": deque(),
                   "targets": [{"platform": p, "alias": a, "state": "queued"} for p, a, _ in commands]}
            history["note"] = job
            process = Mock()
            process.poll.return_value = None

            def execute(job, _argv):
                job["cli_process"] = process
                response = self.client.post("/web/note-batches/note/stop", headers=self.headers)
                self.assertTrue(response.get_json()["stopping"])
                return 1

            with patch("sau_web.execute_cli", side_effect=execute) as launch, patch("sau_web.stop_job_process") as stop:
                run_publish_batch(job, commands)
            stop.assert_called_once_with(process)
            launch.assert_called_once()
            self.assertEqual(job["state"], "cancelled")
            self.assertEqual([target["state"] for target in job["targets"]], ["cancelled", "cancelled"])

    def test_import_note_image_returns_image_and_rejects_private_links(self):
        endpoint = "/web/note-images/import"
        self.assertEqual(self.client.post(endpoint, json={"url": "https://example.com/image.png"}).status_code, 403)
        response = self.client.post(endpoint, headers=self.headers, json={"url": "http://127.0.0.1/image.png"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("公网地址", response.get_json()["error"])

        def download(url, directory):
            self.assertEqual(url, "https://example.com/image.png")
            path = directory / "cover.png"
            path.write_bytes(b"image")
            return str(path)

        with patch("sau_web.download_cover_url", side_effect=download):
            response = self.client.post(endpoint, headers=self.headers, json={"url": "https://example.com/image.png"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/png")
        self.assertEqual(response.data, b"image")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")

    def test_wechat_note_batch_requires_cover_and_honors_source_declaration(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), patch(
            "sau_web.jobs", {},
        ), patch("sau_web.Thread") as thread, patch("sau_web.execute_cli", return_value=0) as execute:
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            for platform in ("douyin", "wechat"):
                (cookies / f"{platform}_test.json").touch()
            config = {"platforms": ["douyin", "wechat"], "groups": [0],
                      "targets": [["douyin", "test"], ["wechat", "test"]], "title": "测试标题", "body": "纯文字正文"}
            response = self.client.post("/web/note-batches", headers=self.headers, data={
                "confirmed": "1", "config": json.dumps(config),
            })
            self.assertEqual(response.status_code, 400, response.get_json())
            self.assertIn("必须提供封面", response.get_json()["error"])
            thread.assert_not_called()
            config.update(mode="article", platforms=["wechat"], targets=[["wechat", "test"]])
            response = self.client.post("/web/note-batches", headers=self.headers, data={
                "confirmed": "1", "config": json.dumps(config),
                "cover": (io.BytesIO(b"image"), "cover.jpg"),
            })
            self.assertEqual(response.status_code, 202, response.get_json())
            submitted = response.get_json()
            self.assertGreater(submitted["created_at"], 0)
            kwargs = thread.call_args.kwargs
            kwargs["target"](*kwargs["args"])
            finished = self.client.get("/web/jobs/" + submitted["id"]).get_json()
            self.assertEqual(finished["state"], "finished")
            plans = self.client.get(f"/web/jobs/{submitted['id']}/publish-parameters").get_json()["plans"]
            self.assertEqual(plans[0]["platform"], "wechat")
            used = {field["key"]: field["value"] for field in plans[0]["fields"]}
            self.assertEqual(used["source_declaration"], "个人观点，仅供参考")
            self.assertEqual(used["cover"], ["cover.jpg"])
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args[1][:2], ["wechat", "upload-article"])
            self.assertIn("--source-declaration=个人观点，仅供参考", execute.call_args.args[1])
            kwargs["args"][0]["temp"].cleanup()
            platforms = {row["key"]: row for row in self.client.get("/web/video-platform-preferences").get_json()["platforms"]}
            self.assertEqual(platforms["wechat"]["settings"]["source_declaration"], "个人观点，仅供参考")
            self.assertEqual(len(platforms["wechat"]["choices"]["source_declaration"]), 7)
            settings = {**platforms["wechat"]["settings"], "source_declaration": "无需声明"}
            saved = self.client.put("/web/video-platform-preferences/wechat", headers=self.headers, json=settings)
            self.assertEqual(saved.get_json()["source_declaration"], "无需声明")
            response = self.client.post("/web/note-batches", headers=self.headers, data={
                "confirmed": "1", "config": json.dumps(config),
                "cover": (io.BytesIO(b"image"), "cover.jpg"),
            })
            self.assertEqual(response.status_code, 202, response.get_json())
            kwargs = thread.call_args.kwargs
            self.assertIn("--source-declaration=无需声明", kwargs["args"][1][0][2])
            kwargs["args"][0]["temp"].cleanup()

    def test_publish_queue_admin_confirmation_follows_platform_settings(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            def job(platform, action, state, *flags):
                return {
                    "platform": platform, "action": action, "state": state, "code": None,
                    "temp": Mock(name="temp"), "log": deque(),
                    "publish_commands": [(platform, "test", [platform, action, *flags])],
                }

            history = {
                "wechat": job("wechat", "upload-article", "running"),
                "prepare": job("wechat", "upload-article", "queued", "--prepare-only"),
                "done": job("wechat", "upload-article", "finished"),
                "douyin": job("douyin", "upload-video", "queued"),
            }
            for item in history.values():
                item["temp"].name = directory
            endpoint = "/web/video-platform-preferences"
            with patch("sau_web.jobs", history):
                def reminders():
                    return {row["id"] for row in self.client.get("/web/jobs").get_json() if row.get("admin_confirmation")}

                platforms = {row["key"]: row["settings"] for row in self.client.get(endpoint).get_json()["platforms"]}
                self.assertEqual(platforms["wechat"]["admin_confirmation"], "yes")
                self.assertEqual(reminders(), {"wechat"})
                for platform, value in (("wechat", "no"), ("douyin", "yes")):
                    response = self.client.put(f"{endpoint}/{platform}", headers=self.headers,
                                               json={**platforms[platform], "admin_confirmation": value})
                    self.assertEqual(response.status_code, 200)
                self.assertEqual(reminders(), {"douyin"})
                legacy = {key: value for key, value in platforms["douyin"].items() if key != "admin_confirmation"}
                response = self.client.put(f"{endpoint}/douyin", headers=self.headers, json=legacy)
                self.assertEqual(response.get_json()["admin_confirmation"], "yes")

    def test_publish_queue_login_warning_only_applies_to_running_restricted_platforms(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            history = {"batch": {
                "platform": "douyin", "action": "upload-video", "state": "running", "code": None,
                "temp": SimpleNamespace(name=directory), "log": deque(),
                "targets": [{"platform": "douyin", "alias": "one", "state": "running"},
                            {"platform": "kuaishou", "alias": "two", "state": "queued"}],
                "publish_commands": [("douyin", "one", ["douyin", "upload-video"]),
                                     ("kuaishou", "two", ["kuaishou", "upload-video"])],
            }}
            endpoint = "/web/video-platform-preferences"
            with patch("sau_web.jobs", history):
                settings = {row["key"]: row["settings"] for row in self.client.get(endpoint).get_json()["platforms"]}

                def set_multi_device(platform, value):
                    result = self.client.put(f"{endpoint}/{platform}", headers=self.headers,
                                             json={**settings[platform], "multi_device_online": value})
                    self.assertEqual(result.status_code, 200)

                def restricted():
                    return self.client.get("/web/jobs").get_json()[0]["restricted_login_platforms"]

                set_multi_device("kuaishou", "no")
                self.assertEqual(restricted(), [])
                set_multi_device("douyin", "no")
                self.assertEqual(restricted(), ["douyin"])
                set_multi_device("douyin", "yes")
                history["batch"]["targets"][1]["state"] = "running"
                self.assertEqual(restricted(), ["kuaishou"])

    def test_platform_enabled_setting_is_exposed_in_catalog_and_preserved_by_legacy_updates(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            endpoint = "/web/video-platform-preferences"

            def douyin_catalog():
                return next(row for row in self.client.get("/web/catalog").get_json() if row["key"] == "douyin")

            rows = self.client.get(endpoint).get_json()["platforms"]
            settings = next(row["settings"] for row in rows if row["key"] == "douyin")
            self.assertEqual(settings["enabled"], "yes")
            self.assertTrue(douyin_catalog()["enabled"])

            response = self.client.put(f"{endpoint}/douyin", headers=self.headers, json={**settings, "enabled": "no"})
            self.assertEqual(response.status_code, 200)
            self.assertFalse(douyin_catalog()["enabled"])

            legacy_settings = {key: value for key, value in settings.items() if key != "enabled"}
            response = self.client.put(f"{endpoint}/douyin", headers=self.headers, json=legacy_settings)
            self.assertEqual(response.get_json()["enabled"], "no")

            response = self.client.put(f"{endpoint}/douyin", headers=self.headers, json=settings)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(douyin_catalog()["enabled"])

    def test_bilibili_long_article_is_available_and_queues_article_command(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), patch(
            "sau_web.jobs", {},
        ), patch("sau_web.Thread") as thread:
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            (cookies / "bilibili_test.json").touch()
            catalog = self.client.get("/web/catalog").get_json()
            bilibili = next(platform for platform in catalog if platform["key"] == "bilibili")
            action = next(action for action in bilibili["actions"] if action["key"] == "upload-article")
            self.assertNotIn("category", {field["key"] for field in action["fields"]})
            config = {"mode": "article", "platforms": ["bilibili"], "groups": [0],
                      "targets": [["bilibili", "test"]], "title": "测试专栏", "body": "正文", "declare_original": True}
            response = self.client.post("/web/note-batches", headers=self.headers, data={
                "confirmed": "1", "config": json.dumps(config),
            })
            self.assertEqual(response.status_code, 202, response.get_json())
            task, commands = thread.call_args.kwargs["args"][:2]
            self.assertEqual(commands[0][2][:2], ["bilibili", "upload-article"])
            self.assertIn("--originality=original", commands[0][2])
            self.assertNotIn("bilibili_originality", response.get_json())
            task["temp"].cleanup()

    def test_multi_image_note_batch_checks_mode_body_and_images(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), patch(
            "sau_web.jobs", {},
        ), patch("sau_web.Thread") as thread:
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            (cookies / "kuaishou_test.json").touch()
            config = {"mode": "multi", "platforms": ["kuaishou"], "groups": [0],
                      "targets": [["kuaishou", "test"]], "title": "测试标题", "body": "字" * 501}

            def submit(**files):
                return self.client.post("/web/note-batches", headers=self.headers, data={
                    "confirmed": "1", "config": json.dumps(config), **files,
                })

            response = submit()
            self.assertEqual(response.status_code, 400)
            self.assertIn("正文最多 500 字", response.get_json()["error"])
            config["body"] = "字" * 500
            response = submit()
            self.assertEqual(response.status_code, 400)
            self.assertIn("至少上传一张", response.get_json()["error"])
            config["mode"] = "invalid"
            self.assertEqual(submit().status_code, 400)
            thread.assert_not_called()

            config["mode"] = "multi"
            response = submit(images=[(io.BytesIO(b"one"), "one.jpg"), (io.BytesIO(b"two"), "two.png")])
            self.assertEqual(response.status_code, 202, response.get_json())
            job, commands = thread.call_args.kwargs["args"][:2]
            argv = commands[0][2]
            self.assertEqual(argv[:2], ["kuaishou", "upload-note"])
            self.assertIn("--note=" + config["body"], argv)
            index = argv.index("--images")
            self.assertEqual([Path(path).name for path in argv[index + 1:index + 3]], ["one.jpg", "two.png"])
            job["temp"].cleanup()

    def test_long_article_can_submit_wechat_article_and_kuaishou_image_note(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), patch(
            "sau_web.jobs", {},
        ) as jobs, patch("sau_web.Thread"):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            for platform in ("wechat", "kuaishou"):
                (cookies / f"{platform}_test.json").touch()
            config = {"mode": "article", "platforms": ["wechat", "kuaishou"], "groups": [0],
                      "targets": [["wechat", "test"], ["kuaishou", "test"]], "title": "混合投稿",
                      "body": "字" * 501, "html": '<p>短正文</p><img src="images/inline.png">'}

            def submit(**files):
                return self.client.post("/web/note-batches", headers=self.headers, data={
                    "confirmed": "1", "config": json.dumps(config),
                    "cover": (io.BytesIO(b"cover"), "cover.jpg"),
                    "inline_images": (io.BytesIO(b"inline"), "inline.png"),
                    **files,
                })

            response = submit()
            self.assertEqual(response.status_code, 400)
            self.assertIn("正文最多 500 字", response.get_json()["error"])
            config["body"] = "短正文"
            response = submit(images=(io.BytesIO(b"extra"), "extra.png"))
            self.assertEqual(response.status_code, 400)
            self.assertIn("长文模式的图片请添加到正文或封面", response.get_json()["error"])
            response = submit()
            self.assertEqual(response.status_code, 202, response.get_json())
            try:
                argv = {job["platform"]: job["publish_commands"][0][2] for job in jobs.values()}
                article = Path(argv["wechat"][argv["wechat"].index("--content-file") + 1])
                self.assertEqual(argv["wechat"][1], "upload-article")
                self.assertIn('src="images/inline.png"', article.read_text(encoding="utf-8"))
                self.assertTrue((article.parent / "images" / "inline.png").is_file())
                note = argv["kuaishou"]
                self.assertEqual(note[1], "upload-note")
                self.assertIn("--note=短正文", note)
                index = note.index("--images")
                image_args = note[index + 1:]
                self.assertEqual([Path(value).name for value in image_args if Path(value).is_file()],
                                 ["cover.jpg", "inline.png"])
            finally:
                for job in jobs.values():
                    job["temp"].cleanup()

    def test_retry_can_edit_article_body_and_keep_relative_image_attachments(self):
        with TemporaryDirectory() as directory, TemporaryDirectory() as task_dir:
            base = Path(directory)
            (base / "cookies").mkdir()
            (base / "cookies" / "wechat_test.json").touch()
            article = Path(task_dir) / "article"
            article.mkdir()
            source = article / "正文.html"
            source.write_text('<p>原文</p><p><img src="pic.png"></p>', encoding="utf-8")
            (article / "pic.png").write_bytes(b"picture")
            argv = ["wechat", "upload-article", "--account=test", "--title=旧标题", "--content-file", str(source),
                    "--cover", str(article / "pic.png")]
            job = {
                "action": "publish-note", "platform": "wechat", "state": "failed", "code": 1,
                "retry_commands": [("wechat", "test", argv)],
                "targets": [{"platform": "wechat", "alias": "test", "state": "failed"}],
                "log": deque(), "temp": Mock(name="temp"), "title": "旧标题",
            }
            job["temp"].name = task_dir
            endpoint = "/web/jobs/article-job/retry"
            with patch("sau_web.BASE_DIR", base), patch("sau_web.jobs", {"article-job": job}), patch("sau_web.Thread") as thread:
                response = self.client.get(endpoint)
                fields = {field["key"]: field for field in response.get_json()["plans"][0]["fields"]}
                self.assertIn("原文", fields["content_file"]["body"])
                draft = '<p>修改后的文章</p><p><img src="pic.png"></p>'
                response = self.client.post(endpoint, headers=self.headers, data={
                    "config": json.dumps({"plans": [{"body": draft, "values": {"author": "新作者"}}]}),
                })
                self.assertEqual(response.status_code, 202, response.get_json())
                args = thread.call_args.kwargs["args"][1][0][2]
                revised = Path(args[args.index("--content-file") + 1])
                self.assertIn("--author=新作者", args)
                self.assertEqual(revised.read_text(encoding="utf-8"), draft)
                self.assertEqual((revised.parent / "pic.png").read_bytes(), b"picture")
                self.assertIn("原文", source.read_text(encoding="utf-8"))

    def test_video_batch_uses_group_accounts_and_reuses_one_upload(self):
        import json

        with TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "cookies").mkdir()
            for name in ("douyin_alpha.json", "kuaishou_beta.json", "douyin_other.json"):
                (base / "cookies" / name).touch()

            with patch("sau_web.BASE_DIR", base):
                endpoint = "/web/account-maintenance"
                created = self.client.post(endpoint + "/groups", json={"name": "批量"}, headers=self.headers)
                group_id = created.get_json()["id"]
                selected = [("douyin", "alpha"), ("kuaishou", "beta")]
                for platform, alias in selected:
                    response = self.client.put(endpoint + "/membership", json={
                        "platform": platform, "alias": alias, "group_id": group_id,
                    }, headers=self.headers)
                    self.assertEqual(response.status_code, 200)
                config = {
                    "platforms": ["douyin", "kuaishou"], "groups": [group_id],
                    "targets": selected, "shared": {"title": "标题", "collection": "合集"},
                }
                rule_path = "/web/platform-field-rules/kuaishou/upload-video/title"
                rule = {"min": 3, "max": 5, "replacements": [["标题", "替换标题"]], "description": "测试发布规则"}
                self.assertEqual(self.client.put(rule_path, json=rule, headers=self.headers).status_code, 200)
                kuaishou_catalog = next(item for item in self.client.get("/web/catalog").get_json() if item["key"] == "kuaishou")
                video_fields = next(action["fields"] for action in kuaishou_catalog["actions"] if action["key"] == "upload-video")
                self.assertEqual(next(field["customRule"] for field in video_fields if field["key"] == "title"), rule)
                preferences = "/web/video-platform-preferences"
                platforms = {row["key"]: row for row in self.client.get(preferences).get_json()["platforms"]}
                self.assertEqual(platforms["tencent"]["settings"]["originality"], "yes")
                self.assertEqual(platforms["tencent"]["settings"]["multi_device_online"], "no")
                self.assertEqual(platforms["wechat"]["settings"]["multi_device_online"], "yes")
                self.assertEqual(platforms["wechat"]["settings"]["cover_aspect_ratio"], "2.35:1")
                self.assertEqual(platforms["tencent"]["settings"]["cover_aspect_ratio"], "none")
                self.assertEqual(platforms["douyin"]["settings"]["multi_device_online"], "none")
                kuaishou = platforms["kuaishou"]
                self.assertEqual(kuaishou["settings"]["multi_device_online"], "yes")
                self.assertEqual(kuaishou["settings"]["allow_download"], "no")
                self.assertEqual([option["value"] for option in kuaishou["choices"]["author_declaration"]], [
                    "none", "内容为AI生成", "演绎情节，仅供娱乐", "个人观点，仅供参考", "素材来源于网络",
                ])
                settings = {**kuaishou["settings"], "allow_download": "none", "author_declaration": "素材来源于网络"}
                self.assertEqual(self.client.put(
                    preferences + "/kuaishou", json={**settings, "author_declaration": "自定义"}, headers=self.headers,
                ).status_code, 400)
                self.assertEqual(self.client.put(
                    preferences + "/kuaishou", json=settings, headers=self.headers,
                ).get_json(), settings)
                wechat = {**platforms["wechat"]["settings"], "multi_device_online": "no"}
                self.assertEqual(self.client.put(preferences + "/wechat", json=wechat, headers=self.headers).get_json(), wechat)
                legacy = {key: value for key, value in wechat.items()
                          if key not in {"multi_device_online", "cover_aspect_ratio"}}
                self.assertEqual(self.client.put(preferences + "/wechat", json=legacy, headers=self.headers).get_json(), wechat)
                config["publish_overrides"] = {"allow_download": "no", "originality": "yes", "ai_generated": "yes"}

                from cv2 import imencode
                from numpy import zeros

                def data(width=401, height=401):
                    _, cover = imencode(".png", zeros((height, width, 3), dtype="uint8"))
                    return {"config": json.dumps(config), "confirmed": "1",
                            "video": (io.BytesIO(b"video"), "video.mp4"),
                            "cover": (io.BytesIO(cover.tobytes()), "cover.png")}

                with patch("sau_web.execute_cli", side_effect=[0, 1, 0]) as execute:
                    invalid = data()
                    invalid["config"] = json.dumps({**config, "shared": {"title": "短"}})
                    rejected = self.client.post("/web/video-batches", data=invalid, headers=self.headers)
                    self.assertEqual(rejected.status_code, 400)
                    self.assertIn("快手：标题最少 3 字", rejected.get_json()["error"])
                    for width, height in ((400, 401), (401, 400)):
                        rejected = self.client.post("/web/video-batches", data=data(width, height), headers=self.headers)
                        self.assertEqual(rejected.status_code, 400)
                        self.assertIn(f"{width} × {height} px", rejected.get_json()["error"])
                    douyin_only = data(399, 400)
                    douyin_only["config"] = json.dumps({
                        **config, "platforms": ["douyin"], "targets": [["douyin", "alpha"]],
                    })
                    rejected = self.client.post("/web/video-batches", data=douyin_only, headers=self.headers)
                    self.assertEqual(rejected.status_code, 400)
                    self.assertIn("399 × 400 px", rejected.get_json()["error"])
                    execute.assert_not_called()
                    response = self.client.post("/web/video-batches", data=data(), headers=self.headers)
                    self.assertEqual(response.status_code, 202, response.get_json())
                    first, second = response.get_json()
                    self.assertGreater(first["created_at"], 0)
                    url = "/web/jobs/" + second["id"]
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        job = self.client.get(url).get_json()
                        if job["state"] == "failed":
                            break
                        time.sleep(0.01)
                    self.assertEqual(job["state"], "failed")
                    parameters = self.client.get(f"{url}/publish-parameters").get_json()["plans"][0]
                    self.assertEqual(parameters["platform"], "kuaishou")
                    mapped = {field["key"]: field["value"] for field in parameters["fields"]}
                    self.assertEqual(mapped["title"], "替换标题")
                    self.assertEqual(mapped["author_declaration"], "内容为AI生成")
                    self.assertEqual(self.client.get("/web/jobs/" + first["id"]).get_json()["state"], "finished")
                    argv = [call.args[1] for call in execute.call_args_list]
                    self.assertEqual([args[:3] for args in argv],
                                     [["douyin", "upload-video", "--account=alpha"],
                                      ["kuaishou", "upload-video", "--account=beta"]])
                    self.assertEqual(*(Path(args[args.index("--file") + 1]).stat().st_ino for args in argv))
                    self.assertNotEqual(*(args[args.index("--thumbnail") + 1] for args in argv))
                    self.assertIn("--allow-download=no", argv[0])
                    self.assertIn("--title=标题", argv[0])
                    self.assertIn("--title=替换标题", argv[1])
                    self.assertIn("--declaration=内容由AI生成", argv[0])
                    self.assertIn("--author-declaration=内容为AI生成", argv[1])
                    self.assertFalse(any(arg.startswith("--allow-download") for arg in argv[1]))
                    self.assertFalse(any("originality" in arg for args in argv for arg in args))
                    self.assertTrue(job["can_retry"])
                    cover_file = Path(argv[1][argv[1].index("--thumbnail") + 1])
                    self.assertTrue(cover_file.is_file())
                    form = self.client.get(f"{url}/retry").get_json()
                    fields = {field["key"]: field for field in form["plans"][0]["fields"]}
                    self.assertEqual(fields["title"]["value"], "替换标题")
                    self.assertEqual(fields["thumbnail"]["files"], ["cover.png"])
                    invalid_retry = self.client.post(f"{url}/retry", headers=self.headers, data={
                        "config": json.dumps({"plans": [{"values": {"title": "短"}}]}),
                    })
                    self.assertEqual(invalid_retry.status_code, 400)
                    self.assertTrue(self.client.get(url).get_json()["can_retry"])
                    retried = self.client.post(f"{url}/retry", headers=self.headers, data={
                        "config": json.dumps({"plans": [{"values": {"title": "新版作品", "desc": "重新填写的介绍"}}],
                                              "author": "新作者"}),
                        "file.0.file": (io.BytesIO(b"retry-video"), "retry.mp4"),
                    })
                    self.assertEqual(retried.status_code, 202, retried.get_json())
                    self.assertEqual(retried.get_json()["id"], second["id"])
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        job = self.client.get(url).get_json()
                        if job["state"] == "finished":
                            break
                        time.sleep(0.01)
                    self.assertEqual(job["state"], "finished")
                    self.assertEqual(execute.call_count, 3)
                    retried_args = execute.call_args.args[1]
                    self.assertIn("--title=新版作品", retried_args)
                    self.assertIn("--desc=重新填写的介绍", retried_args)
                    self.assertEqual(retried_args[retried_args.index("--thumbnail") + 1], str(cover_file))
                    self.assertEqual(job["author"], "新作者")
                    parameters = self.client.get(f"{url}/publish-parameters").get_json()["plans"][0]
                    mapped = {field["key"]: field["value"] for field in parameters["fields"]}
                    self.assertEqual(mapped["title"], "新版作品")
                    self.assertEqual(mapped["file"], ["retry.mp4"])
                    self.assertEqual(mapped["thumbnail"], ["cover.png"])
                    with self.client.get(f"/web/video-batches/{second['id']}/video") as media:
                        self.assertEqual(media.data, b"retry-video")
                    self.assertTrue(cover_file.exists())  # Completed cards can republish with the original cover.
                    self.assertEqual(self.client.post(f"{url}/retry", headers=self.headers).status_code, 409)
                config["targets"] = [["douyin", "other"], ["kuaishou", "beta"]]
                response = self.client.post("/web/video-batches", data=data(), headers=self.headers)
                self.assertEqual(response.status_code, 400)
                self.assertIn("分组已变化", response.get_json()["error"])

    def test_bilibili_video_batch_passes_originality_and_collection_without_retrying_submitted_video(self):
        from sau_web import run_publish_batch
        from utils.task_diagnostics import POST_PUBLISH_FAILURE

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), \
                patch.dict(jobs, clear=True), patch("sau_web.start_next_publish_batch"):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            (cookies / "bilibili_creator.json").touch()
            endpoint = "/web/collections/workspace"
            source = self.client.post(endpoint + "/platform", headers=self.headers, json={"name": "平台合集"}).get_json()
            self.assertEqual(self.client.put(endpoint + "/mapping", headers=self.headers, json={
                "platform_collection_id": source["id"], "platform": "bilibili", "alias": "creator",
                "kind": "video", "account_collection_name": "账号合集",
            }).status_code, 204)
            config = {
                "platforms": ["bilibili"], "groups": [0], "targets": [["bilibili", "creator"]],
                "platform_collection_id": source["id"], "shared": {"title": "标题", "desc": "简介"},
                "advanced": {"bilibili": {"tid": 249}}, "publish_overrides": {"originality": "yes"},
            }
            response = self.client.post("/web/video-batches", headers=self.headers, data={
                "config": json.dumps(config), "confirmed": "1", "video": (io.BytesIO(b"video"), "video.mp4"),
            })
            self.assertEqual(response.status_code, 202, response.get_json())
            self.assertTrue(response.get_json()["bilibili_originality"])
            self.assertTrue(self.client.get("/web/jobs").get_json()[0]["bilibili_originality"])
            [job] = jobs.values()
            commands = job["commands"]
            self.assertIn("--originality=yes", commands[0][2])
            self.assertIn("--collection=账号合集", commands[0][2])
            with patch("sau_web.execute_cli", return_value=POST_PUBLISH_FAILURE):
                run_publish_batch(job, commands)
            self.assertEqual(job["state"], "failed")
            self.assertNotIn("retry_commands", job)
            self.assertIn("已投稿，归集未完成", "".join(job["log"]))

    def test_wechat_collection_open_redirects_with_resolved_session(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            (cookies / "wechat_creator.json").touch()
            url = "https://mp.weixin.qq.com/cgi-bin/appmsgalbummgr?action=list&token=12345&lang=zh_CN"
            with patch("sau_web.wechat_collection_url", new_callable=AsyncMock, return_value=url) as get_url:
                endpoint = "/web/collections/workspace/wechat/open"
                missing = self.client.get(endpoint, query_string={"account": "missing"})
                self.assertEqual(missing.status_code, 404)
                response = self.client.get(endpoint, query_string={"account": "creator"})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.location, url)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(response.headers["Referrer-Policy"], "no-referrer")
                self.assertEqual(get_url.await_args.args[0].name, "wechat_creator.json")

    def test_collection_workspace_can_record_named_account_collection_from_mapping(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            (cookies / "kuaishou_creator.json").touch()
            endpoint = "/web/collections/workspace"
            source = self.client.post(endpoint + "/platform", headers=self.headers, json={"name": "统一专题"}).get_json()
            link = {"platform_collection_id": source["id"], "platform": "kuaishou", "alias": "creator",
                    "kind": "video", "account_collection_name": " 杨勋03 "}
            self.assertEqual(self.client.put(endpoint + "/mapping", headers=self.headers,
                                             json={**link, "platform_collection_id": source["id"] + 1}).status_code, 404)
            self.assertEqual(self.client.get(endpoint).get_json()["account_collections"], [])
            for _ in range(2):
                self.assertEqual(self.client.put(endpoint + "/mapping", headers=self.headers, json=link).status_code, 204)
            result = self.client.get(endpoint).get_json()
            [account_collection] = result["account_collections"]
            self.assertEqual(account_collection["name"], "杨勋03")
            self.assertEqual(account_collection["kind"], "shared")
            self.assertEqual(result["mappings"][0]["account_collection_id"], account_collection["id"])

    def test_collection_workspace_migrates_names_and_resolves_video_by_account(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), \
                patch.dict(jobs, clear=True), patch("sau_web.start_next_publish_batch"):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            for alias in ("first", "second"):
                (cookies / f"douyin_{alias}.json").touch()
            base = "/web/collections"
            for kind in ("video", "note"):
                response = self.client.post(base, headers=self.headers, json={
                    "kind": kind, "name": "统一专题", "mappings": {"douyin": f"旧合集 {kind}"},
                })
                self.assertEqual(response.status_code, 201)
            endpoint = base + "/workspace"
            workspace = self.client.get(endpoint).get_json()
            [source] = workspace["platform_collections"]
            self.assertEqual(source["name"], "统一专题")
            self.assertEqual({row["kind"] for row in workspace["mappings"]}, {"shared"})
            self.assertEqual(len(workspace["mappings"]), 2)
            self.assertIn("旧合集 note", {row["name"] for row in workspace["account_collections"]})
            response = self.client.post(endpoint + "/account", headers=self.headers, json={
                "platform": "douyin", "alias": "second", "kind": "video", "name": "第二账号专用",
            })
            self.assertEqual(response.status_code, 200, response.get_json())
            account_collection = response.get_json()
            link = {"platform_collection_id": source["id"], "account_collection_id": account_collection["id"],
                    "platform": "douyin", "alias": "second", "kind": "video"}
            self.assertEqual(self.client.put(endpoint + "/mapping", headers=self.headers,
                                             json={**link, "alias": "first"}).status_code, 400)
            self.assertEqual(self.client.put(endpoint + "/mapping", headers=self.headers, json=link).status_code, 204)
            config = {"platforms": ["douyin"], "groups": [0], "platform_collection_id": source["id"],
                      "targets": [["douyin", "first"], ["douyin", "second"]], "shared": {"title": "标题"}}
            response = self.client.post("/web/video-batches", headers=self.headers, data={
                "config": json.dumps(config), "confirmed": "1", "video": (io.BytesIO(b"video"), "video.mp4"),
            })
            self.assertEqual(response.status_code, 202, response.get_json())
            commands = {job["targets"][0]["alias"]: job["commands"][0][2] for job in jobs.values()}
            self.assertIn("--collection=旧合集 video", commands["first"])
            self.assertIn("--collection=第二账号专用", commands["second"])
            self.assertEqual(self.client.delete(f"{endpoint}/account/{account_collection['id']}",
                                                headers=self.headers).status_code, 204)
            self.assertEqual(len(self.client.get(endpoint).get_json()["mappings"]), 1)
            self.assertEqual(self.client.delete(f"{endpoint}/platform/{source['id']}",
                                                headers=self.headers).status_code, 204)
            self.assertEqual(self.client.get(endpoint).get_json()["platform_collections"], [])

    def test_workspace_collection_types_and_shared_mapping(self):
        from sau_web import workspace_video_collection

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            expected = {
                "douyin": ("shared", ["video", "note"]), "kuaishou": ("shared", ["video", "note"]),
                "xiaohongshu": ("shared", ["video", "note"]), "bilibili": ("independent", ["video", "note"]),
                "tencent": ("video", ["video"]), "wechat": ("note", ["note"]), "youtube": ("none", []),
            }
            for platform in expected:
                (cookies / f"{platform}_creator.json").touch()
            catalog = {row["key"]: row for row in self.client.get("/web/catalog").get_json()}
            preferences = {row["key"]: row for row in self.client.get("/web/video-platform-preferences").get_json()["platforms"]}
            for platform, (mode, kinds) in expected.items():
                self.assertEqual(preferences[platform]["collectionType"], mode)
                self.assertEqual(catalog[platform]["collectionType"], mode)
                self.assertEqual(catalog[platform]["collectionKinds"], kinds)
            response = self.client.put("/web/video-platform-preferences/douyin", headers=self.headers,
                                       json={**preferences["douyin"]["settings"], "enabled": "no"})
            self.assertEqual(response.status_code, 200)
            disabled = next(row for row in self.client.get("/web/catalog").get_json() if row["key"] == "douyin")
            self.assertEqual((disabled["collectionType"], disabled["collectionKinds"]), ("none", []))

            endpoint = "/web/collections/workspace"
            source = self.client.post(endpoint + "/platform", headers=self.headers, json={"name": "专题"}).get_json()
            mapping = {"platform_collection_id": source["id"], "alias": "creator"}

            def save(platform, kind, name):
                return self.client.put(endpoint + "/mapping", headers=self.headers, json={
                    **mapping, "platform": platform, "kind": kind, "account_collection_name": name,
                })

            self.assertEqual(save("tencent", "note", "错误类型").status_code, 400)
            self.assertEqual(save("wechat", "video", "错误类型").status_code, 400)
            self.assertEqual(save("youtube", "video", "不支持合集").status_code, 400)
            self.assertEqual(save("kuaishou", "note", "图文设置的合集").status_code, 204)
            self.assertEqual(workspace_video_collection("专题", [("kuaishou", "creator")], [0]),
                             {("kuaishou", "creator"): "图文设置的合集"})
            self.assertEqual(save("kuaishou", "shared", "共用合集").status_code, 204)
            self.assertEqual(save("bilibili", "video", "视频合集").status_code, 204)
            self.assertEqual(save("bilibili", "note", "图文合集").status_code, 204)
            state = self.client.get(endpoint).get_json()
            self.assertEqual({(row["platform"], row["kind"]) for row in state["mappings"]},
                             {("kuaishou", "shared"), ("bilibili", "video"), ("bilibili", "note")})
            self.assertEqual(workspace_video_collection("专题", [("kuaishou", "creator"), ("bilibili", "creator")], [0]),
                             {("kuaishou", "creator"): "共用合集", ("bilibili", "creator"): "视频合集"})
            self.assertEqual(save("kuaishou", "video", None).status_code, 204)
            self.assertFalse(any(row["platform"] == "kuaishou" for row in self.client.get(endpoint).get_json()["mappings"]))

    def test_grouped_platform_collections_and_cross_group_video_publish(self):
        from sau_accounts import record_login

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)), \
                patch.dict(jobs, clear=True), patch("sau_web.start_next_publish_batch"):
            base = Path(directory)
            cookies = base / "cookies"
            cookies.mkdir()
            groups = []
            for alias in ("first", "second"):
                result = self.client.post("/web/account-maintenance/groups", headers=self.headers, json={"name": alias})
                self.assertEqual(result.status_code, 201)
                groups.append(result.get_json()["id"])
                (cookies / f"douyin_{alias}.json").touch()
                record_login(base, "douyin", alias, groups[-1])
            endpoint = "/web/collections/workspace"

            def create_source(group, name="同名专题"):
                return self.client.post(endpoint + "/platform", headers=self.headers, json={"group_id": group, "name": name})

            sources = [create_source(group).get_json() for group in groups]
            self.assertEqual([row["group_id"] for row in sources], groups)
            self.assertNotEqual(sources[0]["id"], sources[1]["id"])
            self.assertEqual(create_source(groups[0]).status_code, 409)
            for source, alias in zip(sources, ("first", "second")):
                mapping = {"platform_collection_id": source["id"], "platform": "douyin", "alias": alias,
                           "kind": "video", "account_collection_name": f"{alias} 合集"}
                other = sources[1] if alias == "first" else sources[0]
                self.assertEqual(self.client.put(endpoint + "/mapping", headers=self.headers,
                                                 json={**mapping, "platform_collection_id": other["id"]}).status_code, 400)
                self.assertEqual(self.client.put(endpoint + "/mapping", headers=self.headers, json=mapping).status_code, 204)

            with patch("sau_web.workspace_member", return_value={"menus": ["/collections"], "group_ids": groups[:1]}):
                visible = self.client.get(endpoint).get_json()
            self.assertEqual(visible["platform_collections"], sources[:1])
            self.assertEqual([row["alias"] for row in visible["mappings"]], ["first"])

            config = {"platforms": ["douyin"], "groups": groups, "platform_collection_name": "同名专题",
                      "targets": [["douyin", "first"], ["douyin", "second"]], "shared": {"title": "标题"}}
            response = self.client.post("/web/video-batches", headers=self.headers, data={
                "config": json.dumps(config), "confirmed": "1", "video": (io.BytesIO(b"video"), "video.mp4"),
            })
            self.assertEqual(response.status_code, 202, response.get_json())
            commands = {job["targets"][0]["alias"]: job["commands"][0][2] for job in jobs.values()}
            self.assertIn("--collection=first 合集", commands["first"])
            self.assertIn("--collection=second 合集", commands["second"])
            source_id = sources[0]["id"]
            self.assertEqual(self.client.delete(f"{endpoint}/platform/{source_id}", headers=self.headers).status_code, 204)
            remaining = self.client.get(endpoint).get_json()
            self.assertEqual(remaining["platform_collections"], sources[1:])
            self.assertEqual([row["alias"] for row in remaining["mappings"]], ["second"])

    def test_migration_distributes_existing_workspace_mappings_by_group(self):
        from sau_accounts import record_login
        from sau_collections import collection_database

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            base = Path(directory)
            (base / "cookies").mkdir()
            groups = {}
            for alias in ("one", "two", "empty"):
                response = self.client.post("/web/account-maintenance/groups", headers=self.headers, json={"name": alias})
                groups[alias] = response.get_json()["id"]
                if alias != "empty":
                    (base / "cookies" / f"douyin_{alias}.json").touch()
                    record_login(base, "douyin", alias, groups[alias])
            with collection_database(base) as connection:
                connection.executescript("""
                    CREATE TABLE platform_collections (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);
                    CREATE TABLE account_collections (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, alias TEXT, kind TEXT, name TEXT,
                        UNIQUE (platform, alias, kind, name)
                    );
                    CREATE TABLE collection_workspace_migrations (name TEXT PRIMARY KEY);
                    INSERT INTO collection_workspace_migrations VALUES ('legacy_collections');
                    INSERT INTO platform_collections VALUES (5, '旧平台合集');
                    INSERT INTO account_collections VALUES (7, 'douyin', 'one', 'shared', '旧账号合集');
                    CREATE TABLE collection_mappings (
                        platform_collection_id INTEGER REFERENCES platform_collections(id) ON DELETE CASCADE,
                        platform TEXT, alias TEXT, kind TEXT, account_collection_id INTEGER
                    );
                    INSERT INTO collection_mappings VALUES (5, 'douyin', 'one', 'video', 7);
                """)
            endpoint = "/web/collections/workspace"
            workspace = self.client.get(endpoint).get_json()
            by_group = {row["group_id"]: row for row in workspace["platform_collections"]}
            self.assertEqual(set(by_group), set(groups.values()))
            self.assertEqual({row["name"] for row in by_group.values()}, {"旧平台合集"})
            self.assertEqual(workspace["mappings"][0]["platform_collection_id"], by_group[groups["one"]]["id"])
            self.assertEqual(workspace["mappings"][0]["account_collection_id"], 7)
            self.assertEqual(self.client.get(endpoint).get_json(), workspace)
            self.assertEqual(self.client.delete(f"/web/account-maintenance/groups/{groups['empty']}",
                                                headers=self.headers).status_code, 200)
            self.assertEqual({row["group_id"] for row in self.client.get(endpoint).get_json()["platform_collections"]},
                             {groups["one"], groups["two"]})

    def test_collection_account_types_follow_platform_support_and_removal_keeps_configuration(self):
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            for platform in ("tencent", "wechat", "bilibili", "xiaohongshu"):
                (cookies / f"{platform}_creator.json").touch()
            endpoint = "/web/collections/accounts"

            def save(platform, kinds):
                return self.client.put(endpoint, json={"platform": platform, "alias": "creator", "kinds": kinds},
                                       headers=self.headers)

            self.assertEqual(save("tencent", ["note"]).status_code, 400)
            self.assertEqual(save("wechat", ["video"]).status_code, 400)
            self.assertEqual(save("tencent", ["video"]).status_code, 200)
            self.assertEqual(save("wechat", ["note"]).status_code, 200)
            self.assertEqual(save("bilibili", ["video", "note"]).status_code, 400)
            self.assertEqual(save("bilibili", ["video"]).status_code, 200)
            self.assertEqual(save("bilibili", ["note"]).get_json()["kinds"], ["note"])
            self.assertEqual(save("xiaohongshu", ["video", "note"]).status_code, 200)
            options = "/web/collections/platform-options"
            response = self.client.put(options + "/video/tencent", json={"names": ["合集"]}, headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(save("tencent", []).status_code, 200)
            self.assertTrue((cookies / "tencent_creator.json").is_file())
            self.assertEqual(self.client.get(options).get_json(),
                             [{"kind": "shared", "platform": "tencent", "names": ["合集"]}])
            self.assertEqual({row["platform"]: row["kinds"] for row in self.client.get(endpoint).get_json()}, {
                "tencent": [], "wechat": ["note"], "bilibili": ["note"], "xiaohongshu": ["video", "note"],
            })

    def test_platform_collection_options_share_legacy_names_except_bilibili(self):
        from sau_collections import collection_database

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            with collection_database(Path(directory)) as connection:
                connection.executemany("INSERT INTO collection_platform_options VALUES (?, ?, ?)", [
                    ("video", "xiaohongshu", json.dumps(["视频合集", "重复合集"])),
                    ("note", "xiaohongshu", json.dumps(["图文合集", "重复合集"])),
                    ("video", "bilibili", json.dumps(["B站视频"])),
                    ("note", "bilibili", json.dumps(["B站图文"])),
                ])
            endpoint = "/web/collections/platform-options"

            def options():
                return {(row["kind"], row["platform"]): row["names"]
                        for row in self.client.get(endpoint).get_json()}

            self.assertEqual(options()[("shared", "xiaohongshu")], ["视频合集", "重复合集", "图文合集"])
            response = self.client.put(endpoint + "/note/xiaohongshu", json={"names": ["共用合集"]},
                                       headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(options()[("shared", "xiaohongshu")], ["共用合集"])
            for kind in ("video", "note"):
                response = self.client.post("/web/collections", json={
                    "kind": kind, "name": "专题", "mappings": {"xiaohongshu": "共用合集", "bilibili": kind},
                }, headers=self.headers)
                self.assertEqual(response.status_code, 201)
            self.assertEqual(self.client.delete(endpoint + "/video/xiaohongshu", headers=self.headers).status_code, 200)
            self.assertEqual(self.client.delete(endpoint + "/note/bilibili", headers=self.headers).status_code, 200)
            self.assertEqual(options(), {("video", "bilibili"): ["B站视频"]})
            mappings = {row["kind"]: row["mappings"] for row in self.client.get("/web/collections").get_json()}
            self.assertEqual(mappings, {"video": {"bilibili": "video"}, "note": {}})

    def test_local_collection_mapping_is_resolved_per_platform_before_queueing(self):
        endpoint = "/web/collections"
        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            targets = [["douyin", "alpha"], ["kuaishou", "beta"], ["youtube", "gamma"]]
            for platform, alias in targets:
                (cookies / f"{platform}_{alias}.json").touch()
            video = {"kind": "video", "name": "专题", "mappings": {"douyin": "抖音专题"}}
            note = {"kind": "note", "name": "专题", "mappings": {"xiaohongshu": "图文专题"}}
            options = endpoint + "/platform-options"
            self.assertEqual(self.client.put(options + "/video/douyin", json={"names": []},
                                             headers=self.headers).status_code, 200)
            self.assertEqual(self.client.put(options + "/video/douyin", json={"names": [" 抖音更新 ", "抖音更新"]},
                                             headers=self.headers).status_code, 200)
            self.assertEqual(self.client.get(options).get_json(),
                             [{"kind": "shared", "platform": "douyin", "names": ["抖音更新"]}])
            saved = self.client.post(endpoint, json=video, headers=self.headers)
            self.assertEqual(saved.status_code, 201)
            collection_id = saved.get_json()["id"]
            note_id = self.client.post(endpoint, json=note, headers=self.headers).get_json()["id"]
            self.assertEqual(self.client.post(endpoint, json=video, headers=self.headers).status_code, 409)
            mappings = {"douyin": "抖音更新", "youtube": "YouTube 播放列表"}
            update = self.client.put(f"{endpoint}/{collection_id}", json={**video, "mappings": mappings},
                                     headers=self.headers)
            self.assertEqual(update.status_code, 200)
            self.assertEqual({row["kind"] for row in self.client.get(endpoint).get_json()}, {"video", "note"})

            def submit(selected_id):
                config = {
                    "platforms": [platform for platform, _ in targets], "groups": [0], "targets": targets,
                    "collection_id": selected_id, "shared": {"collection": "旧参数"},
                    "rows": [{"title": "第一条", "author": " 作者甲 "}, {"title": "第二条"}],
                }
                return self.client.post("/web/video-batches", headers=self.headers, data={
                    "config": json.dumps(config), "confirmed": "1",
                    "video.0": (io.BytesIO(b"video1"), "video1.mp4"),
                    "video.1": (io.BytesIO(b"video2"), "video2.mp4"),
                })

            with patch.dict(jobs, clear=True), patch("sau_web.start_next_publish_batch"):
                try:
                    self.assertEqual(submit(note_id).status_code, 400)
                    response = submit(collection_id)
                    self.assertEqual(response.status_code, 202, response.get_json())
                    submitted = response.get_json()
                    self.assertEqual(submitted[0]["author"], "作者甲")
                    self.assertEqual(len(submitted), 6)
                    self.assertNotIn("author", submitted[3])
                    detail = self.client.get("/web/jobs/" + submitted[0]["id"]).get_json()
                    self.assertEqual(detail["author"], "作者甲")
                    for job in jobs.values():
                        (platform, _, argv), = job["commands"]
                        if platform == "douyin":
                            self.assertIn("--collection=抖音更新", argv)
                        elif platform == "youtube":
                            self.assertIn("--playlist=YouTube 播放列表", argv)
                        else:
                            self.assertFalse(any(arg.startswith("--collection=") for arg in argv))
                    removed = self.client.delete(options + "/video/douyin", headers=self.headers)
                    self.assertEqual(removed.status_code, 200)
                    self.assertEqual(self.client.get(options).get_json(), [])
                    rows = {row["id"]: row for row in self.client.get(endpoint).get_json()}
                    self.assertEqual(rows[collection_id]["mappings"], {"youtube": "YouTube 播放列表"})
                    self.assertEqual(rows[note_id]["mappings"], note["mappings"])
                    self.assertEqual(self.client.delete(f"{endpoint}/{collection_id}", headers=self.headers).status_code, 204)
                    self.assertEqual(submit(collection_id).status_code, 400)
                finally:
                    for job in jobs.values():
                        job["temp"].cleanup()

    def test_video_targets_keep_distinct_media_and_allow_individual_cancellation(self):
        from threading import Event

        started = Event()
        release = Event()
        executed = []

        def execute(_job, argv):
            media = Path(argv[argv.index("--file") + 1]).read_bytes()
            executed.append((argv[0], media))
            if len(executed) == 1:
                started.set()
                release.wait(5)
            return 0

        with TemporaryDirectory() as directory, patch("sau_web.BASE_DIR", Path(directory)):
            cookies = Path(directory) / "cookies"
            cookies.mkdir()
            (cookies / "douyin_test.json").touch()
            (cookies / "kuaishou_test.json").touch()
            with patch("sau_web.execute_cli", side_effect=execute):
                response = self.client.post("/web/video-batches", headers=self.headers, data={
                    "config": json.dumps({
                        "platforms": ["douyin", "kuaishou"], "groups": [0],
                        "targets": [["douyin", "test"], ["kuaishou", "test"]],
                        "rows": [{"title": "第一条", "duration": 2}, {"title": "第二条", "duration": 3}],
                    }),
                    "confirmed": "1",
                    "video.0": (io.BytesIO(b"first-video"), "same-name.mp4"),
                    "video.1": (io.BytesIO(b"second-video"), "same-name.mp4"),
                })
                self.assertEqual(response.status_code, 202, response.get_json())
                first, first_kuaishou, second, second_kuaishou = response.get_json()
                try:
                    self.assertTrue(started.wait(2))
                    for job, expected in ((first, b"first-video"), (first_kuaishou, b"first-video"),
                                          (second, b"second-video"), (second_kuaishou, b"second-video")):
                        self.assertEqual(len(job["targets"]), 1)
                        with self.client.get(f"/web/video-batches/{job['id']}/video") as media:
                            self.assertEqual(media.data, expected)
                    endpoint = f"/web/video-batches/{first['id']}/cancel-target"
                    running = self.client.post(endpoint, headers=self.headers, json={"platform": "douyin", "alias": "test"})
                    self.assertEqual(running.status_code, 409)
                    endpoint = f"/web/video-batches/{first_kuaishou['id']}/cancel-target"
                    cancelled = self.client.post(endpoint, headers=self.headers, json={"platform": "kuaishou", "alias": "test"})
                    self.assertEqual(cancelled.status_code, 200)
                    self.assertEqual(cancelled.get_json()["state"], "cancelled")
                finally:
                    release.set()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    latest = self.client.get(f"/web/jobs/{second_kuaishou['id']}").get_json()
                    if latest["state"] == "finished":
                        break
                    time.sleep(0.01)
                self.assertEqual(latest["state"], "finished")
                self.assertEqual(executed, [
                    ("douyin", b"first-video"), ("douyin", b"second-video"), ("kuaishou", b"second-video"),
                ])

    def test_video_queue_preview_and_cancel_do_not_interrupt_running_task(self):
        import json
        from threading import Event

        first_running = Event()
        release_first = Event()

        def execute(_job, argv):
            if "--title=第一条" in argv:
                first_running.set()
                release_first.wait(5)
            return 0

        with TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "cookies").mkdir()
            (base / "cookies" / "douyin_test.json").touch()
            with patch("sau_web.BASE_DIR", base), patch("sau_web.execute_cli", side_effect=execute) as worker:
                def submit(title):
                    config = {
                        "platforms": ["douyin"], "groups": [0], "targets": [["douyin", "test"]],
                        "duration": 125, "shared": {"title": title},
                    }
                    response = self.client.post("/web/video-batches", data={
                        "config": json.dumps(config), "confirmed": "1",
                        "video": (io.BytesIO(b"preview-data"), "clip.mp4"),
                    }, headers=self.headers)
                    self.assertEqual(response.status_code, 202, response.get_json())
                    return response.get_json()

                first = submit("第一条")
                try:
                    self.assertTrue(first_running.wait(2))
                    second = submit("要取消")
                    third = submit("下一条")
                    self.assertEqual(second["state"], "queued")
                    self.assertEqual(third["state"], "queued")
                    self.assertEqual(worker.call_count, 1)
                    jobs_after_refresh = {job["id"]: job for job in self.client.get("/web/jobs").get_json()}
                    saved = jobs_after_refresh[first["id"]]
                    self.assertEqual((saved["title"], saved["duration"], saved["video_name"]), ("第一条", 125, "clip.mp4"))
                    with self.client.get(
                        f"/web/video-batches/{first['id']}/video", headers={"Range": "bytes=0-3"},
                    ) as response:
                        self.assertEqual(response.status_code, 206)
                        self.assertEqual(response.data, b"prev")
                    self.assertEqual(self.client.post(
                        f"/web/video-batches/{first['id']}/cancel", headers=self.headers,
                    ).status_code, 409)
                    cancelled = self.client.post(f"/web/video-batches/{second['id']}/cancel", headers=self.headers)
                    self.assertEqual(cancelled.get_json()["state"], "cancelled")
                    self.assertEqual(self.client.get(f"/web/video-batches/{second['id']}/video").status_code, 404)
                finally:
                    release_first.set()
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    last = self.client.get(f"/web/jobs/{third['id']}").get_json()
                    if last["state"] == "finished":
                        break
                    time.sleep(0.01)
                self.assertEqual(last["state"], "finished")
                self.assertTrue(last["has_video"])
                with self.client.get(f"/web/video-batches/{third['id']}/video") as media:
                    self.assertEqual(media.status_code, 200)
                    self.assertEqual(media.data, b"preview-data")
                self.assertEqual(worker.call_count, 2)
                self.assertIn("--title=下一条", worker.call_args.args[1])

    def test_grouped_upload_uses_group_names_and_shared_disk_inode(self):
        from sau_accounts import account_database
        from sau_web import GroupedUploadDirectory

        with TemporaryDirectory() as directory:
            base = Path(directory)
            with account_database(base) as connection:
                connection.executemany("INSERT INTO account_groups (name) VALUES (?)", [("运营组",), ("创作者组",)])
            temp = GroupedUploadDirectory(base, [1, 2])
            try:
                first = Path(temp.name) / "video" / "clip.mp4"
                first.parent.mkdir()
                first.write_bytes(b"shared")
                temp.link_other_groups()
                second = base / "uploads" / "创作者组" / Path(temp.name).name / "video" / "clip.mp4"
                self.assertEqual(first.parent.parent.parent.name, "运营组")
                self.assertEqual(first.stat().st_ino, second.stat().st_ino)
                self.assertEqual(second.read_bytes(), b"shared")
            finally:
                temp.cleanup()
            self.assertFalse(first.exists())
            self.assertFalse(second.exists())

    def test_legacy_media_upload_defaults_to_ungrouped_and_can_select_group(self):
        from sau_accounts import account_database

        with TemporaryDirectory() as directory:
            base = Path(directory)
            with account_database(base) as connection:
                connection.execute("INSERT INTO account_groups (name) VALUES ('运营组')")
            with patch("sau_backend.BASE_DIR", base):
                for group_id, folder in ((None, "未分组"), ("1", "运营组")):
                    data = {"file": (io.BytesIO(b"photo"), "cover.png")}
                    if group_id is not None:
                        data["group_id"] = group_id
                    response = self.client.post("/upload", data=data)
                    self.assertEqual(response.status_code, 200, response.get_json())
                    relative = response.get_json()["data"]
                    self.assertEqual(Path(relative).parent.name, folder)
                    self.assertEqual((base / "videoFile" / relative).read_bytes(), b"photo")
                    with self.client.get("/getFile", query_string={"filename": relative}) as retrieved:
                        self.assertEqual(retrieved.data, b"photo")
