"""Submit a Bilibili column using the account's existing web session."""
from html import escape
import json
from mimetypes import guess_type
from pathlib import Path
from urllib.parse import urlsplit

import requests

from utils.article_render import load_article

CREATIVE_API = "https://api.bilibili.com/x/article/creative/"
UPLOAD_IMAGE_API = "https://api.bilibili.com/x/dynamic/feed/draw/upload_bfs"
ARTICLE_EDITOR = "https://member.bilibili.com/platform/upload/text"


def article_categories():
    try:
        response = requests.get("https://api.bilibili.com/x/article/categories", timeout=8)
        response.raise_for_status()
        payload = response.json()
        if payload["code"] != 0:
            raise ValueError("分类接口返回错误")
        return [
            {"id": child["id"], "label": f"{group['name']} / {child['name']}"}
            for group in payload["data"] for child in group.get("children") or []
        ]
    except (requests.RequestException, TypeError, KeyError, ValueError) as exc:
        raise RuntimeError("暂时无法读取 B 站专栏分类") from exc


def article_request(session, url, *, files=None, **data):
    try:
        response = session.post(url, data=data, files=files, timeout=30, allow_redirects=False)
        if response.status_code == 412:
            raise RuntimeError("B 站拒绝了专栏请求（HTTP 412），请在创作中心检查该账号能否正常投稿")
        if response.status_code != 200:
            raise RuntimeError(f"B 站专栏接口 HTTP {response.status_code}")
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise RuntimeError("未能读到 B 站专栏接口的响应，请先在创作中心核对稿件状态") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("B 站专栏接口返回了无法识别的响应")
    if payload.get("code") != 0:
        raise RuntimeError(f"B 站专栏接口返回 {payload.get('code')}：{payload.get('message', '')}")
    return payload.get("data") or {}


def upload_article_image(session, image, csrf):
    mime = guess_type(image.name)[0]
    if mime not in {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"}:
        raise ValueError(f"B 站不支持该图片格式：{image.name}")
    with image.open("rb") as stream:
        data = article_request(session, UPLOAD_IMAGE_API, csrf=csrf, biz="new_dyn", category="daily",
                               files={"file_up": (image.name, stream, mime)})
    url = data.get("image_url")
    parsed = urlsplit(url) if isinstance(url, str) else None
    if not parsed or parsed.scheme not in {"http", "https", ""} or not parsed.netloc:
        raise RuntimeError(f"B 站未返回图片地址：{image.name}")
    return parsed._replace(scheme="https").geturl()


def submit_article(account_file, *, title, content_file, category, cover=None, originality="none", prepare_only=False):
    try:
        stored = json.loads(Path(account_file).read_text(encoding="utf-8"))
        cookies = {cookie["name"]: cookie["value"] for cookie in stored["cookie_info"]["cookies"]}
        csrf = cookies["bili_jct"]
        if not csrf or not cookies["SESSDATA"]:
            raise ValueError("会话为空")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("B 站会话缺少网页投稿所需凭据，请重新扫码登录") from exc
    if category <= 0:
        raise ValueError("请输入有效的 B 站专栏分类 ID")
    document = load_article(content_file)
    cover = Path(cover).resolve() if cover else None
    with requests.Session() as session:
        session.headers.update({"Origin": "https://member.bilibili.com", "Referer": ARTICLE_EDITOR})
        for name, value in cookies.items():
            session.cookies.set(name, value, domain=".bilibili.com")
        assets = {}
        for image in dict.fromkeys([*document.images, *([cover] if cover else [])]):
            role = "正文配图和封面" if image == cover and image in document.images else "封面" if image == cover else "正文配图"
            print(f"正在上传 B 站专栏{role}：{image.name}", flush=True)
            try:
                assets[image] = upload_article_image(session, image, csrf)
            except (OSError, RuntimeError, ValueError) as exc:
                raise RuntimeError(f"B 站专栏{role}「{image.name}」上传失败，尚未创建草稿。{exc}") from exc
        parts = []
        image_attributes = iter(document.image_attributes)
        for part in document.parts:
            if isinstance(part, Path):
                alt = escape(next(image_attributes).get("alt") or "", quote=True)
                src = escape(assets[part], quote=True)
                parts.append(f'<img src="{src}" alt="{alt}">')
            else:
                parts.append(part)
        fields = {
            "title": title.strip(), "content": "".join(parts), "category": category,
            "original": int(originality == "original"), "reprint": int(originality == "repost"), "csrf": csrf,
        }
        if cover:
            fields["banner_url"] = assets[cover]
        draft = article_request(session, CREATIVE_API + "draft/addupdate", **fields)
        aid = draft.get("aid")
        if not aid:
            raise RuntimeError("B 站未返回专栏草稿 ID，请在创作中心核对")
        draft_url = f"{ARTICLE_EDITOR}/edit?aid={aid}"
        print(f"B 站专栏草稿已保存：{draft_url}", flush=True)
        if prepare_only:
            return
        try:
            result = article_request(session, CREATIVE_API + "article/submit", aid=aid, **fields)
        except RuntimeError as exc:
            raise RuntimeError(f"{exc}。稿件草稿：{draft_url}") from exc
        link = result.get("view_url")
        print(f"B 站专栏已提交平台审核{f' · {link}' if link else ''}。", flush=True)
