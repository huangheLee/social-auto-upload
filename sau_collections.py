"""Storage for local collections and their platform names."""
from contextlib import closing, contextmanager
import json
import sqlite3


@contextmanager
def collection_database(base):
    path = base / "db" / "web_collections.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS collections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK (kind IN ('video', 'note')),
                name TEXT NOT NULL,
                mappings TEXT NOT NULL,
                UNIQUE (kind, name)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS collection_platform_options (
                kind TEXT NOT NULL,
                platform TEXT NOT NULL,
                names TEXT NOT NULL,
                PRIMARY KEY (kind, platform)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS collection_accounts (
                platform TEXT NOT NULL,
                alias TEXT NOT NULL,
                kinds TEXT NOT NULL,
                PRIMARY KEY (platform, alias)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS author_declaration_mappings (
                unified_value TEXT PRIMARY KEY,
                mappings TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS video_author_declaration_status (
                unified_value TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
            )
        """)
        yield connection


def collection_record(row):
    return {**dict(row), "mappings": json.loads(row["mappings"])}


def platform_collection_kind(kind, platform):
    return kind if platform == "bilibili" else "shared"


@contextmanager
def collection_workspace_database(base, accounts):
    with collection_database(base) as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS platform_collections (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS account_collections (
                id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT NOT NULL, alias TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('video', 'note', 'shared')), name TEXT NOT NULL,
                UNIQUE (platform, alias, kind, name)
            );
            CREATE TABLE IF NOT EXISTS collection_mappings (
                platform_collection_id INTEGER NOT NULL REFERENCES platform_collections(id) ON DELETE CASCADE,
                platform TEXT NOT NULL, alias TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('video', 'note')),
                account_collection_id INTEGER NOT NULL REFERENCES account_collections(id) ON DELETE CASCADE,
                PRIMARY KEY (platform_collection_id, platform, alias, kind)
            );
            CREATE TABLE IF NOT EXISTS collection_workspace_migrations (
                name TEXT PRIMARY KEY
            );
        """)
        if not connection.execute("SELECT 1 FROM collection_workspace_migrations").fetchone():
            connection.execute("BEGIN IMMEDIATE")
            if not connection.execute("SELECT 1 FROM collection_workspace_migrations").fetchone():
                migrate_collection_workspace(connection, accounts)
            connection.commit()
        yield connection


def migrate_collection_workspace(connection, accounts):
    by_platform = {}
    for platform, alias in accounts:
        by_platform.setdefault(platform, []).append(alias)

    def save_name(platform, alias, kind, name):
        key = (platform, alias, kind, name)
        connection.execute("""
            INSERT OR IGNORE INTO account_collections (platform, alias, kind, name) VALUES (?, ?, ?, ?)
        """, key)
        return connection.execute("""
            SELECT id FROM account_collections WHERE platform = ? AND alias = ? AND kind = ? AND name = ?
        """, key).fetchone()["id"]

    for option in connection.execute("SELECT * FROM collection_platform_options"):
        platform = option["platform"]
        kind = platform_collection_kind(option["kind"], platform)
        for alias in by_platform.get(platform, ()):
            for name in json.loads(option["names"]):
                save_name(platform, alias, kind, name)

    for row in connection.execute("SELECT * FROM collections ORDER BY id"):
        connection.execute("INSERT OR IGNORE INTO platform_collections (name) VALUES (?)", (row["name"],))
        collection_id = connection.execute("SELECT id FROM platform_collections WHERE name = ?", (row["name"],)).fetchone()["id"]
        for platform, name in json.loads(row["mappings"]).items():
            for alias in by_platform.get(platform, ()):
                account_id = save_name(platform, alias, platform_collection_kind(row["kind"], platform), name)
                connection.execute("INSERT INTO collection_mappings VALUES (?, ?, ?, ?, ?)",
                                   (collection_id, platform, alias, row["kind"], account_id))
    connection.execute("INSERT INTO collection_workspace_migrations VALUES ('legacy_collections')")
