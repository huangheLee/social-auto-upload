"""Storage for local collections and their platform names."""
from contextlib import closing, contextmanager
import json
import sqlite3

from sau_accounts import account_database

COLLECTION_TYPES = {
    "douyin": "shared",
    "kuaishou": "shared",
    "xiaohongshu": "shared",
    "bilibili": "independent",
    "tencent": "video",
    "wechat": "note",
}
COLLECTION_CONTENT_KINDS = {
    "none": (), "video": ("video",), "note": ("note",),
    "shared": ("video", "note"), "independent": ("video", "note"),
}


def collection_type(platform, enabled=True):
    return COLLECTION_TYPES.get(platform, "none") if enabled else "none"


def workspace_mapping_kind(platform, kind):
    mode = collection_type(platform)
    if mode == "shared" and kind in ("shared", "video", "note"):
        return "shared"
    if kind in COLLECTION_CONTENT_KINDS[mode]:
        return kind
    return None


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
    with account_database(base):
        pass
    with collection_database(base) as connection:
        connection.execute("ATTACH DATABASE ? AS account_data", (str(base / "db" / "web_accounts.db"),))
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
        if not connection.execute("SELECT 1 FROM collection_workspace_migrations WHERE name = 'shared_collection_mappings'").fetchone():
            connection.execute("BEGIN IMMEDIATE")
            migrations = {row["name"] for row in connection.execute("SELECT name FROM collection_workspace_migrations")}
            if "legacy_collections" not in migrations:
                migrate_collection_workspace(connection, accounts)
            if "platform_collection_groups" not in migrations:
                migrate_platform_collection_groups(connection, accounts)
            if "shared_collection_mappings" not in migrations:
                migrate_shared_collection_mappings(connection)
            connection.commit()
        yield connection


def migrate_platform_collection_groups(connection, accounts):
    """Copy formerly shared names into existing groups and keep each account's mapping with its group."""
    groups = [row["id"] for row in connection.execute("SELECT id FROM account_data.account_groups ORDER BY id")]
    membership = {(row["platform"], row["alias"]): row["group_id"] or 0 for row in connection.execute(
        "SELECT platform, alias, group_id FROM account_data.accounts"
    )}
    group_zero_mapping = connection.execute("""
        SELECT 1 FROM collection_mappings m
        LEFT JOIN account_data.accounts a ON a.platform = m.platform AND a.alias = m.alias
        WHERE COALESCE(a.group_id, 0) = 0 LIMIT 1
    """).fetchone()
    if not groups or group_zero_mapping or any(not membership.get(account, 0) for account in accounts):
        groups.insert(0, 0)
    connection.execute("""
        CREATE TABLE grouped_platform_collections (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL, name TEXT NOT NULL,
            UNIQUE (group_id, name)
        )
    """)
    connection.execute("""
        CREATE TABLE grouped_collection_mappings (
            platform_collection_id INTEGER NOT NULL REFERENCES grouped_platform_collections(id) ON DELETE CASCADE,
            platform TEXT NOT NULL, alias TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('video', 'note')),
            account_collection_id INTEGER NOT NULL REFERENCES account_collections(id) ON DELETE CASCADE,
            PRIMARY KEY (platform_collection_id, platform, alias, kind)
        )
    """)
    # Preserve old IDs once, then allocate fresh IDs for copies in the other groups.
    connection.execute("""
        INSERT INTO grouped_platform_collections (id, group_id, name)
        SELECT id, ?, name FROM platform_collections
    """, (groups[0],))
    connection.execute("""
        UPDATE sqlite_sequence SET seq = MAX(seq, COALESCE(
            (SELECT seq FROM sqlite_sequence WHERE name = 'platform_collections'), 0
        )) WHERE name = 'grouped_platform_collections'
    """)
    for group_id in groups[1:]:
        connection.execute("""
            INSERT INTO grouped_platform_collections (group_id, name)
            SELECT ?, name FROM platform_collections
        """, (group_id,))
    connection.execute("""
        INSERT INTO grouped_collection_mappings
        SELECT grouped.id, m.platform, m.alias, m.kind, m.account_collection_id
        FROM collection_mappings m
        JOIN platform_collections legacy ON legacy.id = m.platform_collection_id
        LEFT JOIN account_data.accounts a ON a.platform = m.platform AND a.alias = m.alias
        JOIN grouped_platform_collections grouped ON grouped.name = legacy.name AND grouped.group_id = COALESCE(a.group_id, 0)
    """)
    connection.execute("DROP TABLE collection_mappings")
    connection.execute("DROP TABLE platform_collections")
    connection.execute("ALTER TABLE grouped_platform_collections RENAME TO platform_collections")
    connection.execute("ALTER TABLE grouped_collection_mappings RENAME TO collection_mappings")
    connection.execute("INSERT INTO collection_workspace_migrations VALUES ('platform_collection_groups')")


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


def migrate_shared_collection_mappings(connection):
    connection.execute("""
        CREATE TABLE typed_collection_mappings (
            platform_collection_id INTEGER NOT NULL REFERENCES platform_collections(id) ON DELETE CASCADE,
            platform TEXT NOT NULL, alias TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('video', 'note', 'shared')),
            account_collection_id INTEGER NOT NULL REFERENCES account_collections(id) ON DELETE CASCADE,
            PRIMARY KEY (platform_collection_id, platform, alias, kind)
        )
    """)
    shared_platforms = [platform for platform, mode in COLLECTION_TYPES.items() if mode == "shared"]
    placeholders = ", ".join("?" for _ in shared_platforms)
    # Keep the existing video choice if the old video and note mappings disagreed.
    connection.execute(f"""
        INSERT OR IGNORE INTO typed_collection_mappings
        SELECT platform_collection_id, platform, alias,
               CASE WHEN platform IN ({placeholders}) THEN 'shared' ELSE kind END,
               account_collection_id
        FROM collection_mappings
        ORDER BY CASE kind WHEN 'video' THEN 0 ELSE 1 END
    """, shared_platforms)
    connection.execute("DROP TABLE collection_mappings")
    connection.execute("ALTER TABLE typed_collection_mappings RENAME TO collection_mappings")
    connection.execute("INSERT INTO collection_workspace_migrations VALUES ('shared_collection_mappings')")
