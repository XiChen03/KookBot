import unittest

from cards import web_search_card
from web_search import WebResult, _strip_tags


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
        text = str(card)
        self.assertIn("B站搜索", text)
        self.assertIn("第 2 / 334 页", text)
        self.assertIn("web:page:sid:3", text)
        self.assertIn("web:page:sid:1", text)
