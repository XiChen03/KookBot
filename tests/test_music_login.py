import unittest

from music_api import MusicAPI
from music_login import _cookie_header, _cookie_uin, _has_login_cookie


class MusicLoginTests(unittest.TestCase):
    def test_netease_cookie_detection(self):
        cookies = [
            {"name": "MUSIC_U", "value": "token", "domain": ".music.163.com"},
            {"name": "other", "value": "x", "domain": "example.com"},
        ]
        self.assertTrue(_has_login_cookie("netease", cookies))
        header = _cookie_header(cookies, "163.com")
        self.assertIn("MUSIC_U=token", header)
        self.assertNotIn("other=x", header)

    def test_qq_cookie_detection_and_uin(self):
        cookies = [
            {"name": "qqmusic_key", "value": "key", "domain": "y.qq.com"},
            {"name": "p_uin", "value": "o0123456789", "domain": ".qq.com"},
        ]
        self.assertTrue(_has_login_cookie("qq", cookies))
        self.assertEqual(_cookie_uin(cookies), "0123456789")
        header = _cookie_header(cookies, "qq.com")
        self.assertIn("qqmusic_key=key", header)

    def test_music_api_uses_netease_cookie(self):
        api = MusicAPI(netease_cookie="MUSIC_U=abc; __csrf=def")
        self.assertEqual(api._netease_headers()["Cookie"], "MUSIC_U=abc; __csrf=def")


if __name__ == "__main__":
    unittest.main()
