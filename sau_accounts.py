"""Persistent account groups and last observed login state."""
from contextlib import closing, contextmanager
import sqlite3
from time import time


CHECK_INTERVAL = 30 * 60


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
            CREATE TABLE IF NOT EXISTS accounts (
                platform TEXT NOT NULL,
                alias TEXT NOT NULL,
                group_id INTEGER REFERENCES account_groups(id) ON DELETE SET NULL,
                state TEXT NOT NULL DEFAULT 'unchecked',
                checked_at REAL,
                PRIMARY KEY (platform, alias)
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
