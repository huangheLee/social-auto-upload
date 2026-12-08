import asyncio
import unittest
from datetime import datetime

from patchright.async_api import async_playwright

from uploader.ks_uploader.collection import (
    CHINA_TIME,
    COLLECTION_EDITOR,
    COLLECTION_MANAGER,
    add_published_video,
    collection_id,
    open_collection_editor,
    published_work_id,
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
            works = "https://cp.kuaishou.com/article/manage/video?status=2&from=publish"
            date = now.strftime("%m-%d %H:%M")
            full_date = now.strftime("%Y-%m-%d %H:%M")
            selected = f"""
                <div class="selected-list-item">
                    <div class="selected-list-item__cover"><img src="data:,?x-ks-ptid=33"></div>
                    <div class="selected-list-item__detail">
                        <div class="title">新作品</div>
                        <div class="selected-list-item__detail__date">{full_date}</div>
                    </div>
                </div>
            """
            saved = False
            requested_saves = 0

            def row(title, timestamp, photo_id, atlas=False, added=False):
                control = (
                    '<div class="video-item__control__status">已添加</div>' if added
                    else '<div class="video-item__control__add-btn" style="width: 24px; height: 24px">+</div>'
                )
                return f"""
                    <div class="video-item">
                        <div class="video-item__cover"><img src="data:,?x-ks-ptid={photo_id}"></div>
                        <div class="video-item__detail__title">{title}</div>
                        <div class="video-item__detail__date">发布于 {timestamp}</div>
                        {'<div class="video-item__detail__atlas">图文</div>' if atlas else ''}
                        {control}
                    </div>
                """

            async def serve_editor(route):
                rows = row("新作品", date, "11") + row("新作品", date, "22", atlas=True)
                rows += row("新作品", date, "33", added=saved)
                await route.fulfill(content_type="text/html; charset=utf-8", body=f"""
                    <button class="continue-add-btn" onclick="drawer.hidden = false">添加作品</button>
                    <div class="selected-video-list-container" id="selected">{selected if saved else ''}</div>
                    <div class="collection-container__btns">
                        <button onclick="location.href = '/article/manage/collection?saved=1'">修改</button>
                    </div>
                    <div class="video-list-drawer" id="drawer" hidden>
                        <input placeholder="请输入筛选关键词">
                        <div class="video-drawer-list">{rows}</div>
                    </div>
                    <script>
                        const newWork = document.querySelector('.video-item:last-child .video-item__control__add-btn');
                        newWork?.addEventListener('click', () => {{
                            newWork.outerHTML = '<div class="video-item__control__status">已添加</div>';
                            document.getElementById('selected').innerHTML = `{selected}`;
                        }});
                    </script>
                """)

            async def serve_works(route):
                await route.fulfill(content_type="text/html; charset=utf-8", body=f"""
                    <section class="sidebar">
                        <div class="el-submenu__title" onclick="menu.hidden = false"><span>内容管理</span></div>
                        <ul id="menu" hidden><li role="menuitem" onclick="location.href='{COLLECTION_MANAGER}'">合集管理</li></ul>
                    </section>
                    <div class="works-manage"><div class="video-item">
                        <img class="video-item__cover__img" src="data:,?x-ks-ptid=33">
                        <div class="video-item__detail__row__title">新作品</div>
                    </div></div>
                """)

            async def serve_manager(route):
                nonlocal saved, requested_saves
                if route.request.url.endswith("?saved=1"):
                    saved = True
                    requested_saves += 1
                await route.fulfill(content_type="text/html; charset=utf-8", body=f"""
                    <div class="collection-manage__wrapper">
                        <div class="collection-manage__status__total">共1个合集</div>
                        <div class="collection-manage__list">
                            <div class="list-item" onmouseenter="this.querySelector('button').hidden = false">
                                <div class="list-item__detail__title"> 杨勋03 <span>已下线</span></div>
                                <button hidden onclick="location.href='{editor}'">编辑合集</button>
                            </div>
                        </div>
                    </div>
                """)

            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True, channel="chrome")
                page = await browser.new_page()
                await page.route(works, serve_works)
                await page.route(editor, serve_editor)
                await page.route(f"{COLLECTION_MANAGER}**", serve_manager)
                await page.goto(works)
                photo_id = await published_work_id(page, "新作品")
                self.assertEqual(photo_id, "33")
                self.assertEqual(await open_collection_editor(page, "杨勋03", None), editor)
                await add_published_video(page, editor, "新作品", now, photo_id)
                self.assertTrue(saved)
                await add_published_video(page, editor, "新作品", now, photo_id)
                self.assertEqual(requested_saves, 1)
                await browser.close()

        asyncio.run(scenario())

    def test_rejects_duplicate_collection_names_in_the_management_list(self):
        async def scenario():
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True, channel="chrome")
                page = await browser.new_page()
                works = "https://cp.kuaishou.com/article/manage/video"
                await page.route(works, lambda route: route.fulfill(body=f"""
                    <section class="sidebar"><div role="menuitem" onclick="location.href='{COLLECTION_MANAGER}'">合集管理</div></section>
                """, content_type="text/html; charset=utf-8"))
                await page.route(COLLECTION_MANAGER, lambda route: route.fulfill(body="""
                    <div class="collection-manage__wrapper">
                        <div class="collection-manage__status__total">共2个合集</div>
                        <div class="collection-manage__list">
                            <div class="list-item" style="height: 1500px"><div class="list-item__detail__title">同名合集</div></div>
                        </div>
                        <div class="auto-load-list"></div>
                    </div>
                    <script>
                        window.addEventListener('scroll', () => {
                            document.querySelector('.collection-manage__list').insertAdjacentHTML('beforeend',
                                '<div class="list-item"><div class="list-item__detail__title">同名合集</div></div>');
                        }, {once: true});
                    </script>
                """, content_type="text/html; charset=utf-8"))
                await page.goto(works)
                with self.assertRaisesRegex(RuntimeError, "有多个名为"):
                    await open_collection_editor(page, "同名合集", None)
                await browser.close()

        asyncio.run(scenario())
