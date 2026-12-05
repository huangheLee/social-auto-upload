"""SAU 命令入口；平台参数与执行逻辑位于 sau_commands。"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import traceback
from time import monotonic
from typing import Sequence

from sau_commands import (
    article, douyin, kuaishou, xiaohongshu, bilibili, tencent, alipay, weibo,
    hupu, facebook, facebook_page, instagram, youtube, baijiahao, dayu, xueqiu, zhihu, wechat,
)
from sau_commands.arguments import resolve_account_file
from utils.publish_rules import validate_publish_fields
from utils.video_cover import VIDEO_COVER_FIELDS, validate_video_cover
from utils.task_diagnostics import (
    TASK_DEBUG_ENV, TaskBrowserDiagnostics, redact_task_output, task_browser_diagnostics, task_debug_line,
)


PLATFORMS = {
    "article": article,
    "douyin": douyin,
    "kuaishou": kuaishou,
    "xiaohongshu": xiaohongshu,
    "bilibili": bilibili,
    "tencent": tencent,
    "alipay": alipay,
    "weibo": weibo,
    "hupu": hupu,
    "facebook": facebook,
    "facebook-page": facebook_page,
    "instagram": instagram,
    "youtube": youtube,
    "baijiahao": baijiahao,
    "dayu": dayu,
    "xueqiu": xueqiu,
    "zhihu": zhihu,
    "wechat": wechat,
}


def build_parser(parser_class: type[argparse.ArgumentParser] = argparse.ArgumentParser) -> argparse.ArgumentParser:
    """组装平台命令；每个平台维护自己的参数和执行函数。"""
    parser = parser_class(prog="sau", description="CLI for social-auto-upload.")
    platform_parsers = parser.add_subparsers(dest="platform", required=True)
    for platform in PLATFORMS.values():
        platform.register(platform_parsers)
    return parser


async def dispatch(args: argparse.Namespace) -> int:
    """只按平台分发，不在入口重复平台的业务判断。"""
    if args.platform not in PLATFORMS:
        raise RuntimeError(f"Unsupported platform: {args.platform}")
    return await PLATFORMS[args.platform].run(args)


async def dispatch_with_diagnostics(args: argparse.Namespace) -> int:
    diagnostics = TaskBrowserDiagnostics()
    token = task_browser_diagnostics.set(diagnostics)
    try:
        try:
            code = await dispatch(args)
        except Exception:
            await diagnostics.report()
            raise
        if code:
            await diagnostics.report()
        return code
    finally:
        await diagnostics.close()
        task_browser_diagnostics.reset(token)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    debug = os.environ.get(TASK_DEBUG_ENV) == "1" or getattr(args, "debug", False)
    try:
        if debug:
            phase = ("检查发布字段和本地素材" if args.action.startswith("upload-") else
                     "准备账号会话检测" if args.action == "check" else
                     "准备平台登录" if args.action == "login" else "执行前置检查")
            print(task_debug_line(f"CLI 参数解析完成，正在{phase}。"), end="")
        validate_publish_fields(args.platform, args.action, vars(args))
        if args.action == "upload-video" and args.platform != "kuaishou":
            for field in VIDEO_COVER_FIELDS:
                cover = getattr(args, field, None)
                if cover:
                    if debug:
                        print(task_debug_line(f"正在校验视频封面尺寸 · {field}"), end="")
                    validate_video_cover(cover)
        started = monotonic()
        if debug:
            print(task_debug_line(f"前置校验完成，开始运行平台步骤 · {args.platform}/{args.action}"), end="")
        code = asyncio.run(dispatch_with_diagnostics(args) if debug else dispatch(args))
        if debug:
            print(task_debug_line(f"平台步骤执行完成 · 退出码 {code} · 用时 {monotonic() - started:.1f} 秒"), end="")
        return code
    except Exception as exc:
        print(redact_task_output(str(exc)), file=sys.stderr)
        if debug:
            print(redact_task_output(traceback.format_exc()), file=sys.stderr, end="")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
