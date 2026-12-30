import unittest
from datetime import datetime
from unittest.mock import AsyncMock

from cards import delta_password_card
from delta_password import (
    DeltaPasswordData,
    DeltaPasswordEntry,
    DeltaPasswordService,
    _date_matches,
    normalize_map_name,
)


class DeltaPasswordTests(unittest.IsolatedAsyncioTestCase):
    def test_map_name_normalization(self):
        self.assertEqual(normalize_map_name("零号大坝"), "零号大坝")
        self.assertEqual(normalize_map_name("AZ3核电站"), "AZ3")
        self.assertEqual(normalize_map_name("大坝"), "零号大坝")
        self.assertEqual(normalize_map_name("长弓"), "长弓溪谷")

    def test_date_matches(self):
        now = datetime(2026, 12, 31, 12, 0)
        self.assertTrue(_date_matches("12月31日每日密码已更新", now))
        self.assertFalse(_date_matches("12月30日每日密码已更新", now))

    async def test_fetch_18183(self):
        service = DeltaPasswordService()
        service._get_json = AsyncMock(
            return_value={
                "date": "2026-12-31",
                "updatedAt": "2026-12-30T16:50:01+00:00",
                "entries": {"零号大坝": "7586", "AZ3核电站": "4345"},
            }
        )
        data = await service._fetch_18183("2026-12-31")
        self.assertIsNotNone(data)
        self.assertEqual(data.source, "18183")
        self.assertEqual([entry.map_name for entry in data.entries], ["零号大坝", "AZ3"])
        self.assertEqual(data.updated_at, "00:50")

    async def test_fetch_structured_tmini(self):
        service = DeltaPasswordService()
        service._get_json = AsyncMock(
            return_value={
                "status": "success",
                "data": {
                    "update_date": "每日密码已更新",
                    "passwords": [
                        {
                            "map_name": "零号大坝",
                            "password": "7586",
                            "location_info": {"description": "变电站附近"},
                        }
                    ],
                },
            }
        )
        data = await service._fetch_structured("2026-12-31")
        self.assertIsNotNone(data)
        self.assertEqual(data.source, "Tmini")
        self.assertEqual(data.entries[0].location, "变电站附近")

    def test_delta_card(self):
        data = DeltaPasswordData(
            date="2026-12-31",
            entries=[
                DeltaPasswordEntry("零号大坝", "7586", "变电站附近")
            ],
            updated_at="00:50",
            source="18183 + Tmini",
        )
        card = delta_password_card(data, data.entries)
        text = str(card)
        self.assertIn("三角洲行动", text)
        self.assertIn("7586", text)
        self.assertIn("18183 + Tmini", text)
