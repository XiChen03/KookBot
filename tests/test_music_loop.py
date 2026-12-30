import unittest
from collections import deque

from music_api import Track
from music_manager import MusicManager


class MusicLoopTests(unittest.IsolatedAsyncioTestCase):
    async def test_single_loop_refreshes_stream_url(self):
        manager = object.__new__(MusicManager)
        manager.current = Track("qq", "mid", "歌名", "歌手")
        manager._history = deque()
        manager.loop_mode = "one"
        manager._position = 12.0
        manager._notified_current = True
        manager._current_url = "https://example.invalid/old"
        manager._current_headers = {"Cookie": "x"}
        manager._retry_decoder = False

        await manager._track_finished()

        self.assertIsNone(manager._current_url)
        self.assertEqual(manager._current_headers, {})
        self.assertFalse(manager._retry_decoder)
        self.assertEqual(manager._position, 0.0)
