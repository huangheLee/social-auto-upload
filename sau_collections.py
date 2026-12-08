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
