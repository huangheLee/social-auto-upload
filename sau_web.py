"""Local Web adapter for the current SAU command line."""
from __future__ import annotations

import argparse
import asyncio
from collections import deque
from functools import lru_cache
from hmac import compare_digest
import json
import math
from mimetypes import guess_type
import os
from pathlib import Path, PurePosixPath
from shutil import copytree, rmtree, which
import re
from secrets import token_urlsafe
import signal
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory, mkdtemp
from threading import Event, Lock, Thread
from time import monotonic, time, time_ns
from uuid import uuid4
from zipfile import ZipFile

from flask import Blueprint, Response, abort, current_app, g, has_request_context, jsonify, redirect, request, send_file
from patchright.async_api import Error as PlaywrightError
from werkzeug.exceptions import Forbidden

from conf import BASE_DIR
from sau_cli import build_parser
from sau_collections import (
    COLLECTION_CONTENT_KINDS, collection_database, collection_record, collection_type,
    collection_workspace_database, platform_collection_kind, workspace_mapping_kind,
)
from sau_accounts import (
    CHECK_INTERVAL, LOGIN_GROUP_ENV, account_database, account_group_id, group_folder_names, grouped_cookie_path,
    record_check, record_login, record_login_in_alias_group, resolve_cookie_path, set_cookie_group,
)
from sau_commands.arguments import existing_file_path
from sau_users import user_directory
from uploader.wechat_uploader.session import wechat_collection_url
from utils.article_content import ArticleDocument
from utils.article_render import load_article
from utils.login_qrcode import WEB_LOGIN_QR_ENV
from utils.task_diagnostics import POST_PUBLISH_FAILURE, TASK_DEBUG_ENV, TASK_LOG_LINES, redact_task_output, task_debug_line
from utils.task_storage import TaskDirectory, load_tasks, mark_tasks_deleted, save_tasks
from utils.publish_rules import (
    FIELD_LABELS, DOUYIN_NOTE_DESCRIPTION_MAX, KUAISHOU_NOTE_DESCRIPTION_MAX, effective_field_constraints, field_rule, format_tencent_short_title,
    prepare_publish_fields, validate_publish_fields,
)
from utils.video_cover import VIDEO_COVER_FIELDS, validate_video_cover
from utils.video_platform_options import (
    FIELDS as VIDEO_PLATFORM_FIELDS, LABELS as VIDEO_OPTION_LABELS, MANAGED_ARGUMENTS, NONE,
    apply_video_overrides, field_options, platform_defaults, preference_field_options, publish_arguments,
)
from utils.video_url import download_cover_url, download_video_url
from utils.login_browser_view import (
    LOGIN_BROWSER_ENV, LOGIN_DOMAINS, LOGIN_KEYS, TASK_BROWSER_ENV, TASK_BROWSER_FRAME,
    TASK_BROWSER_HEARTBEAT, TASK_BROWSER_NEXT_FRAME,
)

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
PLATFORM_PRIORITY = {"tencent": 0, "wechat": 1, "douyin": 2, "xiaohongshu": 3, "kuaishou": 4}
WORK_DECLARATION_ZHIHU_VALUES = {
    "无需标注": "内容无需标注",
    "含AI生成内容": "含 AI 生成内容",
    "含虚构演绎内容": "含虚构演绎内容",
    "含营销信息": "内容含营销信息",
    "个人观点，仅供参考": "个人观点仅供参考",
}
QR_LOGIN_PLATFORMS = {
    "douyin", "kuaishou", "tencent", "xiaohongshu", "alipay", "weibo", "hupu", "baijiahao", "bilibili",
}
ACTION_NAMES = {
    "login": "登录 / 更新会话", "check": "检查登录状态", "upload-video": "发布视频",
    "upload-note": "发布图文", "upload-article": "发布文章", "verify": "核验作品",
    "delete": "删除作品", "themes": "查看主题", "render": "渲染文章", "setup": "安装渲染依赖",
}
OUTPUTS = {"output": "sau-rendered.html", "result": "result.json"}
ARTIFACTS = ("sau-rendered.html", "article.zip", "result.json", "note-results.zip")
VIDEO_SHARED_FIELDS = {"account", "file", "thumbnail", "title", "desc", "declaration", "collection"}
jobs = {}
JOB_HISTORY_LIMIT = 12
account_activities = {}
ACCOUNT_ACTIVITY_LIMIT = 40
jobs_lock = Lock()
account_check_lock = Lock()


def register_tasks(history, batch, *, removed=()):
    order = time_ns()
    save_tasks(BASE_DIR, [(job_id, history, order, job) for job_id, job in batch.items()], removed=removed)
    for job_id, job in batch.items():
        job["_storage"] = (job_id, history, order)


def checkpoint_task(job):
    if "_storage" in job:
        save_tasks(BASE_DIR, [(*job["_storage"], job)])


def restore_task_queue():
    with jobs_lock:
        for job_id, history, order, job in load_tasks(BASE_DIR):
            entries = account_activities if history == "account" else jobs
            if job_id in entries:
                continue
            job["_storage"] = (job_id, history, order)
            job["temp"] = TaskDirectory(**job["temp"])
            job["log"] = deque(job["log"], maxlen=TASK_LOG_LINES)
            if "video_path" in job:
                job["video_path"] = Path(job["video_path"])
            if job["state"] == "running":
                job.update(state="failed", code=1)
                for target in job.get("targets", []):
                    if target["state"] in {"queued", "running"}:
                        target["state"] = "failed"
                job["log"].append("服务已重启，任务执行中断。请先到平台确认发布结果。\n")
                checkpoint_task(job)
            entries[job_id] = job
        start_next_publish_batch()


ACCOUNT_ACTION_MENUS = {"login": "/accounts", "check": "/accounts", "upload-video": "/publish-video",
                        "upload-note": "/publish-note", "upload-article": "/publish-note", "publish-note": "/publish-note"}
PUBLISH_REPLAY_HEADER = "X-SAU-Publish-Token"
PUBLISH_REPLAY_SECONDS = 15 * 60
PUBLISH_REPLAY_ENDPOINTS = {"sau_web.submit_video_batch", "sau_web.submit_note_batch"}
PUBLISH_ACTIONS = {"upload-video", "upload-note", "upload-article", "publish-note"}


def workspace_member():
    return getattr(g, "workspace_user", None) if has_request_context() else None


def require_menu(*menus):
    member = workspace_member()
    if member is not None and not set(menus).intersection(member["menus"]):
        abort(403, description="没有此菜单的操作权限")


def require_groups(group_ids):
    member = workspace_member()
    if member is not None and (not isinstance(group_ids, (list, tuple))
                               or any(type(group) is not int or group not in member["group_ids"] for group in group_ids)):
        abort(403, description="没有所选账号分组的权限")


def require_account(platform, alias):
    if workspace_member() is not None:
        require_groups([account_group_id(BASE_DIR, platform, alias)])


def job_visibility(job):
    member = workspace_member()
    if member is None:
        return True
    return ((job.get("origin") == "automatic" or job.get("owner_id") == member["id"])
            and ACCOUNT_ACTION_MENUS.get(job["action"]) in member["menus"]
            and set(job.get("group_ids", [])).issubset(member["group_ids"]))


def job_owner(group_ids):
    member = workspace_member()
    return {"owner_id": member["id"], "group_ids": list(group_ids)} if member is not None else {}


@web.before_request
def enforce_member_endpoints():
    if workspace_member() is None:
        return
    endpoint = request.endpoint.removeprefix("sau_web.")
    permissions = {
        "list_collections": ("/collections", "/publish-video", "/platform-settings"),
        "list_collection_platform_options": ("/collections", "/platform-settings", "/publish-video"),
        "list_collection_accounts": ("/collections",),
        "collection_workspace": ("/collections", "/publish-video", "/publish-note"),
        "open_wechat_collection": ("/collections",),
        "list_author_declaration_mappings": ("/platform-settings", "/author-declarations", "/publish-video", "/publish-note"),
        "list_video_author_declaration_status": ("/author-declarations", "/publish-video"),
        "update_video_author_declaration_status": ("/author-declarations",),
        "save_author_declaration_mappings": ("/platform-settings", "/author-declarations"),
        "update_author_declaration_mapping": ("/platform-settings", "/author-declarations"),
        "list_video_platform_preferences": ("/platform-settings",),
        "save_video_platform_preferences": ("/platform-settings",),
        "accounts": ("/accounts",),
        "edit_account_remark": ("/accounts",),
        "upload_account_session": ("/accounts",),
        "move_account": ("/accounts",),
        "submit_note_batch": ("/publish-note",),
        "import_note_image": ("/publish-note",),
        "stop_note_job": ("/publish-note",),
        "stop_video_job": ("/publish-video",),
        "submit_video_batch": ("/publish-video",),
        "cancel_video_target": ("/publish-video",),
        "preview_batch_video": ("/publish-video",),
        "cancel_login": ("/accounts",),
        "clear_account_jobs": ("/accounts",),
    }
    if endpoint in permissions:
        require_menu(*permissions[endpoint])
    elif endpoint not in {
        "catalog", "account_maintenance", "job_collection", "job_details", "cancel_publish_batch", "retry_publish_job",
        "job_publish_parameters", "job_publish_command", "delete_task",
        "login_qrcode", "task_browser", "login_browser", "download",
    }:
        abort(403, description="此功能需要管理员权限")


@web.errorhandler(403)
def web_forbidden(error):
    return jsonify(error=error.description if error.description != Forbidden.description else "没有操作权限"), 403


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
        if action.dest != "help" and action.help != argparse.SUPPRESS:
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


def collection_platforms(kind):
    _, commands = command_catalog()
    if kind == "note":
        return {key for key, group in commands.items() if {"upload-note", "upload-article"} & group.choices.keys()}
    return {
        key for key, group in commands.items()
        if "upload-video" in group.choices
        and (key in {"bilibili", "xiaohongshu"}
             or any(field.dest in {"collection", "playlist"} for field in fields(group.choices["upload-video"])))
    }


def video_platform_preferences(platforms):
    with account_database(BASE_DIR) as connection:
        stored = {
            row["platform"]: json.loads(row["settings"])
            for row in connection.execute("SELECT platform, settings FROM video_platform_preferences")
        }
    return {
        platform: {
            field: value if (value := stored.get(platform, {}).get(field)) in preference_field_options(platform, field) else default
            for field, default in platform_defaults(platform).items()
        }
        for platform in platforms
    }


@web.get("/video-platform-preferences")
def list_video_platform_preferences():
    platforms = platform_preference_keys()
    preferences = video_platform_preferences(platforms)
    field_labels = {
        "allow_download": {"yes": "有", "no": "无"},
        "originality": {"yes": "有", "no": "无", "none": "无"},
        "admin_confirmation": {"yes": "需要", "no": "不需要"},
        "login_identity_verification": {"yes": "需要", "no": "不需要"},
        "multi_device_online": {"yes": "允许", "no": "不允许", "none": "未设置"},
        "cover_aspect_ratio": {"none": "未设置"},
    }
    return jsonify(
        fields=[{"key": key, "label": label} for key, (label, _) in VIDEO_PLATFORM_FIELDS.items()],
        platforms=[{
            "key": platform, "label": PLATFORM_NAMES.get(platform, platform),
            "collectionType": collection_type(platform),
            "settings": preferences[platform],
            "choices": {
                field: [{"value": value, "label": field_labels.get(field, {}).get(value, VIDEO_OPTION_LABELS.get(value, value))}
                for value in preference_field_options(platform, field)
                        if field != "author_declaration" or value != "none"
                        if field != "originality" or value != "none" or "no" not in preference_field_options(platform, field)]
                for field in VIDEO_PLATFORM_FIELDS
            },
        } for platform in platforms],
    )


def platform_preference_keys():
    _, commands = command_catalog()
    return sorted(
        (key for key, command in commands.items()
         if key != "article" and {"upload-video", "upload-note", "upload-article"} & command.choices.keys()),
        key=platform_priority,
    )


def platform_priority(key):
    return PLATFORM_PRIORITY.get(key, len(PLATFORM_PRIORITY))


@web.put("/video-platform-preferences/<platform>")
def save_video_platform_preferences(platform):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if platform not in platform_preference_keys():
        return jsonify(error="请选择有效的平台"), 400
    body = request.get_json(silent=True)
    previous_fields = VIDEO_PLATFORM_FIELDS.keys() - {
        "enabled", "login_identity_verification", "multi_device_online", "cover_aspect_ratio", "source_declaration",
        "admin_confirmation",
    }
    if (not isinstance(body, dict) or not previous_fields <= body.keys() <= VIDEO_PLATFORM_FIELDS.keys()
            or any(value not in preference_field_options(platform, field) for field, value in body.items())):
        return jsonify(error="请选择有效的平台配置选项"), 400
    if VIDEO_PLATFORM_FIELDS.keys() - body.keys():
        body = {**video_platform_preferences([platform])[platform], **body}
    with account_database(BASE_DIR) as connection:
        connection.execute("""
            INSERT INTO video_platform_preferences (platform, settings) VALUES (?, ?)
            ON CONFLICT (platform) DO UPDATE SET settings = excluded.settings
        """, (platform, json.dumps(body, ensure_ascii=False)))
    return jsonify(body)


@web.get("/collections")
def list_collections():
    with collection_database(BASE_DIR) as connection:
        return jsonify([
            collection_record(row)
            for row in connection.execute("SELECT * FROM collections ORDER BY name, id")
        ])


@web.get("/collections/workspace")
def collection_workspace():
    inventory = account_inventory()
    member = workspace_member()
    with collection_workspace_database(BASE_DIR, inventory) as connection:
        connection.execute("BEGIN")
        visible = set(inventory)
        if member is not None:
            groups = {(row["platform"], row["alias"]): row["group_id"] or 0
                      for row in connection.execute("SELECT platform, alias, group_id FROM account_data.accounts")}
            visible = {account for account in visible if groups.get(account, 0) in member["group_ids"]}
        return jsonify(
            platform_collections=[dict(row) for row in connection.execute(
                "SELECT * FROM platform_collections ORDER BY name, id")
                if member is None or row["group_id"] in member["group_ids"]],
            account_collections=[dict(row) for row in connection.execute(
                "SELECT * FROM account_collections ORDER BY name, id") if (row["platform"], row["alias"]) in visible],
            mappings=[dict(row) for row in connection.execute("""
                SELECT m.* FROM collection_mappings m
                JOIN platform_collections p ON p.id = m.platform_collection_id
                LEFT JOIN account_data.accounts a ON a.platform = m.platform AND a.alias = m.alias
                WHERE p.group_id = COALESCE(a.group_id, 0)
            """) if (row["platform"], row["alias"]) in visible],
        )


@web.get("/collections/workspace/wechat/open")
def open_wechat_collection():
    alias = request.args.get("account")
    if not account_name(alias) or alias not in account_aliases("wechat"):
        abort(404, description="未找到微信公众号账号")
    require_account("wechat", alias)
    try:
        account_file = resolve_cookie_path(BASE_DIR, "wechat", alias)
        url = asyncio.run(wechat_collection_url(account_file))
    except (OSError, ValueError, RuntimeError, PlaywrightError):
        abort(502, description="无法打开公众号合集，请在账号管理中检查公众号登录状态后重试")
    response = redirect(url)
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@web.route("/collections/workspace/<resource>", methods=["POST"])
@web.route("/collections/workspace/<resource>/<int:entry_id>", methods=["PUT", "DELETE"])
def edit_workspace_collection(resource, entry_id=None):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    table = {"platform": "platform_collections", "account": "account_collections"}.get(resource)
    if table is None:
        abort(404)
    inventory = account_inventory()
    body = request.get_json(silent=True) if request.method != "DELETE" else {}
    name = body.get("name") if isinstance(body, dict) else None
    limit = 80 if resource == "platform" else 200
    if request.method != "DELETE" and (
        not isinstance(name, str) or not 1 <= len(name.strip()) <= limit or "\x00" in name
    ):
        return jsonify(error=f"合集名称需为 1–{limit} 个字符"), 400
    try:
        with collection_workspace_database(BASE_DIR, inventory) as connection:
            connection.execute("BEGIN IMMEDIATE")
            if request.method == "DELETE":
                if connection.execute(f"DELETE FROM {table} WHERE id = ?", (entry_id,)).rowcount == 0:
                    abort(404)
                return "", 204
            if entry_id is not None:
                if connection.execute(f"UPDATE {table} SET name = ? WHERE id = ?", (name.strip(), entry_id)).rowcount == 0:
                    abort(404)
            elif resource == "platform":
                group_id = body.get("group_id", 0)
                if type(group_id) is not int or (group_id != 0 and not connection.execute(
                    "SELECT 1 FROM account_data.account_groups WHERE id = ?", (group_id,),
                ).fetchone()):
                    return jsonify(error="请选择有效的账号分组"), 400
                entry_id = connection.execute(
                    "INSERT INTO platform_collections (group_id, name) VALUES (?, ?)", (group_id, name.strip()),
                ).lastrowid
            else:
                platform, alias, kind = body.get("platform"), body.get("alias"), body.get("kind")
                if not isinstance(platform, str) or (platform, alias) not in inventory or workspace_mapping_kind(platform, kind) is None:
                    return jsonify(error="请选择已有账号和该账号支持的合集类型"), 400
                entry_id = connection.execute("""
                    INSERT INTO account_collections (platform, alias, kind, name) VALUES (?, ?, ?, ?)
                """, (platform, alias, platform_collection_kind(kind, platform), name.strip())).lastrowid
            return jsonify(dict(connection.execute(f"SELECT * FROM {table} WHERE id = ?", (entry_id,)).fetchone()))
    except sqlite3.IntegrityError:
        return jsonify(error="同名合集已存在"), 409


@web.put("/collections/workspace/mapping")
def save_workspace_collection_mapping():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="合集映射无效"), 400
    source, target = body.get("platform_collection_id"), body.get("account_collection_id")
    name = body.get("account_collection_name")
    platform, alias, kind = body.get("platform"), body.get("alias"), body.get("kind")
    inventory = account_inventory()
    kind = workspace_mapping_kind(platform, kind) if isinstance(platform, str) else None
    if (type(source) is not int or (target is not None and type(target) is not int)
            or (platform, alias) not in inventory or kind is None):
        return jsonify(error="请选择有效的合集和账号类型"), 400
    if name is not None and (
        target is not None or not isinstance(name, str) or not 1 <= len(name.strip()) <= 200 or "\x00" in name
    ):
        return jsonify(error="请填写 1–200 个字符的账号合集名称"), 400
    with collection_workspace_database(BASE_DIR, inventory) as connection:
        connection.execute("BEGIN IMMEDIATE")
        source_collection = connection.execute("SELECT group_id FROM platform_collections WHERE id = ?", (source,)).fetchone()
        if not source_collection:
            return jsonify(error="平台合集已删除"), 404
        account = connection.execute(
            "SELECT group_id FROM account_data.accounts WHERE platform = ? AND alias = ?", (platform, alias),
        ).fetchone()
        group_id = (account["group_id"] or 0) if account else 0
        if group_id != source_collection["group_id"]:
            return jsonify(error="只能为同一分组的账号设置合集映射"), 400
        key = (source, platform, alias, kind)
        if target is None and name is None:
            connection.execute("""
                DELETE FROM collection_mappings WHERE platform_collection_id = ? AND platform = ? AND alias = ? AND kind = ?
            """, key)
            return "", 204
        account_kind = platform_collection_kind(kind, platform)
        if name is not None:
            details = (platform, alias, account_kind, name.strip())
            connection.execute("""
                INSERT INTO account_collections (platform, alias, kind, name) VALUES (?, ?, ?, ?)
                ON CONFLICT (platform, alias, kind, name) DO NOTHING
            """, details)
            target = connection.execute("""
                SELECT id FROM account_collections WHERE platform = ? AND alias = ? AND kind = ? AND name = ?
            """, details).fetchone()["id"]
        elif not connection.execute("""
            SELECT 1 FROM account_collections WHERE id = ? AND platform = ? AND alias = ? AND kind = ?
        """, (target, platform, alias, account_kind)).fetchone():
            return jsonify(error="请选择该账号对应类型的合集"), 400
        connection.execute("""
            INSERT INTO collection_mappings VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(platform_collection_id, platform, alias, kind) DO UPDATE
            SET account_collection_id = excluded.account_collection_id
        """, (*key, target))
    return "", 204


@web.get("/collections/platform-options")
def list_collection_platform_options():
    with collection_database(BASE_DIR) as connection:
        options = {}
        for row in connection.execute("SELECT * FROM collection_platform_options ORDER BY rowid"):
            platform = row["platform"]
            kind = platform_collection_kind(row["kind"], platform)
            options.setdefault((kind, platform), {}).update(dict.fromkeys(json.loads(row["names"])))
        return jsonify([
            {"kind": kind, "platform": platform, "names": list(names)}
            for (kind, platform), names in options.items()
        ])


@web.get("/collections/accounts")
def list_collection_accounts():
    member = workspace_member()
    groups = None
    if member is not None:
        with account_database(BASE_DIR) as connection:
            groups = {(row["platform"], row["alias"]): row["group_id"] or 0
                      for row in connection.execute("SELECT platform, alias, group_id FROM accounts")}
    with collection_database(BASE_DIR) as connection:
        return jsonify([
            {"platform": row["platform"], "alias": row["alias"], "kinds": json.loads(row["kinds"])}
            for row in connection.execute("SELECT platform, alias, kinds FROM collection_accounts")
            if groups is None or groups.get((row["platform"], row["alias"]), 0) in member["group_ids"]
        ])


@web.put("/collections/accounts")
def save_collection_account():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请选择已有账号和该平台支持的合集类型"), 400
    platform, alias, kinds = body.get("platform"), body.get("alias"), body.get("kinds")
    if (not isinstance(platform, str) or platform not in command_catalog()[1]
            or not isinstance(alias, str) or not account_name(alias)
            or not isinstance(kinds, list) or len(kinds) > 2
            or any(kind not in ("video", "note") or platform not in collection_platforms(kind) for kind in kinds)
            or alias not in account_aliases(platform)):
        return jsonify(error="请选择已有账号和该平台支持的合集类型"), 400
    kinds = list(dict.fromkeys(kinds))
    if platform == "bilibili" and len(kinds) > 1:
        return jsonify(error="哔哩哔哩的合集类型只能选择视频或图文中的一种"), 400
    with collection_database(BASE_DIR) as connection:
        connection.execute("""
            INSERT INTO collection_accounts (platform, alias, kinds) VALUES (?, ?, ?)
            ON CONFLICT (platform, alias) DO UPDATE SET kinds = excluded.kinds
        """, (platform, alias, json.dumps(kinds)))
    return jsonify(platform=platform, alias=alias, kinds=kinds)


@web.get("/author-declaration-mappings")
def list_author_declaration_mappings():
    with collection_database(BASE_DIR) as connection:
        return jsonify({
            row["unified_value"]: json.loads(row["mappings"])
            for row in connection.execute("SELECT unified_value, mappings FROM author_declaration_mappings")
        })


@web.get("/video-author-declaration-status")
def list_video_author_declaration_status():
    with collection_database(BASE_DIR) as connection:
        return jsonify({
            row["unified_value"]: bool(row["enabled"])
            for row in connection.execute("SELECT unified_value, enabled FROM video_author_declaration_status")
        })


@web.put("/video-author-declaration-status")
def update_video_author_declaration_status():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    value = body.get("unified_value") if isinstance(body, dict) else None
    enabled = body.get("enabled") if isinstance(body, dict) else None
    if not isinstance(value, str) or not value.strip() or not isinstance(enabled, bool):
        return jsonify(error="视频创作声明启用状态无效"), 400
    with collection_database(BASE_DIR) as connection:
        connection.execute(
            "INSERT INTO video_author_declaration_status (unified_value, enabled) VALUES (?, ?) "
            "ON CONFLICT (unified_value) DO UPDATE SET enabled = excluded.enabled",
            (value.strip(), int(enabled)),
        )
    return jsonify(unified_value=value.strip(), enabled=enabled)


@web.put("/author-declaration-mappings")
def save_author_declaration_mappings():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or any(
        not isinstance(source, str) or not source.strip() or not isinstance(mapping, dict)
        or any(not isinstance(platform, str) or not isinstance(value, str) for platform, value in mapping.items())
        for source, mapping in body.items()
    ):
        return jsonify(error="作者声明映射格式无效"), 400
    with collection_database(BASE_DIR) as connection:
        connection.execute("DELETE FROM author_declaration_mappings")
        connection.executemany(
            "INSERT INTO author_declaration_mappings (unified_value, mappings) VALUES (?, ?)",
            [(source.strip(), json.dumps(mapping, ensure_ascii=False)) for source, mapping in body.items()],
        )
    return jsonify(body)


@web.put("/author-declaration-mapping")
def update_author_declaration_mapping():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    unified_value = body.get("unified_value") if isinstance(body, dict) else None
    platform = body.get("platform") if isinstance(body, dict) else None
    value = body.get("value") if isinstance(body, dict) else None
    if (not isinstance(unified_value, str) or not unified_value.strip()
            or not isinstance(platform, str) or not platform.strip()
            or not isinstance(value, str)):
        return jsonify(error="作者声明映射格式无效"), 400
    unified_value = unified_value.strip()
    with collection_database(BASE_DIR) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT mappings FROM author_declaration_mappings WHERE unified_value = ?",
            (unified_value,),
        ).fetchone()
        mappings = json.loads(row["mappings"]) if row else {}
        if value:
            mappings[platform] = value
        else:
            mappings.pop(platform, None)
        connection.execute(
            "INSERT INTO author_declaration_mappings (unified_value, mappings) VALUES (?, ?) "
            "ON CONFLICT (unified_value) DO UPDATE SET mappings = excluded.mappings",
            (unified_value, json.dumps(mappings, ensure_ascii=False)),
        )
    return jsonify(unified_value=unified_value, mappings=mappings)


@web.put("/collections/platform-options/<kind>/<platform>")
def save_collection_platform_options(kind, platform):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if kind not in ("video", "note") or platform not in collection_platforms(kind):
        return jsonify(error="请选择支持的平台"), 400
    body = request.get_json(silent=True)
    names = body.get("names") if isinstance(body, dict) else None
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not 1 <= len(name.strip()) <= 200 or "\x00" in name for name in names
    ):
        return jsonify(error="平台合集名称需为 1–200 个字符"), 400
    names = list(dict.fromkeys(name.strip() for name in names))
    option_kind = platform_collection_kind(kind, platform)
    with collection_database(BASE_DIR) as connection:
        if option_kind == "shared":
            connection.execute(
                "DELETE FROM collection_platform_options WHERE platform = ? AND kind <> ?",
                (platform, option_kind),
            )
        connection.execute("""
            INSERT INTO collection_platform_options (kind, platform, names) VALUES (?, ?, ?)
            ON CONFLICT (kind, platform) DO UPDATE SET names = excluded.names
        """, (option_kind, platform, json.dumps(names, ensure_ascii=False)))
    return jsonify(kind=option_kind, platform=platform, names=names)


@web.delete("/collections/platform-options/<kind>/<platform>")
def delete_collection_platform_options(kind, platform):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if kind not in ("video", "note") or platform not in collection_platforms(kind):
        return jsonify(error="请选择支持的平台"), 400
    with collection_database(BASE_DIR) as connection:
        if platform_collection_kind(kind, platform) == "shared":
            connection.execute("DELETE FROM collection_platform_options WHERE platform = ?", (platform,))
            rows = connection.execute("SELECT * FROM collections").fetchall()
        else:
            connection.execute("DELETE FROM collection_platform_options WHERE kind = ? AND platform = ?", (kind, platform))
            rows = connection.execute("SELECT * FROM collections WHERE kind = ?", (kind,)).fetchall()
        for row in rows:
            mappings = collection_record(row)["mappings"]
            if platform in mappings:
                del mappings[platform]
                connection.execute("UPDATE collections SET mappings = ? WHERE id = ?",
                                   (json.dumps(mappings, ensure_ascii=False), row["id"]))
    return jsonify(ok=True)


@web.post("/collections")
@web.put("/collections/<int:collection_id>")
def save_collection(collection_id=None):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="合集信息无效"), 400
    kind, name, mappings = body.get("kind"), body.get("name"), body.get("mappings")
    if (kind not in ("video", "note") or not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 80 or "\x00" in name):
        return jsonify(error="请输入有效的合集类型和名称（1–80 个字符）"), 400
    allowed = collection_platforms(kind)
    if not isinstance(mappings, dict) or any(
        key not in allowed or not isinstance(value, str) or not 1 <= len(value.strip()) <= 200 or "\x00" in value
        for key, value in mappings.items()
    ):
        return jsonify(error="请选择支持的平台并填写平台合集名称（1–200 个字符）"), 400
    name = name.strip()
    mappings = {key: value.strip() for key, value in mappings.items()}
    encoded = json.dumps(mappings, ensure_ascii=False)
    try:
        with collection_database(BASE_DIR) as connection:
            if collection_id is None:
                cursor = connection.execute(
                    "INSERT INTO collections (kind, name, mappings) VALUES (?, ?, ?)", (kind, name, encoded),
                )
                return jsonify(id=cursor.lastrowid, kind=kind, name=name, mappings=mappings), 201
            cursor = connection.execute(
                "UPDATE collections SET name = ?, mappings = ? WHERE id = ? AND kind = ?",
                (name, encoded, collection_id, kind),
            )
            if cursor.rowcount == 0:
                return jsonify(error="合集不存在"), 404
            return jsonify(id=collection_id, kind=kind, name=name, mappings=mappings)
    except sqlite3.IntegrityError:
        return jsonify(error="同类型下已存在同名合集"), 409


@web.delete("/collections/<int:collection_id>")
def delete_collection(collection_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with collection_database(BASE_DIR) as connection:
        if connection.execute("DELETE FROM collections WHERE id = ?", (collection_id,)).rowcount == 0:
            return jsonify(error="合集不存在"), 404
    return "", 204


def video_collection_mappings(collection_id, platforms):
    if collection_id is None:
        return None
    if type(collection_id) is not int:
        raise ValueError("请选择有效的本地视频合集")
    with collection_database(BASE_DIR) as connection:
        row = connection.execute(
            "SELECT * FROM collections WHERE id = ? AND kind = 'video'", (collection_id,),
        ).fetchone()
    if row is None:
        raise ValueError("本地视频合集不存在，请刷新后重新选择")
    mappings = collection_record(row)["mappings"]
    if not isinstance(platforms, list) or not any(
        isinstance(platform, str) and platform in mappings for platform in platforms
    ):
        raise ValueError("所选合集未关联任何当前发布平台")
    return mappings


def workspace_video_collection(selection, targets, groups):
    if type(selection) is not int and (
        not isinstance(selection, str) or not 1 <= len(selection) <= 80 or selection != selection.strip() or "\x00" in selection
    ):
        raise ValueError("请选择有效的平台合集")
    with collection_workspace_database(BASE_DIR, account_inventory()) as connection:
        connection.execute("BEGIN")
        membership = {(row["platform"], row["alias"]): row["group_id"] or 0 for row in connection.execute(
            "SELECT platform, alias, group_id FROM account_data.accounts"
        )}
        requested = {account: membership.get(account, 0) for account in targets}
        target_groups = set(requested.values())
        if not target_groups.issubset(groups):
            raise ValueError("所选账号分组已变化，请刷新后重新确认发布范围")
        if type(selection) is int:
            source = connection.execute("SELECT name, group_id FROM platform_collections WHERE id = ?", (selection,)).fetchone()
            if not source or source["group_id"] not in target_groups:
                raise ValueError("所选分组中没有该平台合集，请刷新后重新选择")
            selection = source["name"]
        source_groups = {row["group_id"] for row in connection.execute(
            "SELECT group_id FROM platform_collections WHERE name = ?", (selection,),
        )}
        if target_groups.isdisjoint(source_groups):
            raise ValueError("所选分组中没有该平台合集，请刷新后重新选择")
        mappings = {
            (row["platform"], row["alias"]): row["name"]
            for row in connection.execute("""
                SELECT m.platform, m.alias, m.kind, p.group_id, c.name FROM collection_mappings m
                JOIN platform_collections p ON p.id = m.platform_collection_id
                JOIN account_collections c ON c.id = m.account_collection_id
                WHERE p.name = ? AND m.kind IN ('video', 'shared')
            """, (selection,))
            if requested.get((row["platform"], row["alias"])) == row["group_id"]
            and row["kind"] == workspace_mapping_kind(row["platform"], "video")
        }
    if not mappings:
        raise ValueError("所选合集未关联任何当前发布账号")
    return mappings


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
    rules = stored_publish_rules()
    preferences = video_platform_preferences(platforms)
    wechat_source = preferences["wechat"]["source_declaration"]
    ordered_platforms = sorted(
        platforms.items(), key=lambda item: platform_priority(item[0]),
    )
    return jsonify([
        {
            "key": platform, "label": PLATFORM_NAMES.get(platform, platform),
            "enabled": preferences[platform]["enabled"] == "yes",
            "collectionType": (mode := collection_type(platform, preferences[platform]["enabled"] == "yes")),
            "collectionKinds": COLLECTION_CONTENT_KINDS[mode],
            "actions": [
                {
                    "key": key, "label": ACTION_NAMES.get(key, key),
                    "webQrLogin": platform in QR_LOGIN_PLATFORMS and key == "login",
                    "webBrowserLogin": platform in LOGIN_DOMAINS and key == "login",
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
                            "default": (wechat_source if platform == "wechat" and action.dest == "source_declaration"
                                        else None if action.dest == "proxy" else command.get_default(action.dest)),
                            "help": (action.help or "").replace("%%", "%"),
                            "label": FIELD_LABELS.get(action.dest, action.dest),
                            "rule": field_rule(platform, key, action.dest, field_type(action)),
                            "constraints": effective_field_constraints(
                                platform, key, action.dest, rules.get((platform, key), {}).get(action.dest, {}),
                            ),
                            "customRule": rules.get((platform, key), {}).get(action.dest, {}),
                        }
                        for action in fields(command) if action.dest not in {"overwrite", "debug"}
                        and not (action.dest == "headless" and action.option_strings == ["--headless"])
                    ],
                }
                for key, command in commands.choices.items()
            ],
        }
        for platform, commands in ordered_platforms
    ])


def stored_publish_rules():
    rules = {}
    with account_database(BASE_DIR) as connection:
        for row in connection.execute("SELECT platform, action, field, rule FROM publish_field_rules"):
            rules.setdefault((row["platform"], row["action"]), {})[row["field"]] = json.loads(row["rule"])
    return rules


@web.put("/platform-field-rules/<platform>/<operation>/<key>")
def save_publish_field_rule(platform, operation, key):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    _, commands = command_catalog()
    if (platform not in commands or operation not in {"upload-video", "upload-note", "upload-article"}
            or operation not in commands[platform].choices):
        abort(404)
    selected = next((action for action in fields(commands[platform].choices[operation]) if action.dest == key), None)
    if selected is None or key == "overwrite":
        abort(404)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.keys() - {"min", "max", "replacements", "description"}:
        return jsonify(error="字段规则无效"), 400
    minimum, maximum = body.get("min"), body.get("max")
    replacements, description = body.get("replacements", []), body.get("description", "")
    if (any(value is not None and (type(value) is not int or not 0 <= value <= 100000) for value in (minimum, maximum))
            or not isinstance(description, str) or len(description) > 1000 or "\0" in description
            or not isinstance(replacements, list) or len(replacements) > 30
            or any(not isinstance(pair, list) or len(pair) != 2 or not pair[0]
                   or any(not isinstance(value, str) or len(value) > 200 or "\0" in value for value in pair)
                   for pair in replacements)):
        return jsonify(error="请检查字数限制、规则说明和替换文本"), 400
    if (minimum is not None or maximum is not None or replacements) and (
            field_type(selected) != "text" or key == "account" or selected.nargs in {"+", "*"}):
        return jsonify(error="字数限制和替换只适用于单值文本字段"), 400
    rule = {"min": minimum, "max": maximum, "replacements": replacements, "description": description.strip()}
    effective = effective_field_constraints(platform, operation, key, rule) or {}
    if "min" in effective and "max" in effective and effective["min"] > effective["max"]:
        return jsonify(error="最短和最长字数与平台内置限制冲突"), 400
    with account_database(BASE_DIR) as connection:
        connection.execute("""
            INSERT INTO publish_field_rules (platform, action, field, rule) VALUES (?, ?, ?, ?)
            ON CONFLICT(platform, action, field) DO UPDATE SET rule = excluded.rule
        """, (platform, operation, key, json.dumps(rule, ensure_ascii=False)))
    return jsonify(rule=rule, constraints=effective or None)


@web.get("/accounts/<platform>")
def accounts(platform):
    if platform not in command_catalog()[1] or platform == "article":
        abort(404)
    aliases = account_aliases(platform)
    member = workspace_member()
    if member is not None:
        aliases = [alias for alias in aliases if account_group_id(BASE_DIR, platform, alias) in member["group_ids"]]
    return jsonify(aliases)


def account_aliases(platform):
    prefix = f"{platform}_"
    directory = Path(BASE_DIR) / "cookies"
    if directory.is_symlink():
        return []
    paths = [*directory.glob(f"{prefix}*.json"), *directory.glob(f"*/{prefix}*.json")]
    return sorted({
        name for path in paths
        if path.is_file() and not path.is_symlink() and not path.parent.is_symlink()
        and not path.name.endswith(".identity.json")
        and account_name(name := path.stem[len(prefix):])
    })


def account_inventory():
    return [(platform, alias) for platform in command_catalog()[1] if platform != "article"
            for alias in account_aliases(platform)]


def migrate_flat_cookies(app):
    for platform, alias in account_inventory():
        if not (Path(BASE_DIR) / "cookies" / f"{platform}_{alias}.json").is_file():
            continue
        try:
            resolve_cookie_path(BASE_DIR, platform, alias)
        except (OSError, ValueError, sqlite3.Error):
            app.logger.warning("无法归档 %s 的会话文件，保留原文件", platform)


@web.get("/account-maintenance")
def account_maintenance():
    with account_database(BASE_DIR) as connection:
        groups = [dict(row) for row in connection.execute("""
            SELECT g.id, g.name, COALESCE(r.remark, '') AS remark
            FROM account_groups AS g LEFT JOIN account_group_remarks AS r ON r.group_id = g.id ORDER BY g.id
        """)]
        states = {
            (row["platform"], row["alias"]): dict(row)
            for row in connection.execute("SELECT * FROM accounts")
        }
        remarks = {
            (row["platform"], row["alias"]): row["remark"]
            for row in connection.execute("SELECT platform, alias, remark FROM account_remarks")
        }
    result = []
    for platform, alias in account_inventory():
        saved = states.get((platform, alias), {})
        result.append({
            "platform": platform, "alias": alias, "group_id": saved.get("group_id") or 0,
            "remark": remarks.get((platform, alias), ""),
            "state": saved.get("state", "unchecked"), "checked_at": saved.get("checked_at"),
        })
    member = workspace_member()
    allowed = member["group_ids"] if member is not None else None
    if allowed is not None:
        groups = [group for group in groups if group["id"] in allowed]
        result = [account for account in result if account["group_id"] in allowed]
    return jsonify(groups=groups, accounts=result, checking=account_check_lock.locked(),
                   allow_ungrouped=allowed is None or 0 in allowed)


@web.put("/account-maintenance/remark")
def edit_account_remark():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请求参数无效"), 400
    platform, alias, remark = (body.get(key) for key in ("platform", "alias", "remark"))
    if (not isinstance(platform, str) or platform not in command_catalog()[1] or platform == "article"
            or not isinstance(alias, str) or alias not in account_aliases(platform)):
        return jsonify(error="账号不存在"), 404
    if not isinstance(remark, str) or len(remark.strip()) > 120 or "\x00" in remark:
        return jsonify(error="备注最多 120 个字符"), 400
    remark = remark.strip()
    with jobs_lock, account_database(BASE_DIR) as connection:
        require_account(platform, alias)
        if remark:
            connection.execute("""
                INSERT INTO account_remarks (platform, alias, remark) VALUES (?, ?, ?)
                ON CONFLICT(platform, alias) DO UPDATE SET remark=excluded.remark
            """, (platform, alias, remark))
        else:
            connection.execute("DELETE FROM account_remarks WHERE platform = ? AND alias = ?", (platform, alias))
    return jsonify(remark=remark)


@web.post("/account-maintenance/groups")
def add_account_group():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True) or {}
    name = body.get("name") if isinstance(body, dict) else None
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or name.strip() == "未分组":
        return jsonify(error="分组名需为 1–60 个字符，不能使用「未分组」"), 400
    remark = body.get("remark", "")
    if not isinstance(remark, str) or len(remark.strip()) > 120 or "\x00" in remark:
        return jsonify(error="分组备注最多 120 个字符"), 400
    name, remark = name.strip(), remark.strip()
    try:
        with account_database(BASE_DIR) as connection:
            cursor = connection.execute("INSERT INTO account_groups (name) VALUES (?)", (name,))
            group_id = cursor.lastrowid
            if remark:
                connection.execute("INSERT INTO account_group_remarks (group_id, remark) VALUES (?, ?)", (group_id, remark))
            return jsonify(id=group_id, name=name, remark=remark), 201
    except sqlite3.IntegrityError:
        return jsonify(error="分组名已存在"), 409


@web.delete("/account-maintenance/groups/<int:group_id>")
def delete_account_group(group_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if group_id == 0:
        return jsonify(error="不能删除「未分组」"), 400
    with jobs_lock, collection_workspace_database(BASE_DIR, account_inventory()) as connection:
        if any(job["state"] in {"queued", "running"} and job.get("group_id") == group_id for job in jobs.values()):
            return jsonify(error="请等待此分组的任务完成后再删除"), 409
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute("""
            DELETE FROM account_data.account_groups WHERE id = ?
            AND NOT EXISTS (SELECT 1 FROM account_data.accounts WHERE group_id = ?)
        """, (group_id, group_id))
        if cursor.rowcount == 0:
            if connection.execute("SELECT 1 FROM account_data.account_groups WHERE id = ?", (group_id,)).fetchone():
                return jsonify(error="分组内还有账号，请先移动账号"), 409
            return jsonify(error="分组不存在"), 404
        connection.execute("DELETE FROM platform_collections WHERE group_id = ?", (group_id,))
    return jsonify(ok=True)


@web.put("/account-maintenance/groups/<int:group_id>/remark")
def edit_group_remark(group_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    remark = body.get("remark") if isinstance(body, dict) else None
    if not isinstance(remark, str) or len(remark.strip()) > 120 or "\x00" in remark:
        return jsonify(error="分组备注最多 120 个字符"), 400
    remark = remark.strip()
    with account_database(BASE_DIR) as connection:
        connection.execute("BEGIN IMMEDIATE")
        if not connection.execute("SELECT 1 FROM account_groups WHERE id = ?", (group_id,)).fetchone():
            return jsonify(error="分组不存在"), 404
        if remark:
            connection.execute("""
                INSERT INTO account_group_remarks (group_id, remark) VALUES (?, ?)
                ON CONFLICT(group_id) DO UPDATE SET remark = excluded.remark
            """, (group_id, remark))
        else:
            connection.execute("DELETE FROM account_group_remarks WHERE group_id = ?", (group_id,))
    return jsonify(remark=remark)


def uploaded_session_json(field):
    upload = request.files.get(field)
    if not upload or not upload.filename.lower().endswith(".json"):
        raise ValueError("请选择 JSON 会话文件")
    return json.loads(upload.read().decode("utf-8-sig"))


def remember_account_activity(platform, alias, action, group_id, origin):
    """Called with jobs_lock held. Keep account checks out of the publish history limit."""
    if len(account_activities) >= ACCOUNT_ACTIVITY_LIMIT:
        oldest = next(key for key, entry in account_activities.items() if entry["state"] != "running")
        mark_tasks_deleted(BASE_DIR, [oldest])
        account_activities.pop(oldest)["temp"].cleanup()
    job_id = uuid4().hex
    job = {
        **job_owner([group_id]), "group_ids": [group_id], "group_id": group_id,
        "platform": platform, "account": alias, "action": action, "origin": origin,
        "state": "running", "code": None, "created_at": time(), "log": deque(maxlen=TASK_LOG_LINES),
        "temp": TaskDirectory.create(BASE_DIR / "db" / "web_task_files", "account-"),
    }
    register_tasks("account", {job_id: job})
    account_activities[job_id] = job
    return job_id, job


@web.post("/account-maintenance/session")
def upload_account_session():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    request.max_content_length = 12 * 1024 ** 2
    platform = request.form.get("platform")
    alias = request.form.get("alias")
    group_id = request.form.get("group_id", type=int)
    replace = request.form.get("replace") == "1"
    if platform not in command_catalog()[1] or platform in {"article", "bilibili"} or not account_name(alias) or group_id is None:
        return jsonify(error="请选择平台和分组，并填写有效的账号别名"), 400
    require_groups([group_id])
    try:
        state = uploaded_session_json("cookie")
        if not isinstance(state, dict) or not all(isinstance(state.get(key), list) for key in ("cookies", "origins")):
            raise ValueError()
        identity = uploaded_session_json("identity") if request.files.get("identity") else None
        if identity is not None and (not isinstance(identity, dict) or not identity):
            raise ValueError()
        if platform in {"dayu", "wechat", "xueqiu", "zhihu"} and identity is None:
            return jsonify(error="此平台需要同时上传相邻的 .identity.json 账号绑定文件"), 400
    except (ValueError, UnicodeError):
        return jsonify(error="会话 JSON 格式无效，请选择 CLI 生成的会话文件"), 400

    with jobs_lock:
        if account_check_lock.locked() or any(job["state"] == "running" for job in jobs.values()):
            return jsonify(error="请等待当前任务完成后再上传会话"), 409
        exists = alias in account_aliases(platform)
        if exists:
            require_account(platform, alias)
        if exists != replace or (exists and account_group_id(BASE_DIR, platform, alias) != group_id):
            return jsonify(error="账号或分组已变化，请刷新后从对应账号行上传"), 409
        job_id, job = remember_account_activity(platform, alias, "login", group_id, "import")
        job["log"].append(task_debug_line("会话 JSON 格式校验通过，正在写入账号分组并登记登录状态。"))
        try:
            target = (resolve_cookie_path(BASE_DIR, platform, alias) if exists
                      else grouped_cookie_path(BASE_DIR, platform, alias, group_id))
            target.parent.mkdir(parents=True, exist_ok=True)
            files = [(target, state)]
            if identity is not None:
                files.append((target.with_suffix(".identity.json"), identity))
            with TemporaryDirectory(prefix=".session-", dir=target.parent) as staging:
                staging = Path(staging)
                updated = []
                try:
                    for destination, value in files:
                        new = staging / destination.name
                        backup = staging / (destination.name + ".bak")
                        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as output:
                            json.dump(value, output, ensure_ascii=False)
                        if destination.exists():
                            os.link(destination, backup)
                        new.replace(destination)
                        updated.append((destination, backup))
                    record_login(BASE_DIR, platform, alias, group_id)
                except (OSError, ValueError, sqlite3.Error):
                    for destination, backup in reversed(updated):
                        if backup.exists():
                            backup.replace(destination)
                        else:
                            destination.unlink(missing_ok=True)
                    raise
        except ValueError as exc:
            job.update(state="failed", code=1)
            job["log"].append(task_debug_line(redact_task_output(str(exc))))
            checkpoint_task(job)
            return jsonify(error=str(exc)), 400
        except (OSError, sqlite3.Error) as exc:
            job.update(state="failed", code=1)
            job["log"].append(task_debug_line(f"保存会话失败 · {type(exc).__name__}，已尝试恢复原会话。"))
            checkpoint_task(job)
            return jsonify(error="保存会话失败"), 500
        job.update(state="finished", code=0)
        job["log"].append(task_debug_line("会话文件和账号记录已保存，等待自动检测登录状态。"))
        checkpoint_task(job)
        activity = snapshot(job_id, job)
    return jsonify(alias=alias, group_id=group_id, state="pending", job=activity), 200 if replace else 201


@web.put("/account-maintenance/membership")
def move_account():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请求参数无效"), 400
    platform, alias, group_id = (body.get(key) for key in ("platform", "alias", "group_id"))
    if not isinstance(platform, str) or platform not in command_catalog()[1] or platform == "article":
        return jsonify(error="平台无效"), 400
    if not isinstance(alias, str) or alias not in account_aliases(platform) or type(group_id) is not int:
        return jsonify(error="账号或分组无效"), 400
    with jobs_lock:
        require_account(platform, alias)
        require_groups([group_id])
        if account_check_lock.locked() or any(job["state"] in {"queued", "running"} for job in jobs.values()):
            return jsonify(error="请等待当前任务完成后再移动账号"), 409
        try:
            with account_database(BASE_DIR) as connection:
                set_cookie_group(BASE_DIR, platform, alias, group_id)
                connection.execute("""
                    INSERT INTO accounts (platform, alias, group_id) VALUES (?, ?, ?)
                    ON CONFLICT(platform, alias) DO UPDATE SET group_id=excluded.group_id
                """, (platform, alias, group_id or None))
        except (ValueError, sqlite3.IntegrityError) as exc:
            return jsonify(error=str(exc)), 400
        except OSError:
            return jsonify(error="移动会话文件失败"), 500
    return jsonify(ok=True)


@web.delete("/account-maintenance/account")
def remove_integrated_account():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="请求参数无效"), 400
    platform, alias = body.get("platform"), body.get("alias")
    if (not isinstance(platform, str) or platform not in command_catalog()[1]
            or platform == "article" or not isinstance(alias, str) or not account_name(alias)):
        return jsonify(error="平台或账号无效"), 400
    with jobs_lock:
        if account_check_lock.locked() or any(job["state"] in {"queued", "running"} for job in jobs.values()):
            return jsonify(error="请等待当前任务完成后再移除账号"), 409
        if alias not in account_aliases(platform):
            return jsonify(error="账号不存在"), 404
        cookies = Path(BASE_DIR) / "cookies"
        filename = f"{platform}_{alias}.json"
        try:
            with TemporaryDirectory(prefix=".removed-account-", dir=cookies) as staging:
                moved = []
                try:
                    with account_database(BASE_DIR) as connection:
                        connection.execute("BEGIN IMMEDIATE")
                        for folder in [cookies, *cookies.iterdir()]:
                            if folder.is_symlink() or not folder.is_dir():
                                continue
                            cookie = folder / filename
                            for path in (cookie, cookie.with_suffix(".identity.json")):
                                if path.is_file() and not path.is_symlink():
                                    target = Path(staging) / str(len(moved))
                                    path.rename(target)
                                    moved.append((path, target))
                        for table in ("accounts", "account_remarks"):
                            connection.execute(f"DELETE FROM {table} WHERE platform = ? AND alias = ?", (platform, alias))
                except (OSError, sqlite3.Error):
                    for path, staged in reversed(moved):
                        staged.rename(path)
                    raise
        except (OSError, sqlite3.Error):
            return jsonify(error="移除账号失败"), 500
    return jsonify(ok=True)


def check_state(code, output):
    if code == 0:
        return "valid"
    return "invalid" if any(line.strip() == "invalid" for line in output.splitlines()) else "error"


def next_account_check():
    inventory = account_inventory()
    with account_database(BASE_DIR) as connection:
        checked = {
            (row["platform"], row["alias"]): (row["state"], row["checked_at"] or 0)
            for row in connection.execute("SELECT platform, alias, state, checked_at FROM accounts")
        }
    now = time()
    due = [item for item in inventory if checked.get(item, ("unchecked", 0))[1] + CHECK_INTERVAL <= now]
    return min(due, key=lambda item: (checked.get(item, ("unchecked", 0))[0] != "pending",
                                     checked.get(item, ("unchecked", 0))[1]), default=None)


def check_account_in_background(platform, alias):
    command = command_catalog()[1][platform].choices["check"]
    argv = [platform, "check", f"--account={alias}"]
    if any("--headless" in action.option_strings for action in fields(command)):
        argv.append("--headless")
    with jobs_lock:
        group_id = account_group_id(BASE_DIR, platform, alias)
        _, job = remember_account_activity(platform, alias, "check", group_id, "automatic")
        job["log"].append(task_debug_line("自动检测已启动，正在加载会话并检查平台登录状态。"))
    output = ""
    detail = ""
    code = 1
    try:
        with subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "sau_cli.py"), *debug_task_arguments(argv)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            start_new_session=os.name == "posix",
            env={**os.environ, TASK_DEBUG_ENV: "1"},
        ) as process:
            try:
                output, _ = process.communicate(timeout=75)
                code = process.returncode
            except subprocess.TimeoutExpired:
                if os.name == "posix":
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                else:
                    process.kill()
                output, _ = process.communicate()
                detail = "自动检测超过 75 秒，浏览器已结束。"
    except OSError as exc:
        detail = f"启动检测进程失败 · {type(exc).__name__}"
    state = "error" if detail else check_state(code, output)
    try:
        record_check(BASE_DIR, platform, alias, state)
    except (OSError, sqlite3.Error):
        detail = "检测已结束，保存账号状态失败。"
        state = "error"
        raise
    finally:
        with jobs_lock:
            job["log"].extend(redact_task_output(line)[-8000:] for line in output.splitlines(keepends=True))
            if detail:
                job["log"].append(task_debug_line(detail))
            result = {"valid": "登录有效", "invalid": "登录失效", "error": "检测出错"}[state]
            job["log"].append(task_debug_line(f"自动检测完成 · {result} · 用时 {time() - job['created_at']:.1f} 秒"))
            job.update(state="finished" if state == "valid" else "failed", code=code if state != "error" else 1)
            checkpoint_task(job)


def start_account_scheduler(app):
    def schedule():
        interval = Event()
        while not interval.wait(5):
            try:
                candidate = next_account_check()
                if not candidate:
                    continue
                with jobs_lock:
                    start_next_publish_batch()
                    if any(job["state"] == "running" for job in jobs.values()) or not account_check_lock.acquire(blocking=False):
                        continue
                try:
                    check_account_in_background(*candidate)
                finally:
                    with jobs_lock:
                        account_check_lock.release()
                        start_next_publish_batch()
            except (OSError, sqlite3.Error):
                app.logger.exception("定时账号检测失败")

    Thread(target=schedule, name="sau-account-check", daemon=True).start()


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


def legacy_path(directory, filename, base=None):
    if not filename or "\\" in filename:
        return None
    relative = PurePosixPath(filename)
    max_parts = 2 if directory in {"videoFile", "cookiesFile"} else 1
    if relative.is_absolute() or ".." in relative.parts or not 1 <= len(relative.parts) <= max_parts:
        return None
    root = Path(BASE_DIR if base is None else base) / directory
    path = root.joinpath(*relative.parts)
    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()):
        return path
    return None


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
    with jobs_lock:
        if account_check_lock.locked() or any(job["state"] == "running" for job in jobs.values()):
            return jsonify(error="请等待当前任务完成后再迁移账号"), 409
        if body["account"] in account_aliases(platform):
            return jsonify(error="账号别名已存在，请选择其他别名"), 409
        try:
            target = grouped_cookie_path(BASE_DIR, platform, body["account"],
                                         account_group_id(BASE_DIR, platform, body["account"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as output:
                json.dump(state, output, ensure_ascii=False)
        except FileExistsError:
            return jsonify(error="账号别名已存在，请选择其他别名"), 409
        except (OSError, ValueError):
            return jsonify(error="保存会话失败"), 500
    return jsonify(account=body["account"]), 201


class GroupedUploadDirectory(TaskDirectory):
    """Stage one copy of task media, with a hard link under each additional group."""

    def __init__(self, base, group_ids):
        self.roots = [base / "uploads" / name for name in group_folder_names(base, group_ids)]
        self.roots[0].mkdir(parents=True, exist_ok=True)
        super().__init__(mkdtemp(prefix="任务-", dir=self.roots[0]))

    def link_other_groups(self):
        source = Path(self.name)
        for root in self.roots[1:]:
            target = root / source.name
            target.mkdir(parents=True, exist_ok=False)
            self.mirrors.append(target)
            for item in source.rglob("*"):
                destination = target / item.relative_to(source)
                if item.is_dir():
                    destination.mkdir(exist_ok=True)
                elif item.is_file():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    os.link(item, destination)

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


def command_args(platform, operation, command, directory, *, account=None):
    argv = [platform, operation]
    allowed = {action.dest for action in fields(command)} - {"overwrite"}
    metadata = {"platform", "action", "confirmed"}
    if operation == "upload-video":
        metadata.add("legacy_material")
    if operation == "login":
        metadata.add("account_group")
    if account is not None:
        metadata.update({"account_group", "publish_account"})
    value_fields = {action.dest for action in fields(command) if field_type(action) not in {"file", "output"}}
    if set(request.form) - (value_fields & allowed) - metadata:
        raise ValueError("含有未知参数")
    upload_fields = {action.dest for action in fields(command) if field_type(action) == "file"}
    if "content_file" in upload_fields:
        upload_fields.add("attachments")
    if set(request.files) - upload_fields:
        raise ValueError("含有未知文件参数")
    name = account if account is not None else request.form.get("account")
    if "account" in allowed and not account_name(name):
        raise ValueError("请输入有效的账号别名，不能包含路径字符")
    if name and "account" in allowed:
        grouped_cookie_path(BASE_DIR, platform, name, account_group_id(BASE_DIR, platform, name))
        if (Path(BASE_DIR) / "cookies" / f"{platform}_{name}.json").is_symlink():
            raise ValueError("会话文件不能是符号链接")
    if operation == "delete" or operation.startswith("upload-"):
        if request.form.get("confirmed") != "1":
            raise ValueError("请确认执行此操作")

    seen = set()
    if operation == "upload-video":
        argv.extend(publish_arguments(platform, video_platform_preferences([platform])[platform]))
    for action in fields(command):
        key = action.dest
        if key in seen or key == "overwrite" or (operation == "upload-video" and key in MANAGED_ARGUMENTS):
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
                    if operation == "upload-video" and key in VIDEO_COVER_FIELDS:
                        validate_video_cover(value, kuaishou=platform == "kuaishou")
                    if index == 0:
                        argv.append(flag)
                    argv.append(value)
        else:
            values = [account] if key == "account" and account is not None else request.form.getlist(key)
            if platform == "wechat" and key == "source_declaration" and not values:
                values = [video_platform_preferences(["wechat"])["wechat"]["source_declaration"]]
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
    if job.get("publish_commands"):
        return  # Retain publish inputs until the task leaves queue history.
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
    video = job.get("video_path")
    video_directory = directory / video.relative_to(directory).parts[0] if (
        video and video.is_relative_to(directory) and job["action"] == "upload-video"
    ) else None
    for entry in directory.iterdir():
        if entry == video_directory:
            continue  # The queue's video link remains usable until the task leaves history.
        if entry.is_dir():
            rmtree(entry)


def login_qrcode_path(job):
    return Path(job["temp"].name) / "login-qrcode.png"


def job_has_browser_preview(job):
    return job["action"] == "publish-note" or job["action"].startswith("upload-")


def debug_task_arguments(argv):
    command = command_catalog()[1][argv[0]].choices[argv[1]]
    if "--debug" not in argv and any("--debug" in action.option_strings for action in fields(command)):
        return [*argv, "--debug"]
    return argv


def execute_cli(job, argv, environment=None):
    preview = job_has_browser_preview(job)
    stoppable = job["action"] in {"login", "publish-note", "upload-note", "upload-article", "upload-video"}
    if stoppable:
        with jobs_lock:
            if job.get("cancel_requested"):
                return -signal.SIGINT
    environment = dict(os.environ if environment is None else environment)
    environment[TASK_DEBUG_ENV] = "1"
    argv = debug_task_arguments(argv)
    started = time()
    if preview:
        environment.pop(LOGIN_BROWSER_ENV, None)
        environment[TASK_BROWSER_ENV] = job["temp"].name
    with jobs_lock:
        job["log"].append(task_debug_line(
            f"已启用调试日志 · {PLATFORM_NAMES.get(argv[0], argv[0])} · {ACTION_NAMES.get(argv[1], argv[1])}"
            f" · {'浏览器画面已启用' if preview else '当前操作无发布画面'}"
        ))
        checkpoint_task(job)
    try:
        with subprocess.Popen(
            [sys.executable, "-u", str(ROOT / "sau_cli.py"), *argv],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", env=environment,
            start_new_session=stoppable and os.name == "posix",
        ) as process:
            with jobs_lock:
                if stoppable:
                    job["cli_process"] = process
                    if job.get("cancel_requested"):
                        stop_job_process(process)
                job["log"].append("CLI 已启动，正在初始化平台操作。\n")
            for line in process.stdout:
                with jobs_lock:
                    job["log"].append(redact_task_output(line)[-8000:])
                    now = monotonic()
                    if now - job.get("_last_log_save", 0) >= 1:
                        checkpoint_task(job)
                        job["_last_log_save"] = now
            code = process.wait()
    except (OSError, ValueError) as exc:
        with jobs_lock:
            job["log"].append(redact_task_output(f"CLI 执行异常（{type(exc).__name__}）：{exc}\n"))
        code = 1
    finally:
        if preview:
            directory = Path(job["temp"].name)
            for name in (TASK_BROWSER_FRAME, TASK_BROWSER_NEXT_FRAME):
                (directory / name).unlink(missing_ok=True)
    with jobs_lock:
        job["log"].append(task_debug_line(f"CLI 执行结束 · 退出码 {code} · 用时 {time() - started:.1f} 秒"))
    return code


def stop_job_process(process):
    try:
        if os.name == "posix":
            process.send_signal(signal.SIGINT)
        else:
            process.terminate()
    except ProcessLookupError:
        return

    def force_stop():
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass

    Thread(target=force_stop, daemon=True).start()


def run_job(job, argv):
    environment = os.environ.copy()
    environment.pop(LOGIN_GROUP_ENV, None)
    environment.pop(WEB_LOGIN_QR_ENV, None)
    environment.pop(LOGIN_BROWSER_ENV, None)
    environment.pop(TASK_BROWSER_ENV, None)
    qr_path = login_qrcode_path(job)
    if job["action"] == "login" and job["platform"] in QR_LOGIN_PLATFORMS:
        environment[WEB_LOGIN_QR_ENV] = str(qr_path)
    if job["action"] == "login" and job["platform"] in LOGIN_DOMAINS:
        environment[LOGIN_BROWSER_ENV] = job["temp"].name
    if job["action"] == "login" and job.get("group_id") is not None:
        environment[LOGIN_GROUP_ENV] = str(job["group_id"])
    if job["action"] in {"login", "check"}:
        route = ("工作台浏览器" if LOGIN_BROWSER_ENV in environment else
                 "客户端扫码" if WEB_LOGIN_QR_ENV in environment else "平台会话")
        with jobs_lock:
            job["log"].append(task_debug_line(
                f"{'准备添加或更新账号' if job['action'] == 'login' else '准备手动检测账号'} · {route}"
            ))
    code = execute_cli(job, argv, environment)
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
    retryable = code not in (0, POST_PUBLISH_FAILURE) and job["action"] in PUBLISH_ACTIONS and not job.get("cancel_requested")
    try:
        if not retryable:
            retain_artifacts(job, code)
    except OSError as exc:
        with jobs_lock:
            job["log"].append(f"保存任务文件失败：{exc}")
        code = 1
    if job.get("account") and job["action"] in {"check", "login"}:
        try:
            if job["action"] == "check":
                state = check_state(code, "".join(job["log"]))
                record_check(BASE_DIR, job["platform"], job["account"], state)
                result = {"valid": "登录有效", "invalid": "登录失效", "error": "检测出错"}[state]
                with jobs_lock:
                    job["log"].append(task_debug_line(f"手动检测结果已保存 · {result}"))
            elif code == 0:
                platform, account, group_id = job["platform"], job["account"], job["group_id"]
                if platform != "tencent" or group_id:
                    record_login(BASE_DIR, platform, account, group_id)
                if platform == "tencent":
                    if group_id:
                        account_file = resolve_cookie_path(BASE_DIR, platform, account)
                    else:
                        account_file = record_login_in_alias_group(BASE_DIR, platform, account)
                    with jobs_lock:
                        job["log"].append(f"视频号登录会话路径：{account_file}\n")
                with jobs_lock:
                    job["log"].append(task_debug_line("账号会话已保存，已登记到账号集成。"))
        except (OSError, ValueError, sqlite3.Error):
            with jobs_lock:
                job["log"].append("会话操作已结束，保存账号维护记录失败。\n")
            if job["action"] == "login":
                code = 1
    try:
        qr_path.unlink(missing_ok=True)
        for name in ("browser.jpg", "browser-next.jpg", "browser-click.json", "browser-click-processing.json",
                     "browser-route", "browser-viewing", "browser-click.tmp", "browser-input-result.json",
                     "browser-input-result.tmp", "browser-unavailable"):
            qr_path.with_name(name).unlink(missing_ok=True)
    except OSError as exc:
        with jobs_lock:
            job["log"].append(f"清理浏览器文件失败：{exc}\n")
    with jobs_lock:
        cancelled = job.get("cancel_requested") and code not in (0, POST_PUBLISH_FAILURE)
        job.pop("cli_process", None)
        job["code"] = code
        job["state"] = "cancelled" if cancelled else ("finished" if code == 0 else "failed")
        if cancelled:
            message = "认证已结束。" if job["action"] == "login" else (
                "视频任务已停止。" if job["action"] == "upload-video" else "图文任务已停止。"
            )
            job["log"].append(message + "\n")
        elif code != 0:
            job["log"].append(f"CLI 已退出，退出码 {code}。\n")
            if retryable:
                job["retry_argv"] = argv
        checkpoint_task(job)
        start_next_publish_batch()


def start_next_publish_batch():
    if account_check_lock.locked() or any(job["state"] == "running" for job in jobs.values()):
        return
    for job in jobs.values():
        if job["state"] == "queued":
            job["state"] = "running"
            checkpoint_task(job)
            if "commands" in job:
                Thread(target=run_publish_batch, args=(job, job["commands"]), daemon=True).start()
            else:
                Thread(target=run_job, args=(job, job["argv"]), daemon=True).start()
            return


def enqueue_tasks(batch):
    needed = max(0, len(jobs) + len(batch) - JOB_HISTORY_LIMIT)
    completed = [job_id for job_id, job in jobs.items() if job["state"] not in {"running", "queued"}]
    if needed > len(completed):
        return False
    removed = completed[:needed]
    register_tasks("queue", batch, removed=removed)
    for job_id in removed:
        jobs.pop(job_id)
    jobs.update(batch)
    return True


def pending_confirmation_platforms(job):
    if job["action"] not in PUBLISH_ACTIONS or job["state"] not in {"queued", "running"}:
        return set()
    if "publish_commands" not in job:
        return {job["platform"]}
    pending = {(target["platform"], target["alias"]) for target in job.get("targets", [])
               if target["state"] in {"queued", "running"}}
    return {platform for platform, alias, argv in job["publish_commands"]
            if argv and "--prepare-only" not in argv
            and ("targets" not in job or (platform, alias) in pending)}


def snapshot(job_id, job, include_log=True, platform_preferences=None):
    directory = Path(job["temp"].name)
    artifacts = []
    if job["state"] not in {"running", "queued"}:
        for name in ARTIFACTS:
            if (directory / name).is_file():
                artifacts.append(name)
    response = {
        "id": job_id, "platform": job["platform"], "action": job["action"],
        "state": job["state"], "code": job["code"], "artifacts": artifacts,
        "created_at": job.get("created_at"),
    }
    if "batch_id" in job:
        response["batch_id"] = job["batch_id"]
    pending = pending_confirmation_platforms(job)
    if pending:
        if platform_preferences is None:
            platform_preferences = video_platform_preferences(pending)
        response["admin_confirmation"] = any(
            platform_preferences[platform]["admin_confirmation"] == "yes" for platform in pending
        )
        if job["state"] == "running":
            running = {target["platform"] for target in job.get("targets", [job]) if target["state"] == "running"}
            response["restricted_login_platforms"] = sorted(
                platform for platform in pending & running
                if platform_preferences[platform].get("multi_device_online") == "no"
            )
    originality = {
        (plan.get("platform"), field.get("value"))
        for plan in job.get("publish_parameters") or []
        for field in plan.get("fields", [])
        if field.get("key") == "originality"
    }
    if ("wechat", "original") in originality:
        response["wechat_originality"] = True
    if job["action"] == "upload-video" and ("bilibili", "yes") in originality:
        response["bilibili_originality"] = True
    if job.get("origin"):
        response["origin"] = job["origin"]
    if job.get("cancel_requested") and job["state"] == "running":
        response["stopping"] = True
    if job["state"] == "failed" and (job.get("retry_commands") or job.get("retry_argv")):
        response["can_retry"] = True
    if job.get("account"):
        response["account"] = job["account"]
        if job["action"] == "login":
            response["group_id"] = job.get("group_id")
    if "targets" in job:
        response["targets"] = [dict(item) for item in job["targets"]]
    if "title" in job:
        response["title"] = job["title"]
    if "video_path" in job:
        response["duration"] = job["duration"]
        response["video_name"] = job["video_path"].name
        response["has_video"] = job["state"] != "cancelled" and job["video_path"].is_file()
        if job.get("author"):
            response["author"] = job["author"]
        if job.get("description"):
            response["description"] = job["description"]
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
            history = [*reversed(jobs.items()), *reversed(account_activities.items())]
            visible = [(key, job) for key, job in history if job_visibility(job)]
            pending = set().union(*(pending_confirmation_platforms(job) for _, job in visible))
            preferences = video_platform_preferences(pending) if pending else {}
            return jsonify([snapshot(key, job, include_log=False, platform_preferences=preferences)
                            for key, job in visible])
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    platform = request.form.get("platform")
    operation = request.form.get("action")
    parser, platforms = command_catalog()
    if platform not in platforms or operation not in platforms[platform].choices:
        return jsonify(error="未知的平台或操作"), 400
    if workspace_member() is not None:
        if operation not in {"login", "check", "upload-video", "upload-note", "upload-article"} or platform == "article":
            abort(403, description="没有执行此任务的权限")
        require_menu(ACCOUNT_ACTION_MENUS[operation])
        if request.form.get("legacy_material"):
            abort(403, description="旧版素材只允许管理员使用")
    group_id = None
    group_publish = operation in {"upload-note", "upload-article"} and "account_group" in request.form
    aliases = request.form.getlist("publish_account") if group_publish else []
    if group_publish:
        group_id = request.form.get("account_group", type=int)
        if group_id is None or not aliases or "account" in request.form:
            return jsonify(error="请选择账号分组并确认发布账号"), 400
    if operation == "login" and request.form.get("account_group") is not None:
        group_id = request.form.get("account_group", type=int)
        if group_id is None:
            return jsonify(error="账号分组无效"), 400
        with account_database(BASE_DIR) as connection:
            if group_id and not connection.execute("SELECT 1 FROM account_groups WHERE id = ?", (group_id,)).fetchone():
                return jsonify(error="账号分组不存在"), 400
    def authorized_job_groups():
        alias = request.form.get("account")
        if group_publish:
            require_groups([group_id])
            return [group_id]
        if operation == "login" and workspace_member() is not None:
            if group_id is None or (platform == "tencent" and group_id == 0):
                abort(403, description="请选择有权限的账号分组")
            require_groups([group_id])
            if alias in account_aliases(platform):
                require_account(platform, alias)
            return [group_id]
        group = account_group_id(BASE_DIR, platform, alias)
        require_groups([group])
        return [group]

    authorized_job_groups()
    with jobs_lock:
        if account_check_lock.locked():
            return jsonify(error="正在自动检查账号，请稍后提交"), 409
        if any(job["state"] == "running" for job in jobs.values()):
            return jsonify(error="已有任务运行中，完成后可提交下一项"), 409
    temp = None
    try:
        if group_publish:
            validate_group_publish(platform, group_id, aliases)
        if request.files:
            group = group_id if group_publish else account_group_id(BASE_DIR, platform, request.form.get("account"))
            temp = GroupedUploadDirectory(BASE_DIR, [group])
        else:
            temp = TaskDirectory.create(BASE_DIR / "db" / "web_task_files", "task-")
        argv = command_args(platform, operation, platforms[platform].choices[operation], Path(temp.name),
                            account=aliases[0] if group_publish else None)
        parsed = parser.parse_args(argv)
        raw_values = vars(parsed)
        rules = stored_publish_rules().get((platform, operation), {}) if operation.startswith("upload-") else {}
        prepared = prepare_publish_fields(platform, operation, raw_values, rules)
        changed = {f"--{key.replace('_', '-')}": value for key, value in prepared.items()
                   if value != raw_values.get(key)}
        argv = [f"{flag}={changed[flag]}" if separator and flag in changed else argument
                for argument in argv for flag, separator, _ in [argument.partition("=")]]
        commands = []
        if len(aliases) > 1:
            account_index = argv.index(f"--account={aliases[0]}")
            commands = [(platform, alias, [*argv[:account_index], f"--account={alias}", *argv[account_index + 1:]])
                        for alias in aliases]
        parameters = None
        if operation in PUBLISH_ACTIONS:
            parameters = [publish_parameter_plan(*item, Path(temp.name)) for item in commands] if commands else [
                publish_parameter_plan(platform, aliases[0] if aliases else request.form.get("account"), argv, Path(temp.name))
            ]
    except (ValueError, OSError) as exc:
        if temp is not None:
            temp.cleanup()
        return jsonify(error=str(exc)), 400

    with jobs_lock:
        try:
            group_ids = authorized_job_groups()
        except Exception:
            temp.cleanup()
            raise
        if account_check_lock.locked():
            temp.cleanup()
            return jsonify(error="正在自动检查账号，请稍后提交"), 409
        if any(job["state"] == "running" for job in jobs.values()):
            temp.cleanup()
            return jsonify(error="已有任务运行中，完成后可提交下一项"), 409
        if group_publish:
            try:
                validate_group_publish(platform, group_id, aliases)
            except ValueError as exc:
                temp.cleanup()
                return jsonify(error=str(exc)), 409
        job_id = uuid4().hex
        job = {
            **job_owner(group_ids),
            "platform": platform, "action": operation, "state": "running",
            "account": request.form.get("account"), "group_id": group_id,
            "created_at": time(),
            "code": None, "log": deque(["服务器已接收任务，正在启动 CLI。\n"], maxlen=TASK_LOG_LINES), "temp": temp,
            "attachments": [file.filename for file in request.files.getlist("attachments")],
        }
        if operation.startswith("upload-") and request.form.get("title"):
            job["title"] = request.form["title"].strip()
        if parameters is not None:
            job["publish_parameters"] = parameters
            job["publish_commands"] = commands or [(platform, aliases[0] if aliases else job["account"], argv)]
        if commands:
            job["targets"] = [{"platform": platform, "alias": alias, "state": "queued"} for alias in aliases]
            job["commands"] = commands
        else:
            job["argv"] = argv
        if not enqueue_tasks({job_id: job}):
            temp.cleanup()
            return jsonify(error="视频排队任务已满"), 409
        if commands:
            Thread(target=run_publish_batch, args=(job, commands), daemon=True).start()
        else:
            Thread(target=run_job, args=(job, argv), daemon=True).start()
        return jsonify(snapshot(job_id, job)), 202


@web.delete("/account-maintenance/jobs")
def clear_account_jobs():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with jobs_lock:
        completed = [(history, job_id) for history in (jobs, account_activities) for job_id, job in history.items()
                     if job["action"] in {"check", "login"} and job_visibility(job)
                     and job["state"] not in {"running", "queued"}]
        mark_tasks_deleted(BASE_DIR, [job_id for _, job_id in completed])
        for history, job_id in completed:
            job = history.pop(job_id)
            try:
                job["temp"].cleanup()
            except OSError:
                current_app.logger.warning("清理账号任务的临时文件失败：%s", job_id)
    return jsonify(removed=[job_id for _, job_id in completed])


@web.delete("/jobs/<job_id>")
def delete_task(job_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job):
            abort(404)
        if job["state"] in {"queued", "running"}:
            return jsonify(error="只能删除已结束的任务"), 409
        mark_tasks_deleted(BASE_DIR, [job_id])
        jobs.pop(job_id)
    return "", 204


def batch_targets(platform_keys, group_ids):
    require_groups(group_ids)
    with account_database(BASE_DIR) as connection:
        existing_groups = {row["id"] for row in connection.execute("SELECT id FROM account_groups")}
        membership = {(row["platform"], row["alias"]): row["group_id"] or 0
                      for row in connection.execute("SELECT platform, alias, group_id FROM accounts")}
    if set(group_ids) - (existing_groups | {0}):
        raise ValueError("有账号分组已不存在，请刷新页面")
    targets = [(platform, alias) for platform in platform_keys for alias in account_aliases(platform)
               if membership.get((platform, alias), 0) in group_ids]
    missing = set(platform_keys) - {platform for platform, _ in targets}
    if missing:
        labels = "、".join(PLATFORM_NAMES.get(key, key) for key in sorted(missing))
        raise ValueError(f"所选分组没有这些平台的账号：{labels}")
    return targets


def selected_batch_targets(platform_keys, group_ids, selected):
    """Validate an explicit account selection against the chosen platforms and groups."""
    eligible = set(batch_targets(platform_keys, group_ids))
    if (not isinstance(selected, list) or not selected
            or not all(isinstance(row, list) and len(row) == 2
                       and all(isinstance(value, str) for value in row) for row in selected)):
        raise ValueError("请选择一个或多个发布账号")
    targets = [tuple(row) for row in selected]
    if len(set(targets)) != len(targets) or not set(targets).issubset(eligible):
        raise ValueError("所选账号已变化，请刷新页面并重新确认发布范围")
    return targets


def validate_group_publish(platform, group_id, aliases):
    current = {alias for _, alias in batch_targets([platform], [group_id])}
    if set(aliases) != current or len(aliases) != len(current):
        raise ValueError("分组账号已变更，请刷新后重新确认发布范围")


def video_batch_commands(parser, commands, config, directory, *, media_suffix="", collection_mappings=None,
                         platform_preferences=None, publish_rules=None):
    keys = config.get("platforms")
    groups = config.get("groups")
    advanced = config.get("advanced", {})
    shared = config.get("shared", {})
    if (not isinstance(keys, list) or not keys or not all(
            isinstance(key, str) and key in commands and "upload-video" in commands[key].choices for key in keys)
            or not isinstance(groups, list) or not groups or not all(type(group) is int for group in groups)
            or not isinstance(advanced, dict) or not isinstance(shared, dict)):
        raise ValueError("请选择有效的平台和账号分组")
    if any(not isinstance(shared.get(field, ""), str) for field in {"title", "desc", "declaration", "collection"}):
        raise ValueError("作品信息无效")
    if not shared.get("title", "").strip():
        raise ValueError("请填写作品标题")
    if platform_preferences is None:
        platform_preferences = apply_video_overrides(
            video_platform_preferences(dict.fromkeys(keys)), config.get("publish_overrides", {}),
        )
    if publish_rules is None:
        publish_rules = stored_publish_rules()
    prepared_values = {}
    for platform in dict.fromkeys(keys):
        settings = advanced.get(platform, {})
        if not isinstance(settings, dict):
            raise ValueError(f"{PLATFORM_NAMES[platform]}平台设置无效")
        try:
            prepared_values[platform] = prepare_publish_fields(
                platform, "upload-video", {**settings, **shared}, publish_rules.get((platform, "upload-video"), {}),
            )
            if not prepared_values[platform]["title"].strip():
                raise ValueError("替换后标题为空")
        except ValueError as exc:
            raise ValueError(f"{PLATFORM_NAMES[platform]}：{exc}") from exc
    targets = selected_batch_targets(list(dict.fromkeys(keys)), groups, config.get("targets"))
    account_mappings = None
    collection_name = config.get("platform_collection_name")
    collection_id = config.get("platform_collection_id")
    if collection_name is not None or collection_id is not None:
        if collection_mappings is not None or (collection_name is not None and collection_id is not None):
            raise ValueError("请选择一个发布合集")
        if collection_name is not None and not isinstance(collection_name, str):
            raise ValueError("请选择有效的平台合集")
        if collection_id is not None and type(collection_id) is not int:
            raise ValueError("请选择有效的平台合集")
        account_mappings = workspace_video_collection(collection_name if collection_name is not None else collection_id, targets, groups)
    video = request.files.get(f"video{media_suffix}")
    uploaded = bool(video and video.filename)
    video_url = config.get("video_url", "")
    if not isinstance(video_url, str) or uploaded == bool(video_url.strip()):
        raise ValueError("请选择上传视频或填写视频直链")
    cover = request.files.get(f"cover{media_suffix}")
    cover_url = config.get("cover_url", "")
    uploaded_cover = bool(cover and cover.filename)
    if not isinstance(cover_url, str) or (uploaded_cover and cover_url.strip()):
        raise ValueError("封面请选择上传文件或填写图片直链")
    cover_path = None
    if uploaded_cover:
        cover_path = save_file(cover, directory / "cover")
    elif cover_url.strip():
        cover_path = download_cover_url(cover_url, directory / "cover")
    if cover_path:
        validate_video_cover(cover_path, kuaishou="kuaishou" in keys)
    video_path = (save_file(video, directory / "video") if uploaded
                  else download_video_url(video_url, directory / "video"))
    by_platform = {}
    account_collection_flags = {}
    for platform in dict.fromkeys(keys):
        selected = commands[platform].choices["upload-video"]
        settings = advanced.get(platform, {})
        specs = {action.dest: action for action in fields(selected)}
        account_collection_flags[platform] = next((specs[key].option_strings[0] for key in ("collection", "playlist")
                                                   if key in specs), None)
        extra = specs.keys() - VIDEO_SHARED_FIELDS
        if not isinstance(settings, dict) or set(settings) - extra:
            raise ValueError(f"{PLATFORM_NAMES[platform]}包含未知选项")
        argv = publish_arguments(platform, platform_preferences[platform])
        for key, action in specs.items():
            if key == "account" or key in MANAGED_ARGUMENTS:
                continue
            flag = action.option_strings[0]
            kind = field_type(action)
            if key == "file":
                argv.extend([flag, video_path])
            elif key == "thumbnail":
                if cover_path:
                    argv.extend([flag, cover_path])
            elif kind == "file":
                upload = request.files.get(f"file.{platform}.{key}")
                if upload and upload.filename:
                    path = save_file(upload, directory / platform / key)
                    if key in VIDEO_COVER_FIELDS:
                        validate_video_cover(path, kuaishou=platform == "kuaishou")
                    argv.extend([flag, path])
            elif kind == "browser":
                browser = settings.get(key)
                if isinstance(browser, str) and browser in {"headless", "headed"}:
                    argv.append(f"--{browser}")
            elif kind == "checkbox":
                if settings.get(key) is True:
                    argv.append(flag)
            elif kind != "output":
                if key in {"collection", "playlist"} and account_mappings is not None:
                    continue
                if key in {"collection", "playlist"} and collection_mappings is not None:
                    value = collection_mappings.get(platform)
                else:
                    value = prepared_values[platform].get(key)
                if isinstance(value, (str, int)) and not isinstance(value, bool) and (value != "" or action.required):
                    argv.append(f"{flag}={value}")
        by_platform[platform] = argv
    result = []
    for platform, alias in targets:
        argv = [platform, "upload-video", f"--account={alias}", *by_platform[platform]]
        if account_mappings and (name := account_mappings.get((platform, alias))) and (flag := account_collection_flags[platform]):
            argv.append(f"{flag}={name}")
        if any("\x00" in value for value in argv):
            raise ValueError("参数包含无效字符")
        try:
            parsed = parser.parse_args(argv)
            validate_publish_fields(platform, "upload-video", vars(parsed))
        except ValueError as exc:
            raise ValueError(f"{PLATFORM_NAMES[platform]}：{exc}") from exc
        result.append((platform, alias, argv))
    return result, Path(video_path)


def video_duration(value, path):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            if math.isfinite(value) and value > 0:
                return value
        except OverflowError:
            pass
    ffprobe = which("ffprobe")
    if not ffprobe:
        return None
    try:
        response = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, check=True, timeout=5,
        )
        duration = float(response.stdout.strip())
        return duration if math.isfinite(duration) and duration > 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def prepare_publish_jobs(job, commands, directories, group_ids):
    """Give each destination its own lifecycle while sharing uploaded file data."""
    source = Path(job["temp"].name)
    prepared = []
    for index, (platform, alias, argv) in enumerate(commands):
        temp = job["temp"]
        if index:
            temp = GroupedUploadDirectory(BASE_DIR, group_ids)
            directories.append(temp)
            copytree(source, temp.name, copy_function=os.link, dirs_exist_ok=True)
        destination = Path(temp.name)
        if argv is not None and index:
            prefix = f"{source}{os.sep}"
            argv = [
                argument.replace(prefix, f"{destination}{os.sep}", 1)
                if argument.startswith(prefix) or argument.partition("=")[2].startswith(prefix)
                else argument
                for argument in argv
            ]
        prepared.append({
            **job, "platform": platform, "temp": temp, "commands": [(platform, alias, argv)],
            "publish_parameters": [publish_parameter_plan(platform, alias, argv, destination)],
            "publish_commands": [(platform, alias, argv)] if argv is not None else [],
            "targets": [{"platform": platform, "alias": alias, "state": "queued"}],
            "log": deque(job["log"], maxlen=job["log"].maxlen),
        })
        if "video_path" in job:
            prepared[-1]["video_path"] = destination / job["video_path"].relative_to(source)
        temp.link_other_groups()
    return prepared


def run_publish_batch(job, commands):
    failures = 0
    executed = 0
    retry_commands = []
    targets = {(target["platform"], target["alias"]): target for target in job["targets"]}
    for platform, alias, argv in commands:
        target = targets[platform, alias]
        with jobs_lock:
            if target["state"] == "cancelled" or job.get("cancel_requested"):
                target["state"] = "cancelled"
                checkpoint_task(job)
                continue
            target["state"] = "running"
            executed += 1
            job["log"].append(f"开始处理 {PLATFORM_NAMES[platform]} · {alias}\n")
            if platform in job.get("skipped_author_declaration_platforms", set()):
                job["log"].append(f"提醒：{PLATFORM_NAMES[platform]} 未设置作者声明，跳过。\n")
            if argv is not None:
                materials = sum(arg in {"--file", "--thumbnail", "--cover", "--images", "--content-file"} for arg in argv)
                job["log"].append(task_debug_line(f"已确认发布账号和平台参数 · 素材字段 {materials} 项"))
            checkpoint_task(job)
        if argv is None:
            with jobs_lock:
                job["log"].append("该平台当前的图文发布入口需要图片，本次正文未发送到该平台。\n")
            code = 1
        else:
            code = execute_cli(job, argv)
        with jobs_lock:
            job.pop("cli_process", None)
            if code not in (0, POST_PUBLISH_FAILURE) and job.get("cancel_requested"):
                target["state"] = "cancelled"
                job["log"].append(f"{PLATFORM_NAMES[platform]} · {alias}：发布已停止。\n")
                checkpoint_task(job)
                continue
            target["state"] = "failed" if code else "finished"
            failures += code != 0
            if code not in (0, POST_PUBLISH_FAILURE) and argv is not None:
                retry_commands.append((platform, alias, argv))
            outcome = "命令完成" if code == 0 else (
                "已投稿，归集未完成" if code == POST_PUBLISH_FAILURE else f"失败（退出码 {code}）"
            )
            job["log"].append(f"{PLATFORM_NAMES[platform]} · {alias}：{outcome}\n")
            checkpoint_task(job)
    try:
        with jobs_lock:
            job["log"].append(task_debug_line("平台命令已退出，正在整理任务结果和素材。"))
        if job["action"] == "publish-note":
            directory = Path(job["temp"].name)
            results = list((directory / "results").glob("*/result.json"))
            if results:
                with ZipFile(directory / "note-results.zip", "w") as archive:
                    for result in results:
                        archive.write(result, result.relative_to(directory / "results"))
        if isinstance(job["temp"], TaskDirectory):
            job["temp"].cleanup_mirrors()
        if not retry_commands or job.get("cancel_requested"):
            retain_artifacts(job, int(bool(failures)))
    except OSError as exc:
        with jobs_lock:
            job["log"].append(f"清理批量任务素材失败：{exc}\n")
    with jobs_lock:
        job["code"] = int(bool(failures)) if executed else None
        if job.get("cancel_requested") or not executed:
            job["state"] = "cancelled"
        else:
            job["state"] = "failed" if any(target["state"] == "failed" for target in job["targets"]) else "finished"
            if retry_commands:
                job["retry_commands"] = retry_commands
        if job["state"] == "failed":
            job["code"] = 1
        checkpoint_task(job)
        start_next_publish_batch()


def note_publish_operation(platform, mode):
    if mode == "article" and "upload-article" in platform.choices:
        return "upload-article"
    if "upload-note" in platform.choices:
        return "upload-note"
    if mode is None and "upload-article" in platform.choices:
        return "upload-article"
    return None


def note_batch_commands(parser, catalog, config, directory):
    keys = config["platforms"]
    groups = config["groups"]
    title = config.get("title")
    body = config.get("body", "")
    html = config.get("html", "")
    advanced = config.get("advanced", {})
    mode = config.get("mode")
    if mode not in (None, "multi", "article"):
        raise ValueError("请选择有效的图文发布模式")
    if "declare_original" in config and type(config["declare_original"]) is not bool:
        raise ValueError("原创声明状态无效")
    if "declare_ai_generated" in config and type(config["declare_ai_generated"]) is not bool:
        raise ValueError("AI生成声明状态无效")
    if (not isinstance(title, str) or not title.strip() or not isinstance(body, str)
            or not isinstance(html, str) or not isinstance(advanced, dict)):
        raise ValueError("请填写有效的图文标题和正文")
    if (not isinstance(keys, list) or not keys or not all(
            isinstance(key, str) and key in catalog for key in keys)):
        raise ValueError("请选择支持图文发布的平台")
    operations = {key: note_publish_operation(catalog[key], mode) for key in keys}
    if None in operations.values():
        raise ValueError("请选择支持图文发布的平台")
    image_note_keys = {key for key, operation in operations.items() if operation == "upload-note"}
    if mode is not None and image_note_keys:
        if not body.strip():
            raise ValueError("请填写多图模式正文")
        body_limit = min(
            DOUYIN_NOTE_DESCRIPTION_MAX if platform == "douyin" else KUAISHOU_NOTE_DESCRIPTION_MAX
            for platform in image_note_keys
        )
        if len(body.encode("utf-16-le", errors="surrogatepass")) // 2 > body_limit:
            raise ValueError(f"多图模式正文最多 {body_limit} 字")
        if any(f"file.{key}.notef" in request.files for key in image_note_keys):
            raise ValueError("请直接填写多图模式正文")
    targets = selected_batch_targets(list(dict.fromkeys(keys)), groups, config.get("targets"))

    if mode == "article" and request.files.getlist("images"):
        raise ValueError("长文模式的图片请添加到正文或封面")
    cover = request.files.get("cover")
    cover_path = save_file(cover, directory / "cover") if cover and cover.filename else None
    image_paths = [
        save_file(image, directory / "images" / str(index))
        for index, image in enumerate(request.files.getlist("images"))
    ]
    inline_paths = [Path(save_file(image, directory / "inline")) for image in request.files.getlist("inline_images")]
    images = ([cover_path] if cover_path else []) + [str(path) for path in inline_paths] + image_paths
    article_path = None
    if "upload-article" in operations.values():
        original = request.files.get("original")
        article = directory / "article"
        document = None
        if original and original.filename:
            for attachment in request.files.getlist("attachments"):
                save_file(attachment, article, relative=True)
            article_path = save_file(original, article)
            document = load_article(article_path)
        elif html.strip():
            article.mkdir()
            if inline_paths:
                (article / "images").mkdir()
                for image in inline_paths:
                    os.link(image, article / "images" / image.name)
            document = ArticleDocument(html, article)
            article_path = str(article / "正文.html")
            Path(article_path).write_text(html, encoding="utf-8")
        elif body.strip():
            article.mkdir()
            article_path = str(article / "正文.txt")
            Path(article_path).write_text(body, encoding="utf-8")
        else:
            raise ValueError("文章平台需要正文或长文原稿")
        if document and any(not image.is_relative_to(article.resolve()) for image in document.images):
            raise ValueError("正文配图必须来自本次上传的素材")

    rules = stored_publish_rules()
    wechat_source = (video_platform_preferences(["wechat"])["wechat"]["source_declaration"]
                     if "wechat" in keys else None)
    wechat_ai_source = None
    kuaishou_ai_declaration = None
    douyin_ai_declaration = None
    if mode == "article" and "wechat" in keys and config.get("declare_ai_generated") is True:
        with collection_database(BASE_DIR) as connection:
            declaration_row = connection.execute(
                "SELECT mappings FROM author_declaration_mappings WHERE unified_value = ?",
                ("内容由AI生成",),
            ).fetchone()
        if not declaration_row:
            raise ValueError("请先在作者声明菜单中配置「内容由AI生成」的微信公众号映射")
        wechat_ai_source = json.loads(declaration_row["mappings"]).get("wechat")
        if not wechat_ai_source:
            raise ValueError("作者声明「内容由AI生成」尚未配置微信公众号映射")
        if wechat_ai_source not in field_options("wechat", "source_declaration"):
            raise ValueError("作者声明「内容由AI生成」的微信公众号映射值无效")
    if operations.get("kuaishou") == "upload-note" and config.get("declare_ai_generated") is True:
        with collection_database(BASE_DIR) as connection:
            declaration_row = connection.execute(
                "SELECT mappings FROM author_declaration_mappings WHERE unified_value = ?",
                ("内容由AI生成",),
            ).fetchone()
        if not declaration_row:
            raise ValueError("请先在作者声明菜单中配置「内容由AI生成」的快手映射")
        kuaishou_ai_declaration = json.loads(declaration_row["mappings"]).get("kuaishou")
        if not kuaishou_ai_declaration:
            raise ValueError("作者声明「内容由AI生成」尚未配置快手映射")
        if kuaishou_ai_declaration not in field_options("kuaishou", "author_declaration"):
            raise ValueError("作者声明「内容由AI生成」的快手映射值无效")
    if operations.get("douyin") == "upload-note" and config.get("declare_ai_generated") is True:
        with collection_database(BASE_DIR) as connection:
            declaration_row = connection.execute(
                "SELECT mappings FROM author_declaration_mappings WHERE unified_value = ?",
                ("内容由AI生成",),
            ).fetchone()
        if not declaration_row:
            raise ValueError("请先在作者声明菜单中配置「内容由AI生成」的抖音映射")
        douyin_ai_declaration = json.loads(declaration_row["mappings"]).get("douyin")
        if not douyin_ai_declaration:
            raise ValueError("作者声明「内容由AI生成」尚未配置抖音映射")
        if douyin_ai_declaration not in field_options("douyin", "author_declaration"):
            raise ValueError("作者声明「内容由AI生成」的抖音映射值无效")
    commands = []
    for index, (platform, alias) in enumerate(targets, start=1):
        operation = operations[platform]
        command = catalog[platform].choices[operation]
        settings = advanced.get(platform, {})
        if not isinstance(settings, dict):
            raise ValueError("平台设置无效")
        if platform == "wechat":
            settings = {"source_declaration": wechat_source, **settings}
            if mode == "article":
                settings["source_declaration"] = wechat_ai_source or "无需声明"
                settings["originality"] = "original" if config.get("declare_original") is True else "none"
        if platform == "kuaishou" and operation == "upload-note":
            settings["author_declaration"] = kuaishou_ai_declaration or "none"
        if platform == "douyin" and operation == "upload-note":
            settings["declaration"] = douyin_ai_declaration or ""
        if platform == "bilibili" and operation == "upload-article":
            if "declare_original" in config:
                settings["originality"] = "original" if config["declare_original"] else "none"
            settings["ai_generated"] = config.get("declare_ai_generated") is True
        if not images and any(action.dest == "images" and action.required for action in fields(command)):
            if mode is not None:
                raise ValueError("请至少上传一张作品图片")
            commands.append((platform, alias, None))
            continue
        shared = {"note": body, "images": images, "cover": cover_path, "content_file": article_path}
        try:
            values = prepare_publish_fields(
                platform, operation, {**settings, **shared, "title": title.strip()}, rules.get((platform, operation), {}),
            )
            if not values["title"].strip():
                raise ValueError("替换后标题为空")
        except ValueError as exc:
            raise ValueError(f"{PLATFORM_NAMES[platform]}：{exc}") from exc
        argv = [platform, operation, f"--account={alias}", f"--title={values['title']}"]
        visited = {"account", "title", "overwrite"}
        if mode is not None and operation == "upload-note":
            visited.add("notef")
        for action in fields(command):
            key = action.dest
            if key in visited:
                continue
            visited.add(key)
            flag = action.option_strings[0]
            kind = field_type(action)
            value = values.get(key)
            if kind == "file":
                if key == "notef":
                    override = request.files.get(f"file.{platform}.{key}")
                    if override and override.filename:
                        path = directory / platform / key / Path(override.filename).name
                        value = str(path) if path.is_file() else save_file(override, path.parent)
                if value:
                    argv.extend([flag, *(value if isinstance(value, list) else [value])])
            elif kind == "output":
                result_dir = directory / "results" / f"{index:02d}-{platform}"
                result_dir.mkdir(parents=True, exist_ok=True)
                argv.append(f"{flag}={result_dir / OUTPUTS[key]}")
            elif kind == "browser":
                if value in ("headless", "headed"):
                    argv.append(f"--{value}")
            elif kind == "checkbox":
                if value is True:
                    argv.append(flag)
            elif action.nargs in {"+", "*"} and isinstance(value, list) and value:
                argv.extend([flag, *(str(part) for part in value)])
            elif type(value) in {str, int} and (value != "" or key == "proxy") and (
                    key != "theme" or (article_path and Path(article_path).suffix.lower() in {".md", ".markdown"})):
                argv.append(f"{flag}={value}")
        if any("\0" in argument for argument in argv):
            raise ValueError("参数包含无效字符")
        try:
            parsed = parser.parse_args(argv)
            validate_publish_fields(platform, operation, vars(parsed))
        except ValueError as exc:
            raise ValueError(f"{PLATFORM_NAMES[platform]}：{exc}") from exc
        commands.append((platform, alias, argv))
    return commands


@web.post("/note-images/import")
def import_note_image():
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("url"), str):
        return jsonify(error="请提供正文图片链接"), 400
    try:
        with TemporaryDirectory(prefix="sau-note-image-") as directory:
            path = Path(download_cover_url(body["url"], Path(directory)))
            data = path.read_bytes()
    except (ValueError, OSError) as exc:
        return jsonify(error=str(exc).replace("封面图片", "正文图片")), 400
    return Response(data, mimetype=guess_type(path.name)[0], headers={
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@web.post("/note-batches")
def submit_note_batch():
    if PUBLISH_REPLAY_HEADER in request.headers:
        return replay_publish_job("note")
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if request.form.get("confirmed") != "1":
        return jsonify(error="请确认发布范围"), 400
    directories = []
    try:
        config = json.loads(request.form.get("config", ""))
        if not isinstance(config, dict) or not isinstance(config.get("groups"), list) or not config["groups"]:
            raise ValueError("请选择账号分组")
        if "platforms" not in config:
            raise ValueError("请选择发布平台")
        require_groups(config["groups"])
        temp = GroupedUploadDirectory(BASE_DIR, config["groups"])
        directories.append(temp)
        parser, catalog = command_catalog()
        commands = note_batch_commands(parser, catalog, config, Path(temp.name))
        prepared = prepare_publish_jobs({
            **job_owner(config["groups"]),
            "action": "publish-note", "state": "queued", "code": None,
            "batch_id": uuid4().hex,
            "created_at": time(), "title": config["title"].strip(), "attachments": [], "temp": temp,
            "log": deque(["服务器已接收图文发布任务。\n"], maxlen=TASK_LOG_LINES),
        }, commands, directories, config["groups"])
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        for directory in directories:
            directory.cleanup()
        return jsonify(error=str(exc)), 400
    with jobs_lock:
        if workspace_member() is not None and any(
            account_group_id(BASE_DIR, platform, alias) not in config["groups"] for platform, alias, _ in commands
        ):
            for directory in directories:
                directory.cleanup()
            return jsonify(error="账号分组已变化，请刷新后重新确认"), 409
        batch = {uuid4().hex: job for job in prepared}
        if not enqueue_tasks(batch):
            for directory in directories:
                directory.cleanup()
            return jsonify(error="任务队列已满"), 409
        start_next_publish_batch()
        results = [snapshot(job_id, job) for job_id, job in batch.items()]
        return jsonify(results if len(results) > 1 else results[0]), 202


@web.post("/video-batches")
def submit_video_batch():
    if PUBLISH_REPLAY_HEADER in request.headers:
        return replay_publish_job("video")
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if request.form.get("confirmed") != "1":
        return jsonify(error="请确认发布范围"), 400
    prepared = []
    batch_id = uuid4().hex
    created_at = time()
    directories = []
    row_number = None
    try:
        config = json.loads(request.form.get("config", ""))
        if not isinstance(config, dict) or not isinstance(config.get("groups"), list) or not config["groups"]:
            raise ValueError("批量发布配置无效")
        require_groups(config["groups"])
        rows = config.get("rows")
        if rows is not None and (
            not isinstance(rows, list) or not 1 <= len(rows) <= JOB_HISTORY_LIMIT
            or any(not isinstance(row, dict) or set(row) - {"title", "author", "desc", "video_url", "cover_url", "duration"} for row in rows)
        ):
            raise ValueError(f"请提交 1–{JOB_HISTORY_LIMIT} 条视频")
        shared = config.get("shared", {})
        if not isinstance(shared, dict):
            raise ValueError("作品信息无效")
        collection_mappings = video_collection_mappings(config.get("collection_id"), config.get("platforms"))
        parser, commands = command_catalog()
        preferences = apply_video_overrides(
            video_platform_preferences(key for key, command in commands.items() if "upload-video" in command.choices),
            config.get("publish_overrides", {}),
        )
        unified_author_declaration = config.get("author_declaration", "")
        skipped_author_declaration_platforms = set()
        if not isinstance(unified_author_declaration, str):
            raise ValueError("统一作者声明无效")
        if unified_author_declaration:
            with collection_database(BASE_DIR) as connection:
                declaration_row = connection.execute(
                    "SELECT mappings FROM author_declaration_mappings WHERE unified_value = ?",
                    (unified_author_declaration,),
                ).fetchone()
                declaration_status = connection.execute(
                    "SELECT enabled FROM video_author_declaration_status WHERE unified_value = ?",
                    (unified_author_declaration,),
                ).fetchone()
            if not declaration_row:
                raise ValueError(f"统一作者声明「{unified_author_declaration}」不存在")
            if declaration_status and not declaration_status["enabled"]:
                raise ValueError(f"视频创作声明「{unified_author_declaration}」已停用")
            declaration_mappings = json.loads(declaration_row["mappings"])
            for platform in config.get("platforms", []):
                if platform in preferences and len(field_options(platform, "author_declaration")) > 1:
                    mapped = declaration_mappings.get(platform)
                    if not mapped:
                        skipped_author_declaration_platforms.add(platform)
                        preferences[platform]["author_declaration"] = NONE
                        continue
                    if mapped not in field_options(platform, "author_declaration"):
                        raise ValueError(f"统一作者声明「{unified_author_declaration}」的{PLATFORM_NAMES.get(platform, platform)}映射值无效")
                    preferences[platform]["author_declaration"] = mapped
        else:
            # The video form's unified declaration is opt-in. Do not fall back
            # to a previously saved per-platform declaration when it is blank.
            for platform in config.get("platforms", []):
                if platform in preferences and len(field_options(platform, "author_declaration")) > 1:
                    preferences[platform]["author_declaration"] = NONE
        work_declaration = config.get("work_declaration", "无需标注")
        if work_declaration not in WORK_DECLARATION_ZHIHU_VALUES:
            raise ValueError("作品声明无效")
        if "zhihu" in config.get("platforms", []):
            mapped_work_declaration = WORK_DECLARATION_ZHIHU_VALUES[work_declaration]
            if mapped_work_declaration not in field_options("zhihu", "author_declaration"):
                raise ValueError(f"知乎不支持作品声明「{work_declaration}」")
            preferences["zhihu"]["author_declaration"] = mapped_work_declaration
        publish_rules = stored_publish_rules()
        for index, row in enumerate(rows if rows is not None else [{}]):
            row_number = index + 1 if rows is not None else None
            author = row.get("author", "")
            if not isinstance(author, str):
                raise ValueError("作者须为文本")
            video_config = {
                **config,
                "shared": {**shared, **{key: row[key] for key in ("title", "desc") if key in row}},
                "video_url": row.get("video_url", "") if rows is not None else config.get("video_url", ""),
                "cover_url": row.get("cover_url", "") if rows is not None else config.get("cover_url", ""),
            }
            temp = GroupedUploadDirectory(BASE_DIR, config["groups"])
            directories.append(temp)
            selected, video_path = video_batch_commands(
                parser, commands, video_config, Path(temp.name),
                media_suffix=f".{index}" if rows is not None else "",
                collection_mappings=collection_mappings,
                platform_preferences=preferences,
                publish_rules=publish_rules,
            )
            duration = video_duration(row.get("duration", config.get("duration")), video_path)
            prepared.extend(prepare_publish_jobs({
                **job_owner(config["groups"]),
                "action": "upload-video", "state": "queued", "code": None,
                "batch_id": batch_id, "created_at": created_at,
                "title": video_config["shared"]["title"], "author": author.strip(),
                "description": video_config["shared"].get("desc", ""),
                "duration": duration, "video_path": video_path,
                "skipped_author_declaration_platforms": skipped_author_declaration_platforms,
                "attachments": [], "temp": temp,
                "log": deque(["服务器已接收批量视频发布任务。\n"], maxlen=TASK_LOG_LINES),
            }, selected, directories, config["groups"]))
    except (ValueError, OSError) as exc:
        for directory in directories:
            directory.cleanup()
        prefix = f"第 {row_number} 行：" if row_number is not None else ""
        return jsonify(error=f"{prefix}{exc}"), 400
    with jobs_lock:
        if workspace_member() is not None and any(
            account_group_id(BASE_DIR, target["platform"], target["alias"]) not in config["groups"]
            for job in prepared for target in job["targets"]
        ):
            for directory in directories:
                directory.cleanup()
            return jsonify(error="账号分组已变化，请刷新后重新确认"), 409
        batch = {uuid4().hex: job for job in prepared}
        if not enqueue_tasks(batch):
            for directory in directories:
                directory.cleanup()
            return jsonify(error="视频排队任务已满"), 409
        start_next_publish_batch()
        results = [snapshot(job_id, job) for job_id, job in batch.items()]
        return jsonify(results if rows is not None or len(results) > 1 else results[0]), 202


def cancel_queued_batch(job):
    job["state"] = "cancelled"
    for target in job.get("targets", []):
        if target["state"] == "queued":
            target["state"] = "cancelled"
    job["log"].append("已取消排队任务。\n")
    try:
        if job.get("publish_commands") and isinstance(job["temp"], TaskDirectory):
            job["temp"].cleanup_mirrors()
        elif not job.get("publish_commands"):
            job["temp"].cleanup()
    except OSError:
        job["log"].append("清理取消任务的临时素材失败。\n")
    checkpoint_task(job)
    start_next_publish_batch()


def retry_field_specs(argv):
    _, catalog = command_catalog()
    return {action.dest: action for action in fields(catalog[argv[0]].choices[argv[1]])
            if action.dest not in {"overwrite", "debug"} and field_type(action) != "output"}


def retry_form_values(argv, directory, *, include_body=True):
    parser, _ = command_catalog()
    values = vars(parser.parse_args(argv))
    form = []
    for key, action in retry_field_specs(argv).items():
        kind = field_type(action)
        value = values.get(key)
        entry = {
            "key": key, "label": FIELD_LABELS.get(key, action.option_strings[0]), "flag": action.option_strings[0],
            "kind": kind, "required": action.required or key == "source_declaration", "help": (action.help or "").replace("%%", "%"),
            "choices": list(action.choices or []), "multiple": action.nargs in {"+", "*"},
        }
        if kind == "file":
            paths = value if isinstance(value, list) else [value] if value else []
            entry["files"] = [Path(path).name for path in paths]
            if include_body and key == "content_file" and len(paths) == 1:
                source = Path(paths[0]).resolve()
                if source.is_relative_to(directory.resolve()) and source.is_file() and source.stat().st_size <= 512_000:
                    try:
                        entry["body"] = source.read_text(encoding="utf-8")
                    except (OSError, UnicodeError):
                        pass
        elif kind == "browser":
            entry["value"] = "headless" if value else "headed"
        elif key == "proxy":
            entry.update(value="", secret=True, has_value=bool(value))
        else:
            entry["value"] = value
        form.append(entry)
    return form


def publish_parameter_plan(platform, alias, argv, directory):
    if argv is None:
        return {"platform": platform, "account": alias, "fields": [],
                "message": "该平台需要图片，本任务未生成发布参数。"}
    specified = {part.partition("=")[0] for part in argv[2:] if part.startswith("--")}
    fields_used = []
    form = retry_form_values(argv, directory, include_body=False)
    for field in form:
        key, kind = field["key"], field["kind"]
        option = field["flag"]
        explicit = option in specified or kind == "browser" and bool(specified & {"--headed", "--headless"})
        value = field.get("files", field.get("value"))
        source = "发布参数" if explicit else "默认值"
        if field.get("secret"):
            value = "已配置（隐藏）" if field["has_value"] else ""
        if platform == "tencent" and argv[1] == "upload-video" and key == "short_title":
            title = next((item["value"] for item in form if item["key"] == "title"), "")
            was_explicit = bool(value)
            value = format_tencent_short_title(value or title or "", explicit=was_explicit)
            if not was_explicit:
                source = "由标题生成"
        if value in (None, "", []):
            continue
        if isinstance(value, str):
            value = redact_task_output(value)
        elif isinstance(value, list):
            value = [redact_task_output(item) if isinstance(item, str) else item for item in value]
        fields_used.append({"key": key, "label": field["label"], "flag": option, "value": value, "source": source})
    return {"platform": platform, "account": alias, "action": argv[1], "fields": fields_used}


@web.get("/jobs/<job_id>/publish-parameters")
def job_publish_parameters(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or job["action"] not in PUBLISH_ACTIONS or not job_visibility(job):
            abort(404)
        plans = job.get("publish_parameters")
        if plans is None:
            commands = job.get("commands") or job.get("retry_commands") or []
            argv = job.get("argv") or job.get("retry_argv")
            if argv:
                commands = [(job["platform"], job.get("account"), argv)]
            try:
                plans = [publish_parameter_plan(*item, Path(job["temp"].name)) for item in commands]
            except (ValueError, OSError):
                plans = []
        return jsonify(plans=plans)


@web.post("/jobs/<job_id>/publish-command")
def job_publish_command(job_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or job["action"] not in PUBLISH_ACTIONS or not job_visibility(job):
            abort(404)
        commands = job.get("publish_commands")
        if not commands:
            return jsonify(error="此任务没有保留可发布的参数和素材"), 409
        for platform, alias, _ in commands:
            if not alias or alias not in account_aliases(platform):
                return jsonify(error="原发布账号已不存在"), 409
            require_account(platform, alias)
        token = token_urlsafe(32)
        member = workspace_member()
        job["publish_grant"] = (token, time() + PUBLISH_REPLAY_SECONDS, member["id"] if member else None)
        return jsonify(
            token=token, config={"source_job_id": job_id},
            endpoint="video-batches" if job["action"] == "upload-video" else "note-batches",
        ), 200, {"Cache-Control": "no-store"}


def copy_publish_command(argv, source, destination):
    parser, _ = command_catalog()
    values = vars(parser.parse_args(argv))
    file_paths = {}
    for key, spec in retry_field_specs(argv).items():
        value = values.get(key)
        if field_type(spec) != "file" or not value:
            continue
        for path in value if isinstance(value, list) else [value]:
            original = Path(path).resolve(strict=True)
            file_paths[str(path)] = str(destination / original.relative_to(source))
            assets = original.parent.rglob("*") if key == "content_file" else (original,)
            for asset in assets:
                if asset.is_file():
                    resolved = asset.resolve()
                    resolved.relative_to(source)
                    target = destination / asset.relative_to(source)
                    if not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        os.link(resolved, target)
    cloned = list(argv[:2])
    for part in argv[2:]:
        flag, separator, value = part.partition("=")
        if flag in {"--output", "--result"} and value:
            output = destination / Path(value).resolve().relative_to(source)
            output.parent.mkdir(parents=True, exist_ok=True)
            cloned.append(f"{flag}={output}")
        elif separator and value in file_paths:
            cloned.append(f"{flag}={file_paths[value]}")
        else:
            cloned.append(file_paths.get(part, part))
    return cloned


def replay_publish_job(kind):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    if request.form.get("confirmed") != "1":
        return jsonify(error="请确认发布范围"), 400
    try:
        config = json.loads(request.form.get("config", ""))
        job_id = config["source_job_id"] if isinstance(config, dict) and set(config) == {"source_job_id"} else None
    except ValueError:
        job_id = None
    if not isinstance(job_id, str) or request.files:
        return jsonify(error="发布命令无效"), 400
    with jobs_lock:
        job = jobs.get(job_id)
        grant = job.get("publish_grant") if job else None
        incoming = request.headers.get(PUBLISH_REPLAY_HEADER, "").encode()
        if (not grant or not compare_digest(incoming, grant[0].encode()) or grant[1] <= time()
                or (job["action"] == "upload-video") != (kind == "video")):
            return jsonify(error="发布命令已失效，请在任务卡片重新复制"), 401
        commands = job["publish_commands"]
        groups = sorted({account_group_id(BASE_DIR, platform, alias) for platform, alias, _ in commands})
        if grant[2] is not None:
            g.workspace_user = next((user for user in user_directory(BASE_DIR)["users"] if user["id"] == grant[2]), None)
            if workspace_member() is None or not job_visibility(job):
                abort(403)
            require_groups(groups)
        if any(alias not in account_aliases(platform) for platform, alias, _ in commands):
            return jsonify(error="原发布账号已不存在"), 409

        temp = None
        try:
            source = Path(job["temp"].name).resolve()
            temp = GroupedUploadDirectory(BASE_DIR, groups)
            destination = Path(temp.name)
            copied = [(platform, alias, copy_publish_command(argv, source, destination))
                      for platform, alias, argv in commands]
            metadata = {key: job[key] for key in ("title", "author", "description", "duration", "video_path") if key in job}
            if "video_path" in metadata:
                metadata["video_path"] = destination / metadata["video_path"].resolve().relative_to(source)
            temp.link_other_groups()
        except (OSError, ValueError) as exc:
            if temp is not None:
                temp.cleanup()
            return jsonify(error=f"无法复用原任务素材：{exc}"), 409
        new_id = uuid4().hex
        queued = {
            **metadata, **job_owner(groups), "action": job["action"], "platform": job["platform"],
            "temp": temp, "state": "queued", "code": None, "created_at": time(),
            "attachments": [], "commands": copied, "publish_commands": copied,
            "publish_parameters": job.get("publish_parameters") or [],
            "targets": [{"platform": platform, "alias": alias, "state": "queued"} for platform, alias, _ in copied],
            "log": deque(["服务器已接收命令行发布任务。\n"], maxlen=TASK_LOG_LINES),
        }
        if not enqueue_tasks({new_id: queued}):
            temp.cleanup()
            return jsonify(error="任务队列已满"), 409
        job.pop("publish_grant")
        start_next_publish_batch()
        result = snapshot(new_id, queued)
        return jsonify([result] if kind == "video" else result), 202


def retry_replace_flags(argv, updates):
    edited_flags = {flag for flags, _ in updates for flag in flags}
    result = list(argv[:2])
    replace = False
    for token in argv[2:]:
        if token.startswith("--"):
            replace = token.partition("=")[0] in edited_flags
        if not replace:
            result.append(token)
    for _, arguments in updates:
        result.extend(arguments)
    return result


def edited_retry_command(argv, edits, directory, index):
    parser, _ = command_catalog()
    specs = retry_field_specs(argv)
    values = edits.get("values", {})
    remove = edits.get("remove", [])
    body = edits.get("body")
    if (not isinstance(values, dict) or not isinstance(remove, list) or not all(isinstance(key, str) for key in remove)
            or set(values) - specs.keys() or any(key not in specs or field_type(specs[key]) != "file" for key in remove)
            or any(field_type(specs[key]) == "file" for key in values)):
        raise ValueError("重试包含未知字段")
    if body is not None and ("content_file" not in specs or not isinstance(body, str)
                             or not body.strip() or len(body.encode("utf-8")) > 512_000):
        raise ValueError("请填写有效的正文，大小不超过 500 KB")
    updates = []
    for key, spec in specs.items():
        kind = field_type(spec)
        flag = spec.option_strings[0]
        if kind == "file":
            uploads = request.files.getlist(f"file.{index}.{key}")
            edit_body = key == "content_file" and body is not None
            if key not in remove and not uploads and not edit_body:
                continue
            if key in remove and (uploads or spec.required):
                raise ValueError(f"{FIELD_LABELS.get(key, flag)}为必填项或已指定替换文件")
            if spec.nargs not in {"+", "*"} and len(uploads) > 1:
                raise ValueError(f"{flag} 只接受一个文件")
            folder = directory / str(index) / key
            attachments = request.files.getlist(f"file.{index}.attachments") if key == "content_file" else []
            for attachment in attachments:
                save_file(attachment, folder, relative=True)
            paths = [save_file(upload, folder if key == "content_file" else folder / str(i))
                     for i, upload in enumerate(uploads)]
            if edit_body:
                original = Path(parser.parse_args(argv).content_file).resolve()
                if uploads or not original.is_relative_to(directory.parent.resolve()):
                    raise ValueError("正文编辑和替换原稿只能选择一种")
                # Keep relative image links usable. Copy the source text before
                # changing it so the previous attempt's files remain untouched.
                copytree(original.parent, folder, copy_function=os.link,
                         ignore=lambda path, names: {original.name} if Path(path) == original.parent else set())
                source = folder / original.name
                source.write_text(body, encoding="utf-8")
                paths = [str(source)]
            if key == "content_file" and paths:
                document = load_article(paths[0])
                if any(not image.is_relative_to(folder.resolve()) for image in document.images):
                    raise ValueError("正文配图必须来自本次上传的素材")
            if argv[1] == "upload-video" and key in VIDEO_COVER_FIELDS:
                for path in paths:
                    validate_video_cover(path, kuaishou=argv[0] == "kuaishou")
            updates.append((spec.option_strings, [flag, *paths] if paths else []))
        elif key in values:
            value = values[key]
            if kind == "checkbox":
                if type(value) is not bool:
                    raise ValueError(f"{flag} 必须是开关选项")
                arguments = [flag] if value else []
            elif kind == "browser":
                if value not in ("headless", "headed"):
                    raise ValueError("浏览器模式无效")
                updates.append((["--headed", "--headless"], [f"--{value}"]))
                continue
            elif spec.nargs in {"+", "*"}:
                if not isinstance(value, list) or any(type(part) not in {str, int} for part in value):
                    raise ValueError(f"{flag} 必须是列表")
                arguments = [flag, *map(str, value)] if value else []
            elif value is None or value == "":
                if key == "source_declaration":
                    raise ValueError("请选择微信公众号内容来源声明")
                arguments = [f"{flag}="] if not spec.required and kind == "text" else []
            elif type(value) in {str, int}:
                arguments = [f"{flag}={value}"]
            else:
                raise ValueError(f"{flag} 的值无效")
            updates.append((spec.option_strings, arguments))
    edited = retry_replace_flags(argv, updates)
    if any("\0" in argument for argument in edited):
        raise ValueError("参数包含无效字符")
    parsed = vars(parser.parse_args(edited))
    if "title" in values and not (parsed.get("title") or "").strip():
        raise ValueError("请填写作品标题")
    rules = stored_publish_rules().get(tuple(argv[:2]), {})
    prepared = prepare_publish_fields(argv[0], argv[1], parsed, {key: rule for key, rule in rules.items() if key in values})
    replacements = {f"--{key.replace('_', '-')}": value for key, value in prepared.items()
                    if key in values and value != parsed.get(key)}
    edited = [f"{flag}={replacements[flag]}" if separator and flag in replacements else part
              for part in edited for flag, separator, _ in [part.partition("=")]]
    return edited, prepared


@web.route("/jobs/<job_id>/retry", methods=["GET", "POST"])
def retry_publish_job(job_id):
    if request.method == "POST" and request.headers.get("X-SAU-Web") != "1":
        abort(403)
    raw_config = request.form.get("config") if request.method == "POST" else None
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None or job["action"] not in PUBLISH_ACTIONS or not job_visibility(job):
            abort(404)
        if job["state"] != "failed":
            return jsonify(error="只有失败的发布任务可以重试"), 409
        commands = job.get("retry_commands")
        argv = job.get("retry_argv")
        if not commands and not argv:
            return jsonify(error="此任务未保留可重试的发布参数，请重新提交"), 409
        plans = [command[2] for command in commands] if commands else [argv]
        if request.method == "GET":
            member = workspace_member()
            rows = []
            for args in plans:
                platform = args[0]
                aliases = [alias for alias in account_aliases(platform) if member is None
                           or account_group_id(BASE_DIR, platform, alias) in member["group_ids"]]
                rows.append({"platform": platform, "accounts": aliases,
                             "fields": retry_form_values(args, Path(job["temp"].name))})
            return jsonify(plans=rows, author=job.get("author"), edit_author="video_path" in job)
        if commands:
            for platform, alias, _ in commands:
                require_account(platform, alias)
        else:
            alias = next((part.partition("=")[2] for part in argv if part.startswith("--account=")), job.get("account"))
            require_account(job["platform"], alias)
        directory = Path(job["temp"].name)
        if not directory.is_dir():
            return jsonify(error="原任务素材已清理，请重新提交"), 409
        staged = None
        updated = []
        metadata = {}
        if raw_config is not None:
            try:
                config = json.loads(raw_config)
                edits = config.get("plans") if isinstance(config, dict) else None
                if not isinstance(edits, list) or len(edits) != len(plans) or not all(isinstance(edit, dict) for edit in edits):
                    raise ValueError("重试表单与原任务不匹配")
                author = config.get("author")
                if author is not None:
                    if not isinstance(author, str) or "video_path" not in job:
                        raise ValueError("作者字段无效")
                    metadata["author"] = author.strip()
                staged = Path(mkdtemp(prefix="retry-", dir=directory))
                failed_targets = {(platform, alias) for platform, alias, _ in commands or []}
                retained = {(target["platform"], target["alias"]) for target in job.get("targets", [])
                            if (target["platform"], target["alias"]) not in failed_targets}
                for index, (args, edit) in enumerate(zip(plans, edits)):
                    new_args, values = edited_retry_command(args, edit, staged, index)
                    alias = values.get("account")
                    require_account(args[0], alias)
                    if alias not in account_aliases(args[0]):
                        raise ValueError("请选择已集成的发布账号")
                    destination = (args[0], alias)
                    if destination in retained:
                        raise ValueError("重试账号重复，或该账号已执行过发布")
                    retained.add(destination)
                    updated.append((*destination, new_args))
                    if index == 0:
                        metadata["title"] = values.get("title", job.get("title", ""))
                        if "video_path" in job:
                            path = Path(values["file"])
                            metadata["description"] = values.get("desc") or ""
                            if path != job["video_path"]:
                                metadata.update(video_path=path, duration=video_duration(None, path))
                        if not commands:
                            metadata["account"] = alias
                replacements = {
                    (old[0], old[1]): publish_parameter_plan(*new, directory)
                    for old, new in zip(commands or [(job["platform"], job.get("account"), argv)], updated)
                }
                stored = job.get("publish_parameters", []) if commands else []
                metadata["publish_parameters"] = [
                    replacements.pop((plan["platform"], plan["account"]), plan) for plan in stored
                ] + list(replacements.values())
                if not any(staged.iterdir()):
                    staged.rmdir()
                    staged = None
            except Forbidden:
                if staged is not None:
                    rmtree(staged, ignore_errors=True)
                raise
            except (ValueError, OSError, RuntimeError) as exc:
                if staged is not None:
                    rmtree(staged, ignore_errors=True)
                return jsonify(error=str(exc)), 400
        try:
            for args in plans:
                for arg in args:
                    flag, _, value = arg.partition("=")
                    if flag in {"--result", "--output"} and value:
                        path = Path(value)
                        if path.is_relative_to(directory):
                            path.unlink(missing_ok=True)
            for artifact in ("result.json", "note-results.zip"):
                (directory / artifact).unlink(missing_ok=True)
        except OSError:
            if staged is not None:
                rmtree(staged, ignore_errors=True)
            return jsonify(error="无法清理上次发布的结果文件，请稍后重试"), 409
        if commands:
            job.pop("retry_commands")
            job["commands"] = updated or commands
            retry_targets = {(old[0], old[1]): new[1] for old, new in zip(commands, job["commands"])}
            for target in job["targets"]:
                original = (target["platform"], target["alias"])
                if original in retry_targets:
                    target["alias"] = retry_targets[original]
                    target["state"] = "queued"
        else:
            job.pop("retry_argv")
            job["argv"] = updated[0][2] if updated else argv
        if updated and workspace_member() is not None:
            metadata["group_ids"] = sorted(set(job.get("group_ids", [])) | {
                account_group_id(BASE_DIR, platform, alias) for platform, alias, _ in updated
            })
        if updated and job.get("publish_commands"):
            replacements = {(old[0], old[1]): new for old, new in zip(
                commands or [(job["platform"], job.get("account"), argv)], updated,
            )}
            job["publish_commands"] = [
                replacements.get((entry[0], entry[1]), entry) for entry in job["publish_commands"]
            ]
            job.pop("publish_grant", None)
        job.update(metadata)
        job.update(state="queued", code=None)
        job["log"].append("已将失败的发布重新加入队列。\n")
        register_tasks("queue", {job_id: job})
        jobs[job_id] = jobs.pop(job_id)
        start_next_publish_batch()
        return jsonify(snapshot(job_id, job)), 202


@web.post("/video-batches/<job_id>/cancel-target")
def cancel_video_target(job_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or not isinstance(body.get("platform"), str)
            or not isinstance(body.get("alias"), str)):
        return jsonify(error="发布账号无效"), 400
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job) or job["action"] != "upload-video" or "targets" not in job:
            abort(404)
        target = next((item for item in job["targets"]
                       if (item["platform"], item["alias"]) == (body["platform"], body["alias"])), None)
        if target is None:
            abort(404)
        if target["state"] != "queued":
            return jsonify(error="只有排队中的账号任务可以取消"), 409
        target["state"] = "cancelled"
        job["log"].append(f"已取消 {PLATFORM_NAMES[target['platform']]} · {target['alias']} 的排队任务。\n")
        if job["state"] == "queued" and all(item["state"] == "cancelled" for item in job["targets"]):
            cancel_queued_batch(job)
        else:
            checkpoint_task(job)
        return jsonify(snapshot(job_id, job))


@web.post("/video-batches/<job_id>/cancel", defaults={"action": "upload-video"})
@web.post("/note-batches/<job_id>/cancel", defaults={"action": "publish-note"})
def cancel_publish_batch(job_id, action):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None or not job_visibility(job) or "targets" not in job or job["action"] != action:
            abort(404)
        if job["state"] != "queued":
            return jsonify(error="只有排队中的任务可以取消"), 409
        cancel_queued_batch(job)
        return jsonify(snapshot(job_id, job))


@web.post("/note-batches/<job_id>/stop")
def stop_note_job(job_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None or not job_visibility(job) or job["action"] not in {"publish-note", "upload-note", "upload-article"}:
            abort(404)
        if job["state"] == "queued":
            cancel_queued_batch(job)
        elif job["state"] == "running":
            if not job.get("cancel_requested"):
                job["cancel_requested"] = True
                job["log"].append("已请求停止图文任务，尚未开始的账号将取消发布。\n")
                checkpoint_task(job)
                if (process := job.get("cli_process")) is not None and process.poll() is None:
                    stop_job_process(process)
        else:
            return jsonify(error="图文任务已结束"), 409
        return jsonify(snapshot(job_id, job))


@web.post("/video-batches/<job_id>/stop")
def stop_video_job(job_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None or not job_visibility(job) or job["action"] != "upload-video" or "targets" not in job:
            abort(404)
        if job["state"] == "queued":
            cancel_queued_batch(job)
        elif job["state"] == "running":
            if not job.get("cancel_requested"):
                job["cancel_requested"] = True
                for target in job["targets"]:
                    if target["state"] == "queued":
                        target["state"] = "cancelled"
                job["log"].append("已请求停止视频任务，尚未开始的账号将取消发布。\n")
                checkpoint_task(job)
                if (process := job.get("cli_process")) is not None and process.poll() is None:
                    stop_job_process(process)
        else:
            return jsonify(error="视频任务已结束"), 409
        return jsonify(snapshot(job_id, job))


@web.get("/video-batches/<job_id>/video")
def preview_batch_video(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job) or job["state"] == "cancelled" or "video_path" not in job:
            abort(404)
        path = job["video_path"]
        mimetype = guess_type(path.name)[0] or "video/mp4"
        if not mimetype.startswith("video/") or not path.is_file():
            abort(404)
        try:
            response = send_file(path, mimetype=mimetype, conditional=True)
        except FileNotFoundError:
            abort(404)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


@web.get("/jobs/<job_id>")
def job_details(job_id):
    with jobs_lock:
        job = jobs.get(job_id) or account_activities.get(job_id)
        if not job or not job_visibility(job):
            abort(404)
        return jsonify(snapshot(job_id, job))


@web.get("/jobs/<job_id>/login-qrcode")
def login_qrcode(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job) or job["state"] != "running":
            abort(404)
        path = login_qrcode_path(job)
        if not path.is_file():
            abort(404)
        with path.open("rb") as image:
            is_jpeg = image.read(3) == b"\xff\xd8\xff"
        return send_file(path, mimetype="image/jpeg" if is_jpeg else "image/png", conditional=False)


@web.get("/jobs/<job_id>/task-browser")
def task_browser(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job) or job["state"] != "running" or not job_has_browser_preview(job):
            abort(404)
        directory = Path(job["temp"].name)
        (directory / TASK_BROWSER_HEARTBEAT).touch()
        frame = directory / TASK_BROWSER_FRAME
        try:
            if time() - frame.stat().st_mtime < 6:
                response = send_file(frame, mimetype="image/jpeg", conditional=False)
                response.headers["Cache-Control"] = "no-store"
                return response
        except FileNotFoundError:
            pass
        return "", 204, {"Cache-Control": "no-store"}


@web.post("/jobs/<job_id>/cancel-login")
def cancel_login(job_id):
    if request.headers.get("X-SAU-Web") != "1":
        abort(403)
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job) or job["action"] != "login":
            abort(404)
        if job.get("cancel_requested"):
            return "", 202
        process = job.get("cli_process")
        if job["state"] != "running" or (process is not None and process.poll() is not None):
            return jsonify(error="认证任务已结束"), 409
        job["cancel_requested"] = True
        job["log"].append("正在结束认证。\n")
        checkpoint_task(job)
        if process is not None:
            stop_job_process(process)
    return "", 202


@web.route("/jobs/<job_id>/login-browser", methods=["GET", "POST"])
def login_browser(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job) or (job["state"], job["action"]) != ("running", "login") or job["platform"] not in LOGIN_DOMAINS:
            abort(404)
        directory = Path(job["temp"].name)
        frame = directory / "browser.jpg"
        route = directory / "browser-route"
        if request.method == "GET":
            (directory / "browser-viewing").touch()
            try:
                unavailable = (directory / "browser-unavailable").read_text()
                reason = "screen-unavailable" if unavailable == "screen-unavailable" else "external-page"
                return "", 204, {"X-SAU-Browser-Unavailable": reason, "Cache-Control": "no-store"}
            except FileNotFoundError:
                pass
            try:
                path = route.read_text()
                response = send_file(frame, mimetype="image/jpeg", conditional=False)
                response.headers["X-SAU-Browser-Route"] = path
                try:
                    response.headers["X-SAU-Browser-Input-Result"] = (directory / "browser-input-result.json").read_text()
                except FileNotFoundError:
                    pass
                return response
            except FileNotFoundError:
                return "", 204
        if request.headers.get("X-SAU-Web") != "1":
            abort(403)
        if job.get("cancel_requested"):
            return jsonify(error="正在结束认证"), 409
        request.max_content_length = 4096
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="登录输入无效"), 400
        if set(body) == {"route", "x", "y"} and all(
            type(body[key]) in {float, int} and 0 <= body[key] <= 1 for key in ("x", "y")
        ):
            event = {"x": body["x"], "y": body["y"]}
        elif job["platform"] != "tencent" and set(body) == {"route", "text"} and (
            isinstance(body["text"], str) and 0 < len(body["text"]) <= 512 and body["text"].isprintable()
        ):
            event = {"text": body["text"]}
        elif job["platform"] != "tencent" and set(body) == {"route", "key"} and (
            isinstance(body["key"], str) and body["key"] in LOGIN_KEYS
        ):
            event = {"key": body["key"]}
        else:
            return jsonify(error="登录输入无效"), 400
        pending = directory / "browser-click.json"
        for event_path in (pending, directory / "browser-click-processing.json"):
            try:
                if time() - event_path.stat().st_mtime < 8:
                    return jsonify(error="上一次浏览器操作正在处理"), 409
            except FileNotFoundError:
                pass
        try:
            fresh = (not (directory / "browser-unavailable").exists()
                     and time() - frame.stat().st_mtime < 5 and body.get("route") == route.read_text())
        except FileNotFoundError:
            fresh = False
        if not fresh:
            return jsonify(error="浏览器画面正在刷新"), 409
        event_id = uuid4().hex
        new = directory / "browser-click.tmp"
        new.write_text(json.dumps({**event, "id": event_id, "url": body["route"], "at": time()}))
        new.replace(pending)
        return jsonify(id=event_id), 202


@web.get("/jobs/<job_id>/files/<name>")
def download(job_id, name):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or not job_visibility(job) or name not in snapshot(job_id, job)["artifacts"]:
            abort(404)
        directory = Path(job["temp"].name)
        path = directory / name
        return send_file(path, as_attachment=True, download_name=name)
