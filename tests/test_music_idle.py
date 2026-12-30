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
        manager._idle_timeout = lambda: 360
        manager._session_epoch = 1
        manager._stop_requested = False
        return manager

    def test_human_detection(self):
        manager = self.make_manager([])
        self.assertTrue(
            manager._channel_has_human(
                [
                    {"id": "bot", "bot": True},
                    {"id": "human", "bot": False},
                ]
            )
        )
        self.assertFalse(
            manager._channel_has_human([{"id": "bot", "bot": True}])
        )

    def test_zero_idle_timeout_is_preserved(self):
        with patch.dict(
            "os.environ", {"KOOK_MUSIC_IDLE_LEAVE": "0"}
        ):
            self.assertEqual(MusicManager._idle_timeout(), 0)
