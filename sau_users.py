"""Managed workbench users and their explicit menu and account-group grants."""
import json
from pathlib import Path
import sqlite3

from werkzeug.security import check_password_hash, generate_password_hash

from sau_accounts import account_database


USER_MENUS = {
    "/publish-video": "发布视频",
    "/publish-note": "发布图文",
    "/api-sync": "接口对接",
    "/accounts": "账号集成",
    "/collections": "内容合集",
    "/author-declarations": "作者声明",
    "/platform-settings": "平台配置",
    "/groups": "分组管理",
    "/publish-rules": "命令行手册",
}


def public_user(connection, row):
    groups = [item["group_id"] for item in connection.execute(
        "SELECT group_id FROM workspace_user_groups WHERE user_id = ? ORDER BY group_id", (row["id"],),
    )]
    if row["allow_ungrouped"]:
        groups.insert(0, 0)
    saved_default = connection.execute(
        "SELECT group_id FROM workspace_user_default_groups WHERE user_id = ?", (row["id"],),
    ).fetchone()
    default_group = (saved_default["group_id"] or 0) if saved_default else None
    return {
        "id": row["id"], "username": row["username"], "menus": json.loads(row["menus"]),
        "group_ids": groups,
        "default_group_id": default_group if default_group in groups else None,
    }


def user_directory(base):
    with account_database(Path(base)) as connection:
        rows = connection.execute("SELECT * FROM workspace_users ORDER BY id").fetchall()
        groups = [dict(row) for row in connection.execute("SELECT id, name FROM account_groups ORDER BY id")]
        return {
            "users": [public_user(connection, row) for row in rows],
            "menus": [{"key": key, "label": label} for key, label in USER_MENUS.items()],
            "groups": [{"id": 0, "name": "未分组"}, *groups],
        }


def has_managed_users(base):
    path = Path(base) / "db" / "web_accounts.db"
    if not path.is_file():
        return False
    with account_database(Path(base)) as connection:
        return connection.execute("SELECT 1 FROM workspace_users LIMIT 1").fetchone() is not None


def authenticate_user(base, username, password):
    with account_database(Path(base)) as connection:
        row = connection.execute("SELECT * FROM workspace_users WHERE username = ?", (username,)).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            return {"id": row["id"], "version": row["session_version"]}


def load_session_user(base, credentials):
    if type(credentials.get("id")) is not int or type(credentials.get("version")) is not int:
        return None
    with account_database(Path(base)) as connection:
        row = connection.execute(
            "SELECT * FROM workspace_users WHERE id = ? AND session_version = ?",
            (credentials["id"], credentials["version"]),
        ).fetchone()
        return public_user(connection, row) if row else None


def save_user(base, body, administrator, user_id=None):
    if not isinstance(body, dict):
        raise ValueError("用户信息无效")
    username, password = body.get("username"), body.get("password", "")
    menus, groups = body.get("menus"), body.get("group_ids")
    default_group = body.get("default_group_id")
    if (not isinstance(username, str) or not 1 <= len(username) <= 64
            or any(not (char.isalnum() or char in "_.@-") for char in username)):
        raise ValueError("用户名须为 1–64 个字符，可用文字、数字和 _.@-")
    if username.casefold() == administrator.casefold():
        raise ValueError("该用户名由工作台管理员使用")
    if not isinstance(password, str) or (not user_id or password) and not 8 <= len(password) <= 128:
        raise ValueError("密码须为 8–128 个字符")
    if not isinstance(menus, list) or any(not isinstance(menu, str) or menu not in USER_MENUS for menu in menus):
        raise ValueError("菜单权限无效")
    if not isinstance(groups, list) or any(type(group) is not int or group < 0 for group in groups):
        raise ValueError("分组权限无效")
    if default_group is not None and (type(default_group) is not int or default_group not in groups):
        raise ValueError("默认全局分组必须在已授权的分组中")
    password_hash = generate_password_hash(password) if password else ""
    encoded = json.dumps(list(dict.fromkeys(menus)))
    try:
        with account_database(Path(base)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            valid_groups = {0, *(row["id"] for row in connection.execute("SELECT id FROM account_groups"))}
            if set(groups) - valid_groups:
                raise ValueError("所选分组已不存在，请刷新后再试")
            if user_id is None:
                user_id = connection.execute(
                    "INSERT INTO workspace_users (username, password_hash, menus, allow_ungrouped) VALUES (?, ?, ?, ?)",
                    (username, password_hash, encoded, 0 in groups),
                ).lastrowid
            else:
                if not connection.execute("""
                    UPDATE workspace_users SET username = ?, menus = ?, allow_ungrouped = ?,
                    password_hash = CASE WHEN ? THEN ? ELSE password_hash END,
                    session_version = session_version + ?
                    WHERE id = ?
                """, (username, encoded, 0 in groups, bool(password_hash), password_hash, bool(password_hash), user_id)).rowcount:
                    raise LookupError("用户不存在")
            connection.execute("DELETE FROM workspace_user_groups WHERE user_id = ?", (user_id,))
            connection.executemany(
                "INSERT INTO workspace_user_groups (user_id, group_id) VALUES (?, ?)",
                ((user_id, group) for group in sorted(set(groups) - {0})),
            )
            if "default_group_id" in body:
                connection.execute("DELETE FROM workspace_user_default_groups WHERE user_id = ?", (user_id,))
                if default_group is not None:
                    connection.execute(
                        "INSERT INTO workspace_user_default_groups (user_id, group_id) VALUES (?, ?)",
                        (user_id, default_group or None),
                    )
            connection.execute("""
                DELETE FROM workspace_user_default_groups
                WHERE user_id = ? AND (
                    (group_id IS NULL AND ? = 0) OR
                    (group_id IS NOT NULL AND group_id NOT IN (
                        SELECT group_id FROM workspace_user_groups WHERE user_id = ?
                    ))
                )
            """, (user_id, 0 in groups, user_id))
            row = connection.execute("SELECT * FROM workspace_users WHERE id = ?", (user_id,)).fetchone()
            return public_user(connection, row)
    except sqlite3.IntegrityError as exc:
        raise ValueError("用户名已存在") from exc


def delete_user(base, user_id):
    with account_database(Path(base)) as connection:
        return bool(connection.execute("DELETE FROM workspace_users WHERE id = ?", (user_id,)).rowcount)
