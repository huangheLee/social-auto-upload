"""Read and check existing biliup sessions without refreshing them."""

import json
from pathlib import Path

import requests

ACCOUNT_INFO_URL = "https://api.bilibili.com/x/web-interface/nav"


class BilibiliAccountCheckBlocked(RuntimeError):
    pass


class BilibiliLoginRequired(RuntimeError):
    pass


def read_biliup_cookies(account_file):
    try:
        stored = json.loads(Path(account_file).read_text(encoding="utf-8"))
        return {item["name"]: item["value"] for item in stored["cookie_info"]["cookies"]}
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("无法读取 B 站会话文件，请检查账号会话格式") from exc


def check_biliup_session(account_file):
    session_id = read_biliup_cookies(account_file).get("SESSDATA")
    if not session_id:
        return False

    try:
        response = requests.get(
            ACCOUNT_INFO_URL, cookies={"SESSDATA": session_id},
            headers={"Referer": "https://www.bilibili.com/"}, timeout=12, allow_redirects=False,
        )
    except requests.RequestException:
        raise RuntimeError("连接 B 站登录状态接口失败，请检查服务器网络后重试") from None
    if response.status_code == 412:
        raise BilibiliAccountCheckBlocked("B 站登录状态接口返回 HTTP 412")
    if response.status_code != 200:
        raise RuntimeError(f"B 站登录状态接口返回 HTTP {response.status_code}，无法确认会话状态")
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("B 站登录状态接口返回了无法识别的响应") from None
    if not isinstance(payload, dict):
        raise RuntimeError("B 站登录状态接口返回了无法识别的响应")
    code = payload.get("code")
    if code == -101:
        return False
    data = payload.get("data")
    if code == 0 and isinstance(data, dict) and isinstance(data.get("isLogin"), bool):
        return data["isLogin"]
    raise RuntimeError(f"B 站登录状态接口返回异常（状态码 {code}），无法确认会话状态")
