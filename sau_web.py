"""Local Web adapter for the current SAU command line."""
from __future__ import annotations

import argparse
from collections import deque
from functools import lru_cache
import json
import os
from pathlib import Path, PurePosixPath
from shutil import rmtree
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from uuid import uuid4
from zipfile import ZipFile

from flask import Blueprint, abort, jsonify, request, send_file

from conf import BASE_DIR
from sau_cli import build_parser
from sau_commands.arguments import existing_file_path
from utils.login_qrcode import WEB_LOGIN_QR_ENV

web = Blueprint("sau_web", __name__, url_prefix="/web")
ROOT = Path(__file__).resolve().parent
ACCOUNT = re.compile(r'[^/\\<>:"|?*\x00-\x1f]{1,80}')
LEGACY_PLATFORM_TYPES = {"xiaohongshu": 1, "tencent": 2, "douyin": 3, "kuaishou": 4}
PLATFORM_NAMES = {
    "article": "文章工具", "douyin": "抖音", "kuaishou": "快手",
    "xiaohongshu": "小红书", "bilibili": "哔哩哔哩", "tencent": "微信视频号",
    "alipay": "支付宝生活号", "weibo": "微博", "hupu": "虎扑",
    "facebook": "Facebook 个人主页", "facebook-page": "Facebook 公共主页",
    "instagram": "Instagram", "youtube": "YouTube", "baijiahao": "百家号",
    "dayu": "大鱼号", "xueqiu": "雪球", "zhihu": "知乎", "wechat": "微信公众号",
}
QR_LOGIN_PLATFORMS = {
    "douyin", "kuaishou", "tencent", "xiaohongshu", "alipay", "weibo", "hupu", "baijiahao",
}
ACTION_NAMES = {
    "login": "登录 / 更新会话", "check": "检查登录状态", "upload-video": "发布视频",
    "upload-note": "发布图文", "upload-article": "发布文章", "verify": "核验作品",
    "delete": "删除作品", "themes": "查看主题", "render": "渲染文章", "setup": "安装渲染依赖",
}
OUTPUTS = {"output": "sau-rendered.html", "result": "result.json"}
ARTIFACTS = ("sau-rendered.html", "article.zip", "result.json")
jobs = {}
jobs_lock = Lock()


class WebArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def subcommands(parser):
    # argparse does not expose a public inspection API for registered arguments.
    return next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))


@lru_cache(maxsize=1)
def command_catalog():
    parser = build_parser(WebArgumentParser)
    platforms = subcommands(parser)
    return parser, {key: subcommands(value) for key, value in platforms.choices.items()}


def fields(parser):
    for action in parser._actions:
        if action.dest != "help":
            yield action


def field_type(action):
    if action.dest == "headless":
        return "browser"
    if isinstance(action, argparse._StoreTrueAction):
        return "checkbox"
    if action.type is existing_file_path or action.dest == "notef":
        return "file"
    if action.type is Path and action.dest in OUTPUTS:
        return "output"
    if action.choices:
        return "select"
    if action.dest == "schedule":
        return "schedule"
    if action.type is int:
        return "number"
    return "text"


def account_name(value):
    return bool(value and value.strip() == value and ACCOUNT.fullmatch(value)
                and value not in {".", ".."} and not value.endswith("."))


@web.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "no-store"
    return response


@web.get("/catalog")
def catalog():
    _, platforms = command_catalog()
    return jsonify([
        {
            "key": platform, "label": PLATFORM_NAMES.get(platform, platform),
            "actions": [
                {
                    "key": key, "label": ACTION_NAMES.get(key, key),
                    "terminalOnly": platform == "bilibili" and key == "login",
                    "webQrLogin": platform in QR_LOGIN_PLATFORMS and key == "login",
                    "help": next((item.help for item in commands._choices_actions if item.dest == key), ""),
                    "groups": [
                        [action.dest for action in group._group_actions]
                        for group in command._mutually_exclusive_groups if group.required
                    ],
                    "fields": [
                        {
                            "key": action.dest, "flag": action.option_strings[0],
                            "kind": field_type(action), "required": action.required,
                            "multiple": action.nargs in {"+", "*"},
                            "choices": list(action.choices or []),
                            "default": None if action.dest == "proxy" else command.get_default(action.dest),
                            "help": (action.help or "").replace("%%", "%"),
                        }
                        for action in fields(command) if action.dest != "overwrite"
                        and not (action.dest == "headless" and action.option_strings == ["--headless"])
                    ],
                }
                for key, command in commands.choices.items()
            ],
        }
        for platform, commands in platforms.items()
    ])


@web.get("/accounts/<platform>")
def accounts(platform):
    if platform not in command_catalog()[1] or platform == "article":
        abort(404)
    prefix = f"{platform}_"
    return jsonify(sorted(
        name for path in (Path(BASE_DIR) / "cookies").glob(f"{prefix}*.json")
        if path.is_file() and not path.is_symlink()
        and account_name(name := path.stem[len(prefix):])
    ))



def legacy_rows(query, parameters=()):
    database = Path(BASE_DIR) / "db" / "database.db"
    if not database.is_file():
        return []
    try:
        with sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True) as connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(query, parameters).fetchall()
    except sqlite3.Error:
        return []


def legacy_path(directory, filename):
    if not filename or Path(filename).name != filename or "\\" in filename:
        return None
    path = Path(BASE_DIR) / directory / filename
    return path if path.is_file() and not path.is_symlink() else None


@web.get("/legacy/materials")
def legacy_materials():
    return jsonify([
        {"id": row["id"], "name": row["filename"]}
        for row in legacy_rows("SELECT id, filename, file_path FROM file_records ORDER BY id DESC")
        if legacy_path("videoFile", row["file_path"])
    ])


@web.route("/legacy/accounts/<platform>", methods=["GET", "POST"])
def legacy_accounts(platform):
    platform_type = LEGACY_PLATFORM_TYPES.get(platform)
    if not platform_type:
        abort(404)
    rows = legacy_rows("SELECT id, userName, filePath FROM user_info WHERE type = ?", (platform_type,))
    if request.method == "GET":
        return jsonify([
            {"id": row["id"], "name": row["userName"]}
            for row in rows if legacy_path("cookiesFile", row["filePath"])
        ])
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("account"), str) or not account_name(body["account"]):
        return jsonify(error="请输入有效的账号别名"), 400
    row = next((row for row in rows if row["id"] == body.get("id")), None)
    source = legacy_path("cookiesFile", row["filePath"]) if row else None
    if source is None:
        return jsonify(error="找不到旧版账号文件"), 404
    try:
        if source.stat().st_size > 5 * 1024 ** 2:
            raise ValueError()
        state = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(state, dict) or not all(isinstance(state.get(key), list) for key in ("cookies", "origins")):
            raise ValueError()
    except (ValueError, OSError):
        return jsonify(error="旧会话格式不兼容，请在工作台重新登录"), 400
    directory = Path(BASE_DIR) / "cookies"
    directory.mkdir(exist_ok=True)
    target = directory / f"{platform}_{body['account']}.json"
    with jobs_lock:
        if any(job["state"] == "running" for job in jobs.values()):
            return jsonify(error="请等待当前任务完成后再迁移账号"), 409
        try:
            with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as output:
                json.dump(state, output, ensure_ascii=False)
        except FileExistsError:
            return jsonify(error="账号别名已存在，请选择其他别名"), 409
        except OSError:
            return jsonify(error="保存会话失败"), 500
    return jsonify(account=body["account"]), 201


def save_file(upload, directory, relative=False):
    name = upload.filename or ""
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or "\\" in name or ":" in name
            or ".." in path.parts or (not relative and len(path.parts) != 1) or not path.name):
        raise ValueError("文件名或相对路径无效")
    target = directory.joinpath(*path.parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as handle:
        upload.save(handle)
    return str(target)


def command_args(platform, operation, command, directory):
    argv = [platform, operation]
    allowed = {action.dest for action in fields(command)} - {"overwrite"}
    metadata = {"platform", "action", "confirmed"}
    if operation == "upload-video":
        metadata.add("legacy_material")
    value_fields = {action.dest for action in fields(command) if field_type(action) not in {"file", "output"}}
    if set(request.form) - (value_fields & allowed) - metadata:
        raise ValueError("含有未知参数")
    upload_fields = {action.dest for action in fields(command) if field_type(action) == "file"}
    if "content_file" in upload_fields:
        upload_fields.add("attachments")
    if set(request.files) - upload_fields:
        raise ValueError("含有未知文件参数")
    name = request.form.get("account")
    if "account" in allowed and not account_name(name):
        raise ValueError("请输入有效的账号别名，不能包含路径字符")
    if name:
        session = Path(BASE_DIR) / "cookies" / f"{platform}_{name}.json"
        if session.is_symlink():
            raise ValueError("会话文件不能是符号链接")
    if operation == "delete" or operation.startswith("upload-"):
        if request.form.get("confirmed") != "1":
            raise ValueError("请确认执行此操作")

    seen = set()
    for action in fields(command):
        key = action.dest
        if key in seen or key == "overwrite":
            continue
        seen.add(key)
        kind = field_type(action)
        flag = action.option_strings[0]
        if kind == "browser":
            browser = request.form.get(key)
            if browser:
                if browser not in {"headed", "headless"}:
                    raise ValueError("浏览器模式无效")
                argv.append(f"--{browser}")
        elif kind == "output":
            output_directory = directory / "article" if key == "output" else directory
            argv.append(f"{flag}={output_directory / OUTPUTS[key]}")
        elif kind == "checkbox":
            if request.form.get(key) == "true":
                argv.append(flag)
        elif kind == "file":
            uploads = request.files.getlist(key)
            if key == "file" and request.form.get("legacy_material"):
                rows = legacy_rows("SELECT file_path FROM file_records WHERE id = ?", (request.form["legacy_material"],))
                path = legacy_path("videoFile", rows[0]["file_path"]) if rows else None
                if uploads or path is None:
                    raise ValueError("请选择一个有效的旧版视频素材")
                argv.extend([flag, str(path)])
            elif uploads:
                if action.nargs not in {"+", "*"} and len(uploads) != 1:
                    raise ValueError(f"{flag} 只接受一个文件")
                if key == "content_file":
                    folder = directory / "article"
                    for upload in request.files.getlist("attachments"):
                        save_file(upload, folder, relative=True)
                else:
                    folder = directory / key
                for index, upload in enumerate(uploads):
                    target = folder if key == "content_file" else folder / str(index)
                    value = save_file(upload, target)
                    if index == 0:
                        argv.append(flag)
                    argv.append(value)
        else:
            values = request.form.getlist(key)
            if values and (values[0] != "" or action.required or key == "proxy"):
                if action.nargs not in {"+", "*"} and len(values) != 1:
                    raise ValueError(f"{flag} 只接受一个值")
                # Attach the first value to its option even when the value starts with '-'.
                argv.append(f"{flag}={values[0]}" if action.nargs not in {"+", "*"} else flag)
                if action.nargs in {"+", "*"}:
                    argv.extend(values)
    if any("\0" in argument for argument in argv):
        raise ValueError("参数包含无效字符")
    return argv


def retain_artifacts(job, code):
    directory = Path(job["temp"].name)
    if code == 0 and job["action"] == "render":
        article_dir = directory / "article"
        output = article_dir / OUTPUTS["output"]
        attachments = job["attachments"]
        if attachments:
            with ZipFile(directory / "article.zip", "w") as archive:
                for file in [OUTPUTS["output"], *attachments]:
                    archive.write(article_dir / file, file)
        else:
            output.rename(directory / output.name)
    for entry in directory.iterdir():
        if entry.is_dir():
            rmtree(entry)


def login_qrcode_path(job):
    return Path(job["temp"].name) / "login-qrcode.png"


def run_job(job, argv):
    environment = os.environ.copy()
    environment.pop(WEB_LOGIN_QR_ENV, None)
    qr_path = login_qrcode_path(job)
    if job["action"] == "login" and job["platform"] in QR_LOGIN_PLATFORMS:
        environment[WEB_LOGIN_QR_ENV] = str(qr_path)
    try:
        with subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "sau_cli.py"), *argv],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", env=environment,
        ) as process:
            with jobs_lock:
                job["log"].append("CLI 已启动，正在初始化平台操作。\n")
            for line in process.stdout:
                with jobs_lock:
                    job["log"].append(line[-4000:])
            code = process.wait()
    except (OSError, ValueError) as exc:
        with jobs_lock:
            job["log"].append(str(exc))
        code = 1
    # Several article commands print the result used by their verify command.
    if code == 0 and job["action"].startswith("upload-"):
        output = "".join(job["log"])
        result_path = Path(job["temp"].name) / "result.json"
        if not result_path.exists():
            for match in reversed(list(re.finditer(r"(?m)^\{", output))):
                try:
                    result, _ = json.JSONDecoder().raw_decode(output[match.start():])
                    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                    break
                except (ValueError, OSError):
                    continue
    try:
        retain_artifacts(job, code)
    except OSError as exc:
        with jobs_lock:
            job["log"].append(f"保存任务文件失败：{exc}")
        code = 1
    with jobs_lock:
        job["code"] = code
        job["state"] = "finished" if code == 0 else "failed"
        if code != 0:
            job["log"].append(f"CLI 已退出，退出码 {code}。\n")
    qr_path.unlink(missing_ok=True)


def snapshot(job_id, job, include_log=True):
    directory = Path(job["temp"].name)
    artifacts = []
    if job["state"] != "running":
        for name in ARTIFACTS:
            if (directory / name).is_file():
                artifacts.append(name)
    response = {
        "id": job_id, "platform": job["platform"], "action": job["action"],
        "state": job["state"], "code": job["code"], "artifacts": artifacts,
    }
    if include_log:
        response["log"] = "".join(job["log"])
        qr_path = login_qrcode_path(job)
        if job["state"] == "running" and qr_path.is_file():
            response["qr_version"] = str(qr_path.stat().st_mtime_ns)
    return response


@web.route("/jobs", methods=["GET", "POST"])
def job_collection():
    if request.method == "GET":
        with jobs_lock:
            return jsonify([snapshot(key, job, include_log=False) for key, job in reversed(jobs.items())])
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    platform = request.form.get("platform")
    operation = request.form.get("action")
    parser, platforms = command_catalog()
    if platform not in platforms or operation not in platforms[platform].choices:
        return jsonify(error="未知的平台或操作"), 400
    if (platform, operation) == ("bilibili", "login"):
        return jsonify(error="请在本机终端运行 sau bilibili login --account 账号别名"), 400
    with jobs_lock:
        if any(job["state"] == "running" for job in jobs.values()):
            return jsonify(error="已有任务运行中，完成后可提交下一项"), 409
    temp = TemporaryDirectory(prefix="sau-web-")
    try:
        argv = command_args(platform, operation, platforms[platform].choices[operation], Path(temp.name))
        parser.parse_args(argv)
    except (ValueError, OSError) as exc:
        temp.cleanup()
        return jsonify(error=str(exc)), 400

    with jobs_lock:
        if any(job["state"] == "running" for job in jobs.values()):
            temp.cleanup()
            return jsonify(error="已有任务运行中，完成后可提交下一项"), 409
        if len(jobs) >= 12:
            jobs.pop(next(iter(jobs)))["temp"].cleanup()
        job_id = uuid4().hex
        job = {
            "platform": platform, "action": operation, "state": "running",
            "code": None, "log": deque(["服务器已接收任务，正在启动 CLI。\n"], maxlen=250), "temp": temp,
            "attachments": [file.filename for file in request.files.getlist("attachments")],
        }
        jobs[job_id] = job
        Thread(target=run_job, args=(job, argv), daemon=True).start()
        return jsonify(snapshot(job_id, job)), 202


@web.get("/jobs/<job_id>")
def job_details(job_id):
    with jobs_lock:
        if job_id not in jobs:
            abort(404)
        return jsonify(snapshot(job_id, jobs[job_id]))


@web.get("/jobs/<job_id>/login-qrcode")
def login_qrcode(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or job["state"] != "running":
            abort(404)
        path = login_qrcode_path(job)
        if not path.is_file():
            abort(404)
        with path.open("rb") as image:
            is_jpeg = image.read(3) == b"\xff\xd8\xff"
        return send_file(path, mimetype="image/jpeg" if is_jpeg else "image/png", conditional=False)


@web.get("/jobs/<job_id>/files/<name>")
def download(job_id, name):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or name not in snapshot(job_id, job)["artifacts"]:
            abort(404)
        directory = Path(job["temp"].name)
        path = directory / name
        return send_file(path, as_attachment=True, download_name=name)
