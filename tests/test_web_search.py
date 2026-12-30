import unittest

from cards import bili_link_card, video_card, web_page_card, web_search_card
from web_page import WebPageInfo
from web_search import (
    BiliVideo,
    WebResult,
    _parse_bing_html,
    _strip_tags,
    extract_bvid,
)


class WebSearchTests(unittest.TestCase):
    def test_strip_bilibili_highlight_tags(self):
        value = '<em class="keyword">原神</em> &amp; 崩铁'
        self.assertEqual(_strip_tags(value), "原神 & 崩铁")

    def test_web_card_has_three_results_and_page_buttons(self):
        card = web_search_card(
            kind="bilibili",
            query="原神",
            page=2,
            total_pages=334,
            results=[WebResult("视频", "https://example.com/v", "简介", "作者")],
            has_more=True,
            session_id="sid",
        )
        self.assertIsInstance(card, list)
        text = str(card)
        self.assertIn("B站搜索", text)
        self.assertIn("第 2 / 334 页", text)
        self.assertIn("web:page:sid:3", text)
        self.assertIn("web:page:sid:1", text)

    def test_bvid_extraction(self):
        self.assertEqual(
            extract_bvid("看看 https://www.bilibili.com/video/BV1482CzvEVM?p=1"),
            "BV1482CzvEVM",
        )
        self.assertEqual(extract_bvid("BV1482CzvEVM"), "BV1482CzvEVM")
        self.assertIsNone(extract_bvid("没有视频号"))

    def test_video_and_web_page_cards(self):
        video = str(video_card("https://example.com/a.mp4", "测试视频"))
        self.assertIn("'type': 'video'", video)
        self.assertIn("https://example.com/a.mp4", video)
        page = web_page_card(
            WebPageInfo(
                url="https://example.com",
                title="示例",
                description="简介",
                image="https://example.com/a.jpg",
                site="example.com",
            )
        )
        page_text = str(page)
        self.assertIn("网页预览", page_text)
        self.assertIn("click': 'link'", page_text)
        self.assertIn("https://example.com", page_text)

    def test_bilibili_link_card(self):
        card = bili_link_card(
            BiliVideo(
                bvid="BV1482CzvEVM",
                title="B站测试",
                url="https://www.bilibili.com/video/BV1482CzvEVM",
                owner="UP主",
                cover="http://example.com/cover.jpg",
            )
        )
        text = str(card)
        self.assertIn("B站视频", text)
        self.assertIn("https://www.bilibili.com/video/BV1482CzvEVM", text)
        self.assertIn("https://example.com/cover.jpg", text)

    def test_bing_html_parser_keeps_web_order(self):
        page = (
            '<span>253,000 条结果</span>'
            '<li class="b_algo"><h2><a href="https://a.example">A 标题</a></h2>'
            "<p>A 摘要</p></li>"
            '<li class="b_algo"><h2><a href="https://b.example">B 标题</a></h2>'
            "<p>B 摘要</p></li>"
        )
        results, count = _parse_bing_html(page)
        self.assertEqual(count, 253000)
        self.assertEqual([item.title for item in results], ["A 标题", "B 标题"])
        self.assertEqual([item.url for item in results], ["https://a.example", "https://b.example"])
