"""Add a published video using Kuaishou's collection editor."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from patchright.async_api import Page, TimeoutError as BrowserTimeoutError

COLLECTION_EDITOR = "https://cp.kuaishou.com/article/publish/collection"
COLLECTION_MANAGER = "https://cp.kuaishou.com/article/manage/collection"
CHINA_TIME = timezone(timedelta(hours=8))
DRAWER_ROWS = ".video-list-drawer .video-drawer-list .video-item"
SELECTED_ROWS = ".selected-video-list-container .selected-list-item"


class KuaishouPostPublishError(RuntimeError):
    """Publishing succeeded, but collection membership could not be confirmed."""


def collection_id(value: str | None) -> str | None:
    value = (value or "").strip()
    if re.fullmatch(r"[0-9]+", value):
        return value
    if "://" not in value:
        return None
    url = urlsplit(value)
    ids = parse_qs(url.query, keep_blank_values=True).get("collectionId", [])
    if f"{url.scheme}://{url.netloc}{url.path}" == COLLECTION_EDITOR and len(ids) == 1:
        if re.fullmatch(r"[0-9]+", ids[0]):
            return ids[0]
    raise ValueError("快手合集请填写数字 ID 或快手创作者服务平台的合集编辑链接")


async def open_collection_editor(page: Page, name: str, reference: str | None) -> str:
    if reference:
        editor_url = f"{COLLECTION_EDITOR}?collectionId={reference}"
        await page.goto(editor_url, wait_until="domcontentloaded")
        return editor_url

    sidebar = page.locator(".sidebar")
    menu = sidebar.get_by_role("menuitem", name="合集管理", exact=True)
    if not await menu.is_visible():
        await sidebar.locator(".el-submenu__title").get_by_text("内容管理", exact=True).click(timeout=10000)
    await menu.click(timeout=12000)
    await page.wait_for_url(f"{COLLECTION_MANAGER}**", timeout=12000)

    manager = page.locator(".collection-manage__wrapper")
    rows = manager.locator(".collection-manage__list .list-item")
    try:
        await rows.first.wait_for(timeout=12000)
    except BrowserTimeoutError:
        raise RuntimeError(f"合集管理页没有加载出合集，未找到「{name}」") from None

    total_text = await manager.locator(".collection-manage__status__total").inner_text(timeout=8000)
    total = re.search(r"共\s*(\d+)\s*个合集", total_text)
    if not total:
        raise RuntimeError("无法确认快手合集列表的数量")
    count = await rows.count()
    while count < int(total[1]):
        await manager.locator(".auto-load-list").evaluate("list => list.scrollIntoView({block: 'end'})")
        await rows.nth(count).wait_for(timeout=8000)
        count = await rows.count()

    # The status badge is a separate child of the title, such as 「已下线」.
    title = f".list-item__detail__title:text-is({json.dumps(name, ensure_ascii=False)})"
    matches = rows.filter(has=page.locator(title))
    count = await matches.count()
    if count > 1:
        raise RuntimeError(f"有多个名为「{name}」的快手合集，请使用合集 ID 或编辑链接")
    if not count:
        raise RuntimeError(f"在快手合集管理页未找到「{name}」")
    await matches.hover(timeout=8000)
    await matches.get_by_text("编辑合集", exact=True).click(timeout=8000)
    await page.wait_for_url(re.compile(rf"^{re.escape(COLLECTION_EDITOR)}(?:[?#]|$)"), timeout=12000)
    return page.url


def caption_key(value: str) -> str:
    return " ".join(value.split())


async def published_work_id(page: Page, caption: str) -> str | None:
    title = f".video-item__detail__row__title:text-is({json.dumps(caption, ensure_ascii=False)})"
    rows = page.locator(".works-manage .video-item").filter(has=page.locator(title))
    try:
        await rows.first.wait_for(timeout=3500)
    except BrowserTimeoutError:
        return None
    if await rows.count() != 1:
        raise RuntimeError("作品管理有多条同文案的视频，无法确认本次投稿")
    cover = rows.locator("img.video-item__cover__img")
    if not await cover.count():
        return None
    src = await cover.get_attribute("src", timeout=3500) or ""
    return parse_qs(urlsplit(src).query).get("x-ks-ptid", [None])[0]


async def matching_works(page: Page, caption: str, *, selected: bool = False) -> list[dict]:
    return await page.locator(SELECTED_ROWS if selected else DRAWER_ROWS).evaluate_all(
        """(rows, {caption, selected}) => rows.flatMap((row, index) => {
            if (row.querySelector('.video-item__detail__atlas, .selected-list-item__detail__atlas')) return []
            const title = row.querySelector(selected ? '.selected-list-item__detail .title' : '.video-item__detail__title')
            if (title?.textContent.trim().replace(/\\s+/g, ' ') !== caption) return []
            const date = row.querySelector(selected ? '.selected-list-item__detail__date' : '.video-item__detail__date')
            const cover = row.querySelector(selected ? '.selected-list-item__cover img[src]' : '.video-item__cover img[src]')
            const photoId = cover && URL.parse(cover.src, document.baseURI)?.searchParams.get('x-ks-ptid')
            return [{
                index,
                date: date?.textContent.trim() ?? '',
                photoId,
                added: row.querySelector('.video-item__control__status')?.textContent.trim() === '已添加',
            }]
        })""",
        {"caption": caption, "selected": selected},
    )


async def open_work_drawer(page: Page) -> None:
    await page.get_by_role("button", name="添加作品", exact=True).click(timeout=12000)
    drawer = page.locator(".video-list-drawer")
    await drawer.get_by_placeholder("请输入筛选关键词").wait_for(timeout=8000)
    await drawer.locator(".video-drawer-list .video-item, .video-drawer-list .el-empty").or_(
        drawer.get_by_text(re.compile(r"^(暂无作品|暂无数据|暂无可添加作品)$"))
    ).first.wait_for(timeout=10000)


async def add_published_video(
    page: Page, editor_url: str, caption: str, submit_started: datetime, photo_id: str | None = None,
) -> None:
    eligible_dates = set()
    next_minute = submit_started.replace(second=0, microsecond=0)
    for attempt in range(5):
        if attempt:
            await asyncio.sleep(5)
            await page.goto(editor_url, wait_until="domcontentloaded")
        await open_work_drawer(page)
        last_minute = datetime.now(CHINA_TIME).replace(second=0, microsecond=0)
        # The drawer displays month, day and minute, without the year.
        while next_minute <= last_minute:
            eligible_dates.add(next_minute.strftime("发布于 %m-%d %H:%M"))
            next_minute += timedelta(minutes=1)
        matches = [
            work for work in await matching_works(page, caption)
            if work["date"] in eligible_dates and (photo_id is None or work["photoId"] == photo_id)
        ]
        if len(matches) > 1:
            raise RuntimeError("合集页面有多条同内容、同发布时段的作品，无法确认本次视频")
        if matches:
            break
    else:
        raise RuntimeError("合集页面尚未出现可唯一确认的本次视频，请在作品可用后手动归集")

    work = matches[0]
    if work["added"]:
        return
    row = page.locator(DRAWER_ROWS).nth(work["index"])
    await row.locator(".video-item__control__add-btn").click(timeout=8000)
    await row.get_by_text("已添加", exact=True).wait_for(timeout=5000)
    selected = await matching_works(page, caption, selected=True)
    date = work["date"].removeprefix("发布于 ")

    def is_selected_work(item):
        return item["date"].endswith(date) and (not work["photoId"] or item["photoId"] == work["photoId"])

    added = [item for item in selected if is_selected_work(item)]
    if len(added) != 1:
        raise RuntimeError("未能在合集编辑列表中确认已添加的视频")

    save = page.locator(".collection-container__btns").get_by_role("button", name="修改", exact=True)
    try:
        await save.click(trial=True, timeout=1500)
    except BrowserTimeoutError:
        # The open drawer can cover the page controls. Click its backdrop.
        await page.locator(".video-list-drawer").click(position={"x": 5, "y": 5}, timeout=3000)
    await save.click(timeout=8000)
    try:
        await page.wait_for_url("**/article/manage/collection**", timeout=8000)
    except BrowserTimeoutError:
        pass
    await page.goto(editor_url, wait_until="domcontentloaded")
    await page.locator("button.continue-add-btn").wait_for(timeout=12000)
    saved = await matching_works(page, caption, selected=True)
    if not any(is_selected_work(item) for item in saved):
        raise RuntimeError("重新打开合集后，未能确认视频已保存到合集")
