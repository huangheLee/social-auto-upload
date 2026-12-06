"""bilibili 的命令参数与执行逻辑。"""
from __future__ import annotations
import asyncio
import json
from argparse import SUPPRESS
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uploader.bilibili_uploader.article import submit_article
from uploader.bilibili_uploader.runtime import run_biliup_command
from uploader.bilibili_uploader.session import BilibiliAccountCheckBlocked, check_biliup_browser_session, check_biliup_session
from uploader.bilibili_uploader.web_login import run_web_biliup_login
from utils.login_qrcode import web_login_qrcode_options
from utils.video_platform_options import BILIBILI_DECLARATIONS, NONE
from sau_commands.arguments import (
    SCHEDULE_FORMAT,
    add_runtime_flags,
    existing_file_path,
    has_interactive_terminal,
    parse_tags,
    resolve_account_file,
    schedule_value,
)


def register(platform_parsers):
    """声明本平台命令、参数及合法选项。"""
    schedule_help = SCHEDULE_FORMAT.replace("%", "%%")
    bilibili_parser = platform_parsers.add_parser("bilibili", help="Bilibili operations")
    bilibili_actions = bilibili_parser.add_subparsers(dest="action", required=True)

    for action_name in ("login", "check"):
        action_parser = bilibili_actions.add_parser(action_name, help=f"Bilibili {action_name}")
        action_parser.add_argument("--account", required=True, help="Bilibili user-defined account_name")

    bilibili_upload_video_parser = bilibili_actions.add_parser("upload-video", help="Upload one video to Bilibili")
    bilibili_upload_video_parser.add_argument("--account", required=True, help="Bilibili user-defined account_name")
    bilibili_upload_video_parser.add_argument("--file", required=True, type=existing_file_path, help="Video file path")
    bilibili_upload_video_parser.add_argument("--title", required=True, help="Video title")
    bilibili_upload_video_parser.add_argument("--desc", default="", help="Optional video description")
    bilibili_upload_video_parser.add_argument("--tid", required=True, type=int, help="Bilibili category id")
    bilibili_upload_video_parser.add_argument("--tags", default="", help="Comma-separated tags, such as tag1,tag2")
    bilibili_upload_video_parser.add_argument("--thumbnail", type=existing_file_path, help="Optional Bilibili cover image path")
    bilibili_upload_video_parser.add_argument("--allow-download", choices=("yes", "no"),
                                               help="Map download permission to Bilibili's remix permission")
    bilibili_upload_video_parser.add_argument(
        "--author-declaration", choices=(NONE, *BILIBILI_DECLARATIONS), default=NONE,
        help="Bilibili creation statement mapped from the author declaration settings",
    )
    bilibili_upload_video_parser.add_argument("--schedule", type=schedule_value, help=f"Schedule time in {schedule_help}")
    article = bilibili_actions.add_parser("upload-article", help="提交哔哩哔哩专栏长文")
    article.add_argument("--account", required=True)
    article.add_argument("--title", required=True)
    article.add_argument("--content-file", required=True, type=existing_file_path, help="HTML、Markdown 或 TXT 正文")
    article.add_argument("--category", type=int, help=SUPPRESS)
    article.add_argument("--cover", type=existing_file_path, help="专栏头图")
    article.add_argument("--originality", choices=("none", "original", "repost"), default="none")
    article.add_argument("--ai-generated", action="store_true", help="勾选 AI 辅助创作声明")
    article.add_argument("--prepare-only", action="store_true", help="仅保存专栏草稿")
    add_runtime_flags(article)


@dataclass(slots=True)
class BilibiliVideoUploadRequest:
    account_name: str
    video_file: Path
    title: str
    description: str
    tid: int
    tags: list[str]
    publish_date: datetime | int
    thumbnail_file: Path | None = None
    allow_download: str | None = None
    author_declaration: str = NONE


async def login_bilibili_account(account_name: str) -> dict:
    account_file = resolve_account_file("bilibili", account_name)
    qrcode_callback = web_login_qrcode_options().get("qrcode_callback")
    if qrcode_callback:
        run_web_biliup_login(account_file, qrcode_callback)
        return {"success": True, "message": "哔哩哔哩扫码登录成功", "account_file": str(account_file)}
    if not has_interactive_terminal():
        return {
            "success": False,
            "message": (
                "Bilibili login requires a local interactive terminal. "
                f"Please run `sau bilibili login --account {account_name}` yourself in a local terminal. "
                "If the terminal QR code does not render completely, open `./qrcode.png` and scan that image."
            ),
            "account_file": str(account_file),
        }

    result = run_biliup_command(["-u", str(account_file), "login"], interactive=True)
    success = result.returncode == 0
    return {
        "success": success,
        "message": (result.stderr or result.stdout or "").strip() or "Bilibili login completed" if success else (result.stderr or result.stdout or "").strip() or "Bilibili login failed",
        "account_file": str(account_file),
    }


async def check_bilibili_account(account_name: str) -> bool:
    account_file = resolve_account_file("bilibili", account_name)
    if not account_file.exists():
        return False
    try:
        return await asyncio.to_thread(check_biliup_session, account_file)
    except BilibiliAccountCheckBlocked:
        print("B 站登录状态接口返回 HTTP 412，改为在浏览器中核验 B 站首页登录状态。", flush=True)
        return await check_biliup_browser_session(account_file)


async def upload_bilibili_video(request: BilibiliVideoUploadRequest) -> Path:
    account_file = resolve_account_file("bilibili", request.account_name)
    if not account_file.exists():
        raise RuntimeError(
            f"Bilibili account file is missing: {account_file}. Run `sau bilibili login --account {request.account_name}` first."
        )

    arguments = [
        "-u",
        str(account_file),
        "upload",
        str(request.video_file),
        "--title",
        request.title,
        "--desc",
        request.description,
        "--tid",
        str(request.tid),
        # The new creation-statement field is supported by Bilibili's web
        # submission API; biliup's default app API silently ignores it.
        "--submit",
        "web",
    ]
    if request.tags:
        arguments.extend(["--tag", ",".join(request.tags)])
    if request.thumbnail_file:
        arguments.extend(["--cover", str(request.thumbnail_file)])
    if request.allow_download is not None:
        # biliup's --no-reprint uses 0 to allow remix and 1 to forbid it.
        arguments.extend(["--no-reprint", "0" if request.allow_download == "yes" else "1"])
    declaration_ids = {
        "内容无需标注": -1,
        "含AI生成内容": 1,
        "含虚构演绎内容": 2,
        "内容含营销信息": 3,
        "个人观点，仅供参考": 4,
    }
    declaration = request.author_declaration
    if declaration == "内容为转载":
        arguments.extend(["--copyright", "2"])
    elif declaration == "内容为自制：未经作者允许，禁止转载":
        arguments.extend(["--copyright", "1", "--no-reprint", "1"])
    else:
        statement_id = declaration_ids.get(declaration, -1)
        # The creation statement is separate from the稿件 copyright type.
        # Bilibili only accepts copyright=1 (自制) or 2 (转载); sending 0
        # makes the API treat this as a repost and require a source URL.
        # Leave copyright to biliup's normal default and set only the selected
        # creation statement here.
        extra_fields = {"creation_statement": {"id": statement_id}}
        arguments.extend(["--extra-fields", json.dumps(extra_fields, ensure_ascii=False)])
    if isinstance(request.publish_date, datetime):
        arguments.extend(["--dtime", str(int(request.publish_date.timestamp()))])

    result = run_biliup_command(arguments)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "").strip() or "Bilibili upload failed")
    return account_file


async def run(args):
    """执行本平台命令；发布结果由平台实现核验。"""
    if args.action == "login":
        result = await login_bilibili_account(args.account)
        if not result["success"]:
            raise RuntimeError(result["message"])
        print(f"Bilibili login flow completed: {result['account_file']}")
        return 0

    if args.action == "check":
        is_valid = await check_bilibili_account(args.account)
        print("valid" if is_valid else "invalid")
        return 0 if is_valid else 1

    if args.action == "upload-article":
        await submit_article(
            resolve_account_file("bilibili", args.account), title=args.title, content_file=args.content_file,
            cover=args.cover, originality=args.originality, ai_generated=args.ai_generated,
            prepare_only=args.prepare_only, headless=args.headless,
        )
        return 0

    if args.action == "upload-video":
        request = BilibiliVideoUploadRequest(
            account_name=args.account,
            video_file=args.file,
            title=args.title,
            description=args.desc,
            tid=args.tid,
            tags=parse_tags(args.tags),
            publish_date=args.schedule or 0,
            thumbnail_file=args.thumbnail,
            allow_download=args.allow_download,
            author_declaration=args.author_declaration,
        )
        await upload_bilibili_video(request)
        print(f"Bilibili video upload submitted: {request.video_file}")
        return 0

    raise RuntimeError(f"Unsupported Bilibili action: {args.action}")
