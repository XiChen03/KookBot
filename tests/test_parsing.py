import unittest

from bot_features import (
    parse_playlist_link,
    parse_music_request,
    parse_qq_playlist_id,
    strip_kook_markup,
)


class ParsingTests(unittest.TestCase):
    def test_strip_kook_mention(self):
        self.assertEqual(strip_kook_markup("(met)123(met) 帮助"), "帮助")
        self.assertEqual(strip_kook_markup("(met)1(met)（met）帮助"), "（met）帮助")

    def test_default_music_request(self):
        self.assertEqual(parse_music_request("点歌 晴天", "点歌"), (None, "晴天"))
        self.assertEqual(parse_music_request("点歌：晴天", "点歌"), (None, "晴天"))

    def test_source_prefix_variants(self):
        cases = {
            "QQ点歌 晴天": ("qq", "晴天"),
            "QQ 点歌 晴天": ("qq", "晴天"),
            "qq音乐点歌 晴天": ("qq", "晴天"),
            "网易点歌 晴天": ("netease", "晴天"),
            "网易云点歌 晴天": ("netease", "晴天"),
            "点歌 QQ 晴天": ("qq", "晴天"),
            "点歌 网易云 晴天": ("netease", "晴天"),
            "QQ搜歌 晴天": ("qq", "晴天"),
            "网易 搜歌 晴天": ("netease", "晴天"),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                action = "搜歌" if "搜歌" in text else "点歌"
                self.assertEqual(parse_music_request(text, action), expected)

    def test_unrelated_text_is_not_a_music_request(self):
        self.assertEqual(parse_music_request("帮助", "点歌"), (None, ""))
        self.assertEqual(parse_music_request("这不是命令", "搜歌"), (None, ""))

    def test_qq_playlist_id_from_share_link(self):
        link = (
            "https://i2.y.qq.com/n3/other/pages/details/playlist.html"
            "?platform=11&appshare=android_qq&id=3090697143&ADTAG=qfshare"
        )
        self.assertEqual(parse_qq_playlist_id(link), "3090697143")
        self.assertEqual(parse_qq_playlist_id("3090697143"), "3090697143")
        self.assertIsNone(parse_qq_playlist_id("https://example.com/?id=1"))

    def test_playlist_link_source_detection(self):
        self.assertEqual(
            parse_playlist_link(
                "https://music.163.com/#/playlist?id=3779629"
            ),
            ("netease", "3779629"),
        )
        self.assertEqual(
            parse_playlist_link(
                "https://y.music.163.com/m/playlist?id=10017270914&userid=1"
            ),
            ("netease", "10017270914"),
        )
        self.assertEqual(
            parse_playlist_link(
                "https://y.qq.com/n/ryqq/playlist/3090697143"
            ),
            ("qq", "3090697143"),
        )


if __name__ == "__main__":
    unittest.main()
