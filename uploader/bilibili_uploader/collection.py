"""Resolve a Bilibili collection and add the submitted video by its returned ID."""
import asyncio
import json
import re

import requests

from uploader.bilibili_uploader.runtime import run_biliup_command
from uploader.bilibili_uploader.session import read_biliup_cookies
from utils.task_diagnostics import redact_task_output

MEMBER_ORIGIN = "https://member.bilibili.com"


def collection_section(account_file, name):
    result = run_biliup_command(["-u", str(account_file), "season", "list", "--json"], stream=False)
    if result.returncode:
        detail = redact_task_output((result.stderr or result.stdout or "").strip())[-1600:]
        raise RuntimeError(f"无法读取哔哩哔哩合集列表。{detail}")
    text = redact_task_output(result.stdout or "")
    try:
        start = next(match.start() for match in re.finditer(r"(?m)^\[\s*(?:\{|\])", text))
        entries, _ = json.JSONDecoder().raw_decode(text, start)
    except (StopIteration, ValueError) as exc:
        raise RuntimeError("哔哩哔哩合集列表返回了无法识别的结果") from exc
    matches = [item for item in entries if isinstance(item, dict) and (item.get("season") or {}).get("title") == name]
    if len(matches) != 1:
        reason = "未找到" if not matches else "存在多个同名"
        raise RuntimeError(f"哔哩哔哩账号下{reason}合集「{name}」，请核对合集名称")
    sections = (matches[0].get("sections") or {}).get("sections") or []
    section = next((item for item in sections if item.get("title") == "正片"), sections[0] if sections else {})
    section_id = section.get("id")
    if type(section_id) is not int or section_id <= 0:
        raise RuntimeError(f"合集「{name}」没有可投稿的小节")
    return section_id


def submitted_video_ids(output):
    for line in reversed(redact_task_output(output or "").splitlines()):
        if not re.search(r'ResponseData\s*\{\s*code:\s*0\b|["\x27]code["\x27]\s*:\s*0\b', line):
            continue
        bvid = re.search(r'"bvid"\s*:\s*(?:String\()?"(BV[a-zA-Z0-9]{10})"', line)
        aid = re.search(r'"aid"\s*:\s*(?:Number\()?([1-9]\d*)\b', line)
        if aid or bvid:
            return (int(aid[1]) if aid else None, bvid[1] if bvid else None)
    return None, None


def add_from_creator_archive(account_file, section_id, aid):
    """Read the creator's own parts so a video need not be publicly visible yet."""
    cookies = read_biliup_cookies(account_file)
    csrf = cookies.get("bili_jct")
    if not csrf or not cookies.get("SESSDATA"):
        return False
    with requests.Session() as session:
        session.cookies.update(cookies)
        session.headers.update({"Origin": MEMBER_ORIGIN, "Referer": MEMBER_ORIGIN + "/platform/",
                                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/143.0.0.0 Safari/537.36"})
        try:
            response = session.get(MEMBER_ORIGIN + "/x/web/archive/videos", params={"aid": aid},
                                   timeout=(5, 10), allow_redirects=False)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError):
            return False
        if not isinstance(payload, dict) or payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
            return False
        data = payload["data"]
        archive, parts = data.get("archive"), data.get("videos")
        if not isinstance(archive, dict) or not isinstance(parts, list) or not parts or not isinstance(parts[0], dict):
            return False
        cid = parts[0].get("cid")
        title = archive.get("title")
        if archive.get("aid") != aid or type(cid) is not int or cid <= 0 or not isinstance(title, str) or not title:
            return False
        response = session.post(
            MEMBER_ORIGIN + "/x2/creative/web/season/section/episodes/add", params={"csrf": csrf},
            json={"sectionId": section_id, "episodes": [{"aid": aid, "cid": cid, "title": title, "charging_pay": 0}],
                  "csrf": csrf},
            timeout=(5, 15), allow_redirects=False,
        )
        if response.status_code != 200:
            raise RuntimeError(f"哔哩哔哩合集接口返回 HTTP {response.status_code}")
        result = response.json()
        if not isinstance(result, dict) or "code" not in result:
            raise RuntimeError("哔哩哔哩合集接口未返回可确认的结果")
        if result.get("code") != 0:
            raise RuntimeError(f"哔哩哔哩合集接口拒绝：{redact_task_output(str(result.get('message') or result.get('code')))}")
        return True


async def add_video_to_collection(account_file, section_id, video_id, aid):
    if aid is not None:
        try:
            if await asyncio.to_thread(add_from_creator_archive, account_file, section_id, aid):
                return
        except (requests.RequestException, ValueError) as exc:
            # The add request may already have reached the platform.
            raise RuntimeError("未能确认哔哩哔哩合集接口的结果，请在创作中心核对。") from exc
    arguments = ["-u", str(account_file), "season", "add", str(section_id), "--vid", video_id]
    for delay in (0, 2, 4, 8):
        if delay:
            await asyncio.sleep(delay)
        result = run_biliup_command(arguments)
        if not result.returncode:
            return
        detail = redact_task_output((result.stderr or result.stdout or "").strip())[-1600:]
        # Biliup labels lookup errors before it sends the add request. Only those errors are safe to retry.
        if "查询稿件" not in detail:
            break
    raise RuntimeError(detail or "哔哩哔哩未确认加入合集")
