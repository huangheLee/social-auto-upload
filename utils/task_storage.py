"""SQLite storage and durable working directories for the Web task queue."""
from collections import deque
from contextlib import closing, contextmanager
from datetime import date
import json
import os
from pathlib import Path
from shutil import rmtree
import sqlite3
from tempfile import mkdtemp
from time import time


class TaskDirectory:
    def __init__(self, name, mirrors=()):
        self.name = str(name)
        self.mirrors = [Path(path) for path in mirrors]

    @classmethod
    def create(cls, root, prefix):
        root.mkdir(parents=True, exist_ok=True)
        return cls(mkdtemp(prefix=prefix, dir=root))

    def cleanup(self):
        self.cleanup_mirrors()
        if Path(self.name).exists():
            rmtree(self.name)

    def cleanup_mirrors(self):
        while self.mirrors:
            target = self.mirrors[-1]
            if target.exists():
                rmtree(target)
            self.mirrors.pop()


@contextmanager
def task_database(base):
    path = base / "db" / "web_tasks.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                history TEXT NOT NULL,
                queue_order INTEGER NOT NULL,
                state TEXT NOT NULL,
                payload TEXT NOT NULL,
                deleted_at REAL
            )
        """)
        yield connection


def json_value(value):
    if isinstance(value, (deque, set)):
        return list(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Unsupported task data type: {type(value).__name__}")


def save_tasks(base, entries, *, removed=()):
    rows = []
    for job_id, history, order, job in entries:
        payload = {key: value for key, value in job.items()
                   if key not in {"temp", "cli_process", "publish_grant", "_storage", "_last_log_save"}}
        temp = job["temp"]
        payload["temp"] = {"name": temp.name, "mirrors": temp.mirrors if isinstance(temp, TaskDirectory) else []}
        rows.append((job_id, history, order, job["state"],
                     json.dumps(payload, ensure_ascii=False, default=json_value)))
    with task_database(base) as connection:
        connection.executemany("""
            INSERT INTO tasks (id, history, queue_order, state, payload) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET queue_order = excluded.queue_order,
                state = excluded.state, payload = excluded.payload
            WHERE tasks.deleted_at IS NULL
        """, rows)
        set_deleted_at(connection, removed)


def load_tasks(base):
    with task_database(base) as connection:
        return [(job_id, history, order, json.loads(payload)) for job_id, history, order, payload
                in connection.execute("""
                    SELECT id, history, queue_order, payload FROM tasks
                    WHERE deleted_at IS NULL ORDER BY queue_order, rowid
                """)]


def mark_tasks_deleted(base, ids):
    with task_database(base) as connection:
        set_deleted_at(connection, ids)


def set_deleted_at(connection, ids):
    deleted_at = time()
    connection.executemany(
        "UPDATE tasks SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
        [(deleted_at, job_id) for job_id in ids],
    )
