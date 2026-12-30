import unittest
from collections import deque
from unittest.mock import patch

from music_manager import MusicManager


class FakeRest:
    def __init__(self, users):
        self.users = users

    async def fetch_voice_channel_users(self, channel_id):
        return self.users


class MusicIdleTests(unittest.IsolatedAsyncioTestCase):
    def make_manager(self, users):
        manager = object.__new__(MusicManager)
        manager.rest = FakeRest(users)
        manager.paused = False
        manager.current = None
        manager.queue = deque()
        manager.voice_channel_id = "voice-1"
        manager._bot_id = "bot"
        manager._idle_since = None
        manager._voice_has_humans = None
        manager._last_voice_check = 0.0
        manager._idle_timeout = lambda: 360
        return manager

    async def test_humans_keep_bot_in_voice_forever(self):
        manager = self.make_manager(
            [
                {"id": "bot", "bot": True},
                {"id": "human", "bot": False},
            ]
        )
        with patch("music_manager.time.time", return_value=1000.0):
            self.assertFalse(await manager._idle_should_leave())
        with patch("music_manager.time.time", return_value=5000.0):
            self.assertFalse(await manager._idle_should_leave())
        self.assertIsNone(manager._idle_since)

    async def test_only_bot_leaves_after_360_seconds(self):
        manager = self.make_manager([{"id": "bot", "bot": True}])
        with patch("music_manager.time.time", return_value=1000.0):
            self.assertFalse(await manager._idle_should_leave())
        with patch("music_manager.time.time", return_value=1359.0):
            self.assertFalse(await manager._idle_should_leave())
        with patch("music_manager.time.time", return_value=1360.0):
            self.assertTrue(await manager._idle_should_leave())
