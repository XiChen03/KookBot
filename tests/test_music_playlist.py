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

    def test_parse_netease_playlist_shape(self):
        tracks = MusicAPI._parse_netease_songs(
            [
                {
                    "id": 3677572827,
                    "name": "慢性病",
                    "ar": [{"name": "周深"}, {"name": "薛之谦"}],
                    "al": {"name": "音乐缘计划", "picUrl": "https://example.com/a.jpg"},
                    "dt": 263473,
                    "fee": 8,
                }
            ]
        )
        self.assertEqual(len(tracks), 1)
        track = tracks[0]
        self.assertEqual(track.source, "netease")
        self.assertEqual(track.source_id, "3677572827")
        self.assertEqual(track.artist, "周深 / 薛之谦")
        self.assertEqual(track.album, "音乐缘计划")
        self.assertEqual(track.duration, 263)
