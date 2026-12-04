"""Persistent account groups and last observed login state."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from time import time


CHECK_INTERVAL = 60 * 60
LOGIN_GROUP_ENV = "SAU_LOGIN_GROUP_ID"


@contextmanager
def account_database(base):
    path = base / "db" / "web_accounts.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS account_groups (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS account_group_remarks (
                group_id INTEGER PRIMARY KEY REFERENCES account_groups(id) ON DELETE CASCADE,
                remark TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workspace_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                menus TEXT NOT NULL,
                allow_ungrouped INTEGER NOT NULL DEFAULT 0,
                session_version INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS workspace_user_groups (
                user_id INTEGER NOT NULL REFERENCES workspace_users(id) ON DELETE CASCADE,
                group_id INTEGER NOT NULL REFERENCES account_groups(id) ON DELETE CASCADE,
                PRIMARY KEY (user_id, group_id)
            );
            CREATE TABLE IF NOT EXISTS workspace_user_default_groups (
                user_id INTEGER PRIMARY KEY REFERENCES workspace_users(id) ON DELETE CASCADE,
                group_id INTEGER REFERENCES account_groups(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS accounts (
                platform TEXT NOT NULL,
                alias TEXT NOT NULL,
                group_id INTEGER REFERENCES account_groups(id) ON DELETE SET NULL,
                state TEXT NOT NULL DEFAULT 'unchecked',
                checked_at REAL,
                PRIMARY KEY (platform, alias)
            );
            CREATE TABLE IF NOT EXISTS account_remarks (
                platform TEXT NOT NULL,
                alias TEXT NOT NULL,
                remark TEXT NOT NULL,
                PRIMARY KEY (platform, alias)
            );
            CREATE TABLE IF NOT EXISTS video_platform_preferences (
                platform TEXT PRIMARY KEY,
                settings TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS publish_field_rules (
                platform TEXT NOT NULL,
                action TEXT NOT NULL,
                field TEXT NOT NULL,
                rule TEXT NOT NULL,
                PRIMARY KEY (platform, action, field)
            );
        """)
        yield connection


def record_check(base, platform, alias, state):
    with account_database(base) as connection:
        connection.execute("""
            INSERT INTO accounts (platform, alias, state, checked_at) VALUES (?, ?, ?, ?)
            ON CONFLICT(platform, alias) DO UPDATE SET state=excluded.state, checked_at=excluded.checked_at
        """, (platform, alias, state, time()))


def record_login(base, platform, alias, group_id):
    with account_database(base) as connection:
        if group_id is None:
            connection.execute("""
                INSERT INTO accounts (platform, alias, state) VALUES (?, ?, 'pending')
                ON CONFLICT(platform, alias) DO UPDATE SET state='pending', checked_at=NULL
            """, (platform, alias))
        else:
            set_cookie_group(base, platform, alias, group_id)
            connection.execute("""
                INSERT INTO accounts (platform, alias, group_id, state) VALUES (?, ?, ?, 'pending')
                ON CONFLICT(platform, alias) DO UPDATE SET
                    group_id=excluded.group_id, state='pending', checked_at=NULL
            """, (platform, alias, group_id or None))


def group_folder_names(base, group_ids):
    """Resolve group IDs to safe, human-readable directory names."""
    with account_database(base) as connection:
        names = {row["id"]: row["name"] for row in connection.execute("SELECT id, name FROM account_groups")}
    names[0] = "未分组"
    if any(type(group_id) is not int or group_id not in names for group_id in group_ids):
        raise ValueError("账号分组不存在")
    folders = []
    for group_id in dict.fromkeys(group_ids):
        name = names[group_id]
        clean = "".join("_" if char in '/\\<>:"|?*' or ord(char) < 32 else char for char in name).strip(" .")
        if not clean or clean != name or len(clean.encode("utf-8")) > 180:
            clean = f"{clean[:40] or '分组'}~{group_id}"
        folders.append(clean)
    return list(dict.fromkeys(folders))


def account_group_id(base, platform, alias):
    if not alias:
        return 0
    with account_database(base) as connection:
        row = connection.execute("SELECT group_id FROM accounts WHERE platform = ? AND alias = ?",
                                 (platform, alias)).fetchone()
    return (row["group_id"] or 0) if row else 0


def record_login_in_alias_group(base, platform, alias):
    group_id = account_group_id(base, platform, alias)
    if not group_id and alias != "未分组":
        with account_database(base) as connection:
            connection.execute("INSERT INTO account_groups (name) VALUES (?) ON CONFLICT(name) DO NOTHING", (alias,))
            group_id = connection.execute("SELECT id FROM account_groups WHERE name = ?", (alias,)).fetchone()["id"]
    record_login(base, platform, alias, group_id)
    return grouped_cookie_path(base, platform, alias, group_id)


def grouped_cookie_path(base, platform, alias, group_id):
    filename = f"{platform}_{alias}.json"
    if Path(filename).name != filename or "\\" in filename or "\x00" in filename:
        raise ValueError("账号别名不能包含路径字符")
    folder, = group_folder_names(base, [group_id])
    path = base / "cookies" / folder / filename
    if any(item.is_symlink() for item in (path.parent.parent, path.parent, path, path.with_suffix(".identity.json"))):
        raise ValueError("会话路径不能是符号链接")
    return path


def move_cookie_files(source, target):
    if source == target or not source.is_file():
        return
    files = [(source, target)]
    identity = source.with_suffix(".identity.json")
    if identity.exists() or identity.is_symlink():
        files.append((identity, target.with_suffix(".identity.json")))
    if any(old.is_symlink() or new.exists() or new.is_symlink() for old, new in files):
        raise ValueError("会话文件已存在或包含符号链接")
    target.parent.mkdir(parents=True, exist_ok=True)
    moved = []
    try:
        for old, new in files:
            old.rename(new)
            moved.append((old, new))
    except OSError:
        for old, new in reversed(moved):
            new.rename(old)
        raise


def resolve_cookie_path(base, platform, alias):
    path = grouped_cookie_path(base, platform, alias, account_group_id(base, platform, alias))
    flat = base / "cookies" / path.name
    if flat.is_symlink():
        raise ValueError("会话文件不能是符号链接")
    if not path.exists():
        move_cookie_files(flat, path)
    return path


def set_cookie_group(base, platform, alias, group_id):
    target = grouped_cookie_path(base, platform, alias, group_id)
    source = resolve_cookie_path(base, platform, alias)
    move_cookie_files(source, target)
