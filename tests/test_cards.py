import json
import os
import unittest
from unittest.mock import patch

from cards import admin_card, help_card, search_card, status_card
from music_api import Track


class CardTests(unittest.TestCase):
    def test_game_controls_are_not_exposed_in_kook_cards(self):
        cards = [
            help_card(),
            admin_card(is_admin=True, admins=["1"]),
            admin_card(is_admin=False, admins=[]),
            status_card(
                bot_name="bot",
                bot_id="1",
                online=True,
                music_enabled=True,
                current=None,
                paused=False,
                queue_len=0,
                guilds=["guild"],
                loop_mode="off",
            ),
        ]
        for card in cards:
            text = json.dumps(card, ensure_ascii=False)
            self.assertNotIn("刷新游戏", text)
            self.assertNotIn("游戏状态", text)
            self.assertNotIn("admin:refresh_game", text)

    def test_help_card_title_uses_configured_name(self):
        with patch.dict(os.environ, {"KOOK_MENU_TITLE": "测试机器人"}):
            text = json.dumps(help_card(), ensure_ascii=False)
        self.assertIn("测试机器人 中文菜单", text)
        self.assertNotIn("KookBot 中文菜单", text)

    def test_search_card_uses_action_groups_not_section_accessories(self):
        tracks = [
            Track("qq", "1", "晴天", "周杰伦"),
            Track("netease", "2", "晴天", "周杰伦"),
        ]
        card = search_card("晴天", tracks, "sid", "全部")
        modules = card[0]["modules"]
        self.assertFalse(any("accessory" in module for module in modules))
        values = [
            button["value"]
            for module in modules
            if module.get("type") == "action-group"
            for button in module.get("elements", [])
        ]
        self.assertIn("music:pick:sid:0", values)
        self.assertIn("music:pick:sid:1", values)

    def test_help_card_shows_current_loop_mode(self):
        text = json.dumps(help_card(loop_mode="one"), ensure_ascii=False)
        self.assertIn("当前循环模式：**单曲循环**", text)


if __name__ == "__main__":
    unittest.main()
