"""CLI 共用的路径、标签和时间参数规则。"""
from __future__ import annotations
import argparse
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable
from conf import BASE_DIR
from sau_accounts import LOGIN_GROUP_ENV, grouped_cookie_path, resolve_cookie_path
from utils.task_diagnostics import TASK_DEBUG_ENV, task_debug_line

SCHEDULE_FORMAT = "%Y-%m-%d %H:%M"

def has_interactive_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def resolve_account_file(platform: str, account_name: str) -> Path:
    base = Path(BASE_DIR)
    account_file = resolve_cookie_path(base, platform, account_name)
    login_group = os.environ.get(LOGIN_GROUP_ENV)
    if login_group is not None and not account_file.exists():
        account_file = grouped_cookie_path(base, platform, account_name, int(login_group))
    account_file.parent.mkdir(parents=True, exist_ok=True)
    if os.environ.get(TASK_DEBUG_ENV) == "1":
        status = "找到已有会话文件" if account_file.is_file() else "暂无会话文件"
        print(task_debug_line(f"账号会话路径已解析 · {platform} · {status}"), end="", flush=True)
    return account_file


def parse_tags(raw_tags: str | None) -> list[str]:
    if not raw_tags:
        return []

    tags: list[str] = []
    for item in raw_tags.split(","):
        cleaned = item.strip().lstrip("#")
        if cleaned:
            tags.append(cleaned)
    return tags


def parse_image_files(raw_files: Iterable[Path]) -> list[Path]:
    return [Path(file) for file in raw_files]


def parse_schedule(raw_schedule: str | None) -> datetime | int:
    if not raw_schedule:
        return 0
    return datetime.strptime(raw_schedule, SCHEDULE_FORMAT)


def existing_file_path(value: str) -> Path:
    path = Path(value)
    if not path.is_file():
        raise argparse.ArgumentTypeError(f"File not found: {value}")
    return path


def schedule_value(value: str):
    try:
        return parse_schedule(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid schedule '{value}'. Expected format: {SCHEDULE_FORMAT}"
        ) from exc


def add_runtime_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--debug", action="store_true", help="Enable debug mode")
    headless_group = parser.add_mutually_exclusive_group()
    headless_group.add_argument("--headed", dest="headless", action="store_false", help="Run with browser UI")
    headless_group.add_argument("--headless", dest="headless", action="store_true", help="Run in headless mode")
    parser.set_defaults(headless=True)
