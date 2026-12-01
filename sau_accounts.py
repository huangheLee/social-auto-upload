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
