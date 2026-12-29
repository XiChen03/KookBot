import unittest
from unittest.mock import patch

from bot_features import BotFeatures


class AdminCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_bot(self):
        bot = object.__new__(BotFeatures)
        bot.owner_ids = {"2103069767"}
        bot.bot_id = "1771615862"
        bot.replies = []
        bot.saved = []

        async def reply(channel_id, content):
            bot.replies.append(content)

        async def names():
            return {"2103069767": "曦辰丶", "999": "小明"}

        bot.reply = reply
        bot._member_name_map = names
        bot._save_extra_admins = lambda ids: bot.saved.append(set(ids))
        return bot

    async def test_owner_cannot_be_removed(self):
        bot = self.make_bot()
        with patch("bot_features.env_list", return_value=[]):
            await bot._handle_admin_mentions(
                "channel", "2103069767", "移除", ["2103069767"]
            )
        self.assertEqual(bot.replies[-1], "此用户为总管理员无法移除")
        self.assertEqual(bot.saved, [])

    async def test_add_extra_admin(self):
        bot = self.make_bot()
        with patch("bot_features.env_list", return_value=[]):
            await bot._handle_admin_mentions(
                "channel", "2103069767", "添加", ["999"]
            )
        self.assertEqual(bot.saved[-1], {"999"})
        self.assertIn("小明", bot.replies[-1])

    async def test_remove_extra_admin(self):
        bot = self.make_bot()
        with patch("bot_features.env_list", return_value=["999"]):
            await bot._handle_admin_mentions(
                "channel", "2103069767", "移除", ["999"]
            )
        self.assertEqual(bot.saved[-1], set())

    async def test_admin_display_uses_owner_name(self):
        bot = self.make_bot()
        with patch("bot_features.env_list", return_value=[]):
            owners, extras = await bot._admin_display()
        self.assertEqual(owners, ["曦辰丶"])
        self.assertEqual(extras, [])
