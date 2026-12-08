import asyncio
import unittest
from datetime import datetime
from html import escape

from patchright.async_api import async_playwright

from uploader.ks_uploader.collection import (
    CHINA_TIME,
    COLLECTION_EDITOR,
    COLLECTION_LIST_PATH,
    COLLECTION_MANAGER,
    add_published_video,
    collection_id,
    existing_work_dates,
    find_collection_id,
)


class KuaishouCollectionTests(unittest.TestCase):
    def test_collection_reference(self):
        self.assertEqual(collection_id("265551378"), "265551378")
        self.assertEqual(collection_id(f"{COLLECTION_EDITOR}?collectionId=265551378"), "265551378")
        self.assertIsNone(collection_id("杨勋03"))
        with self.assertRaises(ValueError):
            collection_id(f"{COLLECTION_EDITOR}?collectionId=123&collectionId=456")

    def test_add_video_and_verify_saved_membership(self):
        async def scenario():
            now = datetime.now(CHINA_TIME)
            editor = f"{COLLECTION_EDITOR}?collectionId=123"
            date = now.strftime("%m-%d %H:%M")
            full_date = now.strftime("%Y-%m-%d %H:%M")
            selected = f"""
                <div class="selected-list-item">
                    <div class="selected-list-item__detail">
                        <div class="title">新作品</div>
                        <div class="selected-list-item__detail__date">{full_date}</div>
                    </div>
                </div>
            """
            published = saved = False
            requested_saves = 0

            def row(title, timestamp, atlas=False, added=False):
                control = (
                    '<div class="video-item__control__status">已添加</div>' if added
                    else '<button class="video-item__control__add-btn">添加</button>'
                )
                return f"""
                    <div class="video-item">
                        <div class="video-item__detail__title">{title}</div>
                        <div class="video-item__detail__date">发布于 {timestamp}</div>
                        {'<div class="video-item__detail__atlas">图文</div>' if atlas else ''}
                        {control}
                    </div>
                """

            async def serve_editor(route):
                rows = row("新作品", "01-01 00:00") + row("新作品", date, atlas=True)
                if published:
                    rows += row("新作品", date, added=saved)
                await route.fulfill(content_type="text/html; charset=utf-8", body=f"""
                    <button class="continue-add-btn" onclick="drawer.hidden = false">添加作品</button>
                    <div class="selected-video-list-container" id="selected">{selected if saved else ''}</div>
                    <div class="collection-container__btns">
                        <button onclick="location.href = '/article/manage/collection'">修改</button>
                    </div>
                    <div class="video-list-drawer" id="drawer" hidden>
                        <input placeholder="请输入筛选关键词">
                        <div class="video-drawer-list">{rows}</div>
                    </div>
                    <script>
                        const newWork = document.querySelector('.video-item:last-child button');
                        newWork?.addEventListener('click', () => {{
                            newWork.outerHTML = '<div class="video-item__control__status">已添加</div>';
                            document.getElementById('selected').innerHTML = `{selected}`;
                        }});
                    </script>
                """)

            async def save_editor(route):
                nonlocal saved, requested_saves
                saved = True
                requested_saves += 1
                await route.fulfill(content_type="text/html; charset=utf-8", body=escape("合集管理"))

            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True, channel="chrome")
                page = await browser.new_page()
                await page.route(editor, serve_editor)
                await page.route("**/article/manage/collection", save_editor)
                previous = await existing_work_dates(page, editor, "新作品")
                self.assertEqual(previous, {"发布于 01-01 00:00"})
                published = True
                await add_published_video(page, editor, "新作品", previous, now)
                self.assertTrue(saved)
                await add_published_video(page, editor, "新作品", previous, now)
                self.assertEqual(requested_saves, 1)
                await browser.close()

        asyncio.run(scenario())

    def test_resolve_collection_from_paginated_management_responses(self):
        async def scenario():
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True, channel="chrome")
                page = await browser.new_page()
                first_title = "其他合集"
                requested_pages = []

                async def serve_manager(route):
                    await route.fulfill(content_type="text/html; charset=utf-8", body=f"""
                        <div class="ant-pagination-next"><button onclick="load(2)">下一页</button></div>
                        <script>
                            const load = page => fetch('{COLLECTION_LIST_PATH}?__NS_sig3=test', {{
                                method: 'POST', headers: {{'Content-Type': 'application/json'}},
                                body: JSON.stringify({{count: 1, page}}),
                            }});
                            load(1);
                        </script>
                    """)

                async def serve_list(route):
                    number = route.request.post_data_json["page"]
                    requested_pages.append(number)
                    await route.fulfill(json={"result": 1, "data": {"total": 2, "list": [{
                        "collectionId": 265551377 + number,
                        "title": first_title if number == 1 else "杨勋03",
                    }]}})

                await page.route(COLLECTION_MANAGER, serve_manager)
                await page.route(f"**{COLLECTION_LIST_PATH}**", serve_list)
                self.assertEqual(await find_collection_id(page, "杨勋03"), "265551379")
                first_title = "杨勋03"
                with self.assertRaisesRegex(RuntimeError, "有多个名为"):
                    await find_collection_id(page, "杨勋03")
                self.assertEqual(requested_pages, [1, 2, 1, 2])
                await browser.close()

        asyncio.run(scenario())
