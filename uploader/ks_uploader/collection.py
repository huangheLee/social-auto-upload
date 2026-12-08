"""Add a published video using Kuaishou's collection editor."""
from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from patchright.async_api import Page, Response, TimeoutError as BrowserTimeoutError

COLLECTION_EDITOR = "https://cp.kuaishou.com/article/publish/collection"
COLLECTION_MANAGER = "https://cp.kuaishou.com/article/manage/collection"
COLLECTION_LIST_PATH = "/rest/cp/works/v2/collection/list"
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


async def find_collection_id(page: Page, name: str) -> str:
    def response_for_page(response: Response, number: int) -> bool:
        url = urlsplit(response.url)
        return (
            url.hostname == "cp.kuaishou.com" and url.path == COLLECTION_LIST_PATH
            and response.request.method == "POST" and response.request.post_data_json.get("page") == number
        )

    number = 1
    async with page.expect_response(lambda response: response_for_page(response, number), timeout=12000) as pending:
        await page.goto(COLLECTION_MANAGER, wait_until="domcontentloaded")
    matches = set()
    while True:
        response = await pending.value
        payload = await response.json()
        data = payload.get("data") or {}
        rows, total = data.get("list"), data.get("total")
        if not response.ok or payload.get("result") != 1 or not isinstance(rows, list) or type(total) is not int:
            raise RuntimeError("快手合集管理页未返回有效的合集列表")
        for row in rows:
            if row.get("title") == name:
                reference = str(row.get("collectionId"))
                if not re.fullmatch(r"[0-9]+", reference):
                    raise RuntimeError(f"快手合集「{name}」缺少有效的 ID")
                matches.add(reference)
        if len(matches) > 1:
            raise RuntimeError(f"有多个名为「{name}」的快手合集，请使用合集 ID 或编辑链接")
        page_size = response.request.post_data_json.get("count")
        if type(page_size) is not int or page_size <= 0:
            raise RuntimeError("无法确认快手合集列表的分页信息")
        if number * page_size >= total:
            break
        number += 1
        next_page = page.locator('.ant-pagination-next button, .el-pagination button.btn-next, button[aria-label="下一页"]').filter(visible=True)
        async with page.expect_response(lambda response: response_for_page(response, number), timeout=12000) as pending:
            await next_page.click(timeout=8000)
    if not matches:
        raise RuntimeError(f"在快手合集管理页未找到「{name}」")
    return matches.pop()


def caption_key(value: str) -> str:
    return " ".join(value.split())


async def matching_works(page: Page, caption: str, *, selected: bool = False) -> list[dict]:
    return await page.locator(SELECTED_ROWS if selected else DRAWER_ROWS).evaluate_all(
        """(rows, {caption, selected}) => rows.flatMap((row, index) => {
            if (row.querySelector('.video-item__detail__atlas, .selected-list-item__detail__atlas')) return []
            const title = row.querySelector(selected ? '.selected-list-item__detail .title' : '.video-item__detail__title')
            if (title?.textContent.trim().replace(/\\s+/g, ' ') !== caption) return []
            const date = row.querySelector(selected ? '.selected-list-item__detail__date' : '.video-item__detail__date')
            return [{
                index,
                date: date?.textContent.trim() ?? '',
                added: row.querySelector('.video-item__control__status')?.textContent.trim() === '已添加',
            }]
        })""",
        {"caption": caption, "selected": selected},
    )


async def open_work_drawer(page: Page, editor_url: str) -> None:
    await page.goto(editor_url, wait_until="domcontentloaded")
    await page.locator("button.continue-add-btn").click(timeout=12000)
    drawer = page.locator(".video-list-drawer")
    await drawer.get_by_placeholder("请输入筛选关键词").wait_for(timeout=8000)
    await drawer.locator(".video-drawer-list .video-item, .video-drawer-list .el-empty").or_(
        drawer.get_by_text(re.compile(r"^(暂无作品|暂无数据|暂无可添加作品)$"))
    ).first.wait_for(timeout=10000)


async def existing_work_dates(page: Page, editor_url: str, caption: str) -> set[str]:
    await open_work_drawer(page, editor_url)
    return {work["date"] for work in await matching_works(page, caption)}


async def add_published_video(
    page: Page, editor_url: str, caption: str, previous_dates: set[str], submit_started: datetime,
) -> None:
    first_minute = submit_started.replace(second=0, microsecond=0)
    last_minute = datetime.now(CHINA_TIME).replace(second=0, microsecond=0)
    # The drawer displays month, day and minute, without the year.
    eligible_dates = set()
    while first_minute <= last_minute:
        eligible_dates.add(first_minute.strftime("发布于 %m-%d %H:%M"))
        first_minute += timedelta(minutes=1)
    eligible_dates -= previous_dates

    for attempt in range(5):
        if attempt:
            await asyncio.sleep(5)
        await open_work_drawer(page, editor_url)
        matches = [
            work for work in await matching_works(page, caption)
            if work["date"] in eligible_dates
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
    added = [item for item in selected if item["date"].endswith(date)]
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
    saved_dates = {item["date"] for item in await matching_works(page, caption, selected=True)}
    if added[0]["date"] not in saved_dates:
        raise RuntimeError("重新打开合集后，未能确认视频已保存到合集")
