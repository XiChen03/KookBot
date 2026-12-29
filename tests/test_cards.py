import json
import os
import unittest
from unittest.mock import patch

from cards import admin_card, help_card, status_card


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


if __name__ == "__main__":
    unittest.main()
