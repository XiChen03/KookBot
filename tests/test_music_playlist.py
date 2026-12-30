import unittest

from music_api import MusicAPI


class MusicPlaylistTests(unittest.TestCase):
    def test_parse_playlist_shape(self):
        tracks = MusicAPI._parse_qq_songs(
            [
                {
                    "songmid": "001Brlq13bShcG",
                    "songname": "敢问命运呐",
                    "albumname": "测试专辑",
                    "albummid": "002EDXyz4FDsO1",
                    "singer": [{"name": "戒掉玻璃心"}],
                    "interval": 120,
                    "pay": {"pay_play": 1},
                }
            ]
        )
        self.assertEqual(len(tracks), 1)
        track = tracks[0]
        self.assertEqual(track.source_id, "001Brlq13bShcG")
        self.assertEqual(track.title, "敢问命运呐")
        self.assertEqual(track.artist, "戒掉玻璃心")
        self.assertEqual(track.album, "测试专辑")
        self.assertTrue(track.vip)
