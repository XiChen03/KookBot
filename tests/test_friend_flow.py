import os
import unittest
from unittest.mock import patch

from kook_rest import FriendRequest, KookAPIError
from worker import _accept_pending_friends


class FakeFriendRest:
    def __init__(self, requests):
        self.requests = requests
        self.accepted = []
        self.messages = []
        self.fail_accept = False

    async def fetch_friend_requests(self):
        return self.requests

    async def handle_friend_request(self, request_id, accept):
        if self.fail_accept:
            raise KookAPIError("accept failed", code=500)
        self.accepted.append((request_id, accept))

    async def send_direct_message(self, user_id, content, *, msg_type=9):
        self.messages.append((user_id, content, msg_type))
        return {"msg_id": "m1"}


class FriendFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_accepts_incoming_and_sends_welcome(self):
        rest = FakeFriendRest(
            [
                FriendRequest(1, "u1", "小明", False),
                FriendRequest(2, "u2", "自己发出的", True),
            ]
        )
        seen = set()
        with patch.dict(
            os.environ,
            {
                "KOOK_AUTO_ACCEPT_FRIENDS": "true",
                "KOOK_FRIEND_WELCOME_MESSAGE": "欢迎 {nickname}！",
            },
        ):
            self.assertEqual(await _accept_pending_friends(rest, seen), 1)
            self.assertEqual(await _accept_pending_friends(rest, seen), 0)
        self.assertEqual(rest.accepted, [(1, True)])
        self.assertEqual(rest.messages, [("u1", "欢迎 小明！", 9)])
        self.assertEqual(seen, {1})

    async def test_empty_welcome_only_accepts(self):
        rest = FakeFriendRest([FriendRequest(1, "u1", "小明", False)])
        with patch.dict(os.environ, {"KOOK_FRIEND_WELCOME_MESSAGE": ""}):
            self.assertEqual(await _accept_pending_friends(rest, set()), 1)
        self.assertEqual(rest.accepted, [(1, True)])
        self.assertEqual(rest.messages, [])

    async def test_accept_failure_is_not_marked_seen(self):
        rest = FakeFriendRest([FriendRequest(1, "u1", "小明", False)])
        rest.fail_accept = True
        seen = set()
        with patch.dict(os.environ, {"KOOK_FRIEND_WELCOME_MESSAGE": "欢迎"}):
            self.assertEqual(await _accept_pending_friends(rest, seen), 0)
        self.assertEqual(rest.accepted, [])
        self.assertEqual(rest.messages, [])
        self.assertEqual(seen, set())


if __name__ == "__main__":
    unittest.main()
