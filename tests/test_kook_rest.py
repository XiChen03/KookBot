import math
import unittest

from aiohttp import web

from kook_rest import (
    FriendRequest,
    GameInfo,
    GuildMember,
    KookAPIError,
    KookREST,
    normalize_token,
)


class FakeKookServer:
    """一个最小的 KOOK API 假服务端，用于验证 REST 封装。"""

    def __init__(self) -> None:
        self.games = [
            {"id": index, "name": f"Game {index}", "type": 0, "icon": ""}
            for index in range(1, 61)
        ]
        self.activity_requests = []
        self.delete_activity_requests = []
        self.create_requests = []
        self.guilds = [{"id": "guild-1", "name": "测试服务器"}]
        self.friend_requests = [
            {
                "id": 7,
                "friend_info": {"id": "123", "nickname": "测试用户"},
                "own": False,
            },
            {
                "id": 8,
                "friend_info": {"id": "456", "nickname": "自己发出的"},
                "own": True,
            },
        ]
        self.handled_friend_requests = []
        self.direct_messages = []
        self.guild_members = [
            {
                "id": "123",
                "username": "xiaoming",
                "nickname": "小明",
                "identify_num": "0001",
                "bot": False,
            },
            {
                "id": "999",
                "username": "bot",
                "nickname": "机器人",
                "identify_num": "0002",
                "bot": True,
            },
        ]
        self.voice_channel_users_data = [
            {"id": "123", "username": "xiaoming", "nickname": "小明", "bot": False},
            {"id": "999", "username": "bot", "nickname": "机器人", "bot": True},
        ]
        self.force_auth_failure = False

    async def _auth_error(self, request):
        if self.force_auth_failure or request.headers.get("Authorization") != "Bot test-token":
            return web.json_response(
                {"code": 401, "message": "unauthorized", "data": {}},
                status=401,
            )
        return None

    async def user_me(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {"id": "1", "username": "七日世界bot", "bot": True},
            }
        )

    async def online_status(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {"online": True, "online_os": ["Websocket"]},
            }
        )

    async def game_list(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        page = int(request.query.get("page", "1"))
        page_size = int(request.query.get("page_size", "50"))
        start = (page - 1) * page_size
        items = self.games[start : start + page_size]
        page_total = math.ceil(len(self.games) / page_size) if self.games else 0
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {
                    "items": items,
                    "meta": {
                        "page": page,
                        "page_total": page_total,
                        "page_size": page_size,
                        "total": len(self.games),
                    },
                    "sort": {},
                },
            }
        )

    async def guild_list(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {
                    "items": self.guilds,
                    "meta": {
                        "page": 1,
                        "page_total": 1 if self.guilds else 0,
                        "page_size": 50,
                        "total": len(self.guilds),
                    },
                    "sort": {},
                },
            }
        )

    async def game_create(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        body = await request.json()
        self.create_requests.append(body)
        game = {
            "id": 999,
            "name": body["name"],
            "type": 0,
            "icon": body.get("icon", ""),
        }
        self.games.append(game)
        return web.json_response({"code": 0, "message": "操作成功", "data": game})

    async def game_activity(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        body = await request.json()
        self.activity_requests.append(body)
        return web.json_response({"code": 0, "message": "操作成功", "data": {}})

    async def game_delete_activity(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        body = await request.json()
        self.delete_activity_requests.append(body)
        return web.json_response({"code": 0, "message": "操作成功", "data": {}})

    async def friend_list(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {
                    "request": self.friend_requests,
                    "friend": [],
                    "blocked": [],
                },
            }
        )

    async def friend_handle(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        body = await request.json()
        self.handled_friend_requests.append(body)
        return web.json_response({"code": 0, "message": "操作成功", "data": True})

    async def direct_create(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        body = await request.json()
        self.direct_messages.append(body)
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {"msg_id": "direct-1"},
            }
        )

    async def guild_users(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {
                    "items": self.guild_members,
                    "meta": {
                        "page": 1,
                        "page_total": 1,
                        "page_size": 50,
                        "total": len(self.guild_members),
                    },
                },
            }
        )

    async def voice_channel_users(self, request):
        error = await self._auth_error(request)
        if error is not None:
            return error
        return web.json_response(
            {
                "code": 0,
                "message": "操作成功",
                "data": {"items": self.voice_channel_users_data},
            }
        )


class KookRESTTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.fake = FakeKookServer()
        app = web.Application()
        app.router.add_get("/api/v3/user/me", self.fake.user_me)
        app.router.add_get("/api/v3/user/get-online-status", self.fake.online_status)
        app.router.add_get("/api/v3/game", self.fake.game_list)
        app.router.add_get("/api/v3/guild/list", self.fake.guild_list)
        app.router.add_post("/api/v3/game/create", self.fake.game_create)
        app.router.add_post("/api/v3/game/activity", self.fake.game_activity)
        app.router.add_post(
            "/api/v3/game/delete-activity", self.fake.game_delete_activity
        )
        app.router.add_get("/api/v3/friend", self.fake.friend_list)
        app.router.add_get(
            "/api/v3/guild/user-list", self.fake.guild_users
        )
        app.router.add_get(
            "/api/v3/channel/user-list", self.fake.voice_channel_users
        )
        app.router.add_post(
            "/api/v3/friend/handle-request", self.fake.friend_handle
        )
        app.router.add_post(
            "/api/v3/direct-message/create", self.fake.direct_create
        )

        self.runner = web.AppRunner(app)
        await self.runner.setup()
        self.site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await self.site.start()
        port = self.site._server.sockets[0].getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}/api/v3"
        self.rest = KookREST("Bot test-token", base_url=self.base_url)

    async def asyncTearDown(self) -> None:
        await self.rest.close()
        await self.runner.cleanup()

    async def test_get_me_and_online_status(self) -> None:
        me = await self.rest.get_me()
        self.assertEqual(me["username"], "七日世界bot")
        status = await self.rest.get_online_status()
        self.assertTrue(status["online"])

    async def test_fetch_guilds(self) -> None:
        guilds = await self.rest.fetch_guilds()
        self.assertEqual(guilds, [{"id": "guild-1", "name": "测试服务器"}])

    async def test_fetch_games_follows_pagination(self) -> None:
        fake = self.fake
        fake.games = [
            {"id": index, "name": f"Game {index}", "type": 0, "icon": ""}
            for index in range(1, 51)
        ] + [{"id": 100, "name": "七日世界", "type": 0, "icon": "icon-url"}]

        games = await self.rest.fetch_games()

        self.assertEqual(len(games), 51)
        self.assertIn(GameInfo(100, "七日世界", 0, "icon-url"), games)

    async def test_resolve_exact_match_after_pagination(self) -> None:
        fake = self.fake
        fake.games = [
            {"id": index, "name": f"Game {index}", "type": 0, "icon": ""}
            for index in range(1, 51)
        ] + [
            {"id": 100, "name": "七日世界", "type": 0, "icon": ""},
            {"id": 101, "name": "七日世界：怪奇", "type": 0, "icon": ""},
        ]

        game = await self.rest.resolve_game("七日世界")

        self.assertEqual(game.id, 100)
        self.assertEqual(game.name, "七日世界")

    async def test_resolve_single_fuzzy_match(self) -> None:
        self.fake.games = [
            {"id": 123, "name": "Once Human（七日世界）", "type": 0, "icon": ""}
        ]
        game = await self.rest.resolve_game("七日世界")
        self.assertEqual(game.id, 123)

    async def test_resolve_ambiguous_matches_raises(self) -> None:
        self.fake.games = [
            {"id": 1, "name": "七日世界A", "type": 0, "icon": ""},
            {"id": 2, "name": "七日世界B", "type": 0, "icon": ""},
        ]
        with self.assertRaises(KookAPIError):
            await self.rest.resolve_game("七日世界")

    async def test_resolve_missing_without_create_raises(self) -> None:
        self.fake.games = []
        with self.assertRaises(KookAPIError):
            await self.rest.resolve_game("七日世界", allow_create=False)
        self.assertEqual(self.fake.create_requests, [])

    async def test_resolve_missing_can_create_game(self) -> None:
        self.fake.games = []
        game = await self.rest.resolve_game(
            "七日世界", allow_create=True, icon="https://example.com/icon.png"
        )
        self.assertEqual(game.id, 999)
        self.assertEqual(game.name, "七日世界")
        self.assertEqual(
            self.fake.create_requests,
            [{"name": "七日世界", "icon": "https://example.com/icon.png"}],
        )

    async def test_activity_posts_expected_json(self) -> None:
        await self.rest.set_game_activity(100)
        self.assertEqual(self.fake.activity_requests, [{"id": 100, "data_type": 1}])

    async def test_clear_activity_posts_expected_json(self) -> None:
        await self.rest.clear_game_activity()
        self.assertEqual(
            self.fake.delete_activity_requests, [{"data_type": 1}]
        )

    async def test_friend_requests_and_actions(self) -> None:
        requests = await self.rest.fetch_friend_requests()
        self.assertEqual(
            requests,
            [
                FriendRequest(7, "123", "测试用户", False),
                FriendRequest(8, "456", "自己发出的", True),
            ],
        )
        await self.rest.handle_friend_request(7, True)
        self.assertEqual(
            self.fake.handled_friend_requests,
            [{"id": 7, "accept": True}],
        )
        response = await self.rest.send_direct_message(
            "123", "欢迎 {nickname}", msg_type=9
        )
        self.assertEqual(response["msg_id"], "direct-1")
        self.assertEqual(
            self.fake.direct_messages,
            [
                {
                    "target_id": "123",
                    "content": "欢迎 {nickname}",
                    "type": 9,
                }
            ],
        )

    async def test_fetch_guild_members(self) -> None:
        members = await self.rest.fetch_guild_members("guild-1")
        self.assertEqual(
            members,
            [
                GuildMember("123", "xiaoming", "小明", "0001", False),
                GuildMember("999", "bot", "机器人", "0002", True),
            ],
        )

    async def test_fetch_voice_channel_users(self) -> None:
        users = await self.rest.fetch_voice_channel_users("voice-1")
        self.assertEqual([item["id"] for item in users], ["123", "999"])
        self.assertFalse(users[0]["bot"])

    async def test_auth_failure_is_reported_with_hint(self) -> None:
        bad = KookREST("wrong-token", base_url=self.base_url)
        try:
            with self.assertRaises(KookAPIError) as context:
                await bad.get_me()
        finally:
            await bad.close()
        self.assertEqual(context.exception.http_status, 401)
        self.assertIn("Bot Token", str(context.exception))

    def test_normalize_token_accepts_common_paste_forms(self) -> None:
        self.assertEqual(normalize_token("abc"), "abc")
        self.assertEqual(normalize_token("Bot abc"), "abc")
        self.assertEqual(normalize_token("'abc'"), "abc")
        self.assertEqual(normalize_token("  Bot  abc  "), "abc")


if __name__ == "__main__":
    unittest.main()
