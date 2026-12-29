import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import game_schedule
from game_schedule import (
    active_schedule,
    format_time,
    intervals_overlap,
    load_game_schedule,
    normalize_schedule,
    parse_time,
    save_game_schedule,
    schedule_entry_overlaps,
)


def entry(start: str, end: str, *, enabled: bool = True, game_id: int = 1) -> dict:
    return {
        "game_id": game_id,
        "game_name": f"游戏{game_id}",
        "start": start,
        "end": end,
        "enabled": enabled,
    }


class GameScheduleTests(unittest.TestCase):
    def test_parse_and_format_time(self):
        self.assertEqual(parse_time("20:00"), 1200)
        self.assertEqual(parse_time("9：05"), 545)
        self.assertEqual(format_time(1200), "20:00")
        for bad in ("24:00", "12:60", "12", "", "abc:00"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_time(bad)

    def test_intervals_overlap_including_midnight(self):
        self.assertTrue(intervals_overlap(1200, 1380, 1300, 1400))
        self.assertFalse(intervals_overlap(1200, 1380, 1380, 1400))
        self.assertTrue(intervals_overlap(1320, 120, 1380, 60))
        self.assertTrue(intervals_overlap(1320, 120, 0, 30))
        self.assertFalse(intervals_overlap(1320, 120, 120, 1320))

    def test_active_schedule_boundaries(self):
        data = {"fallback": True, "schedules": [entry("20:00", "23:00")]}
        self.assertIsNone(active_schedule(data, now=datetime(2026, 1, 1, 19, 59)))
        self.assertIsNotNone(active_schedule(data, now=datetime(2026, 1, 1, 20, 0)))
        self.assertIsNotNone(active_schedule(data, now=datetime(2026, 1, 1, 22, 59)))
        self.assertIsNone(active_schedule(data, now=datetime(2026, 1, 1, 23, 0)))

    def test_active_schedule_overnight_and_disabled(self):
        data = {
            "fallback": True,
            "schedules": [
                entry("22:00", "02:00"),
                entry("10:00", "11:00", enabled=False),
            ],
        }
        self.assertIsNotNone(active_schedule(data, now=datetime(2026, 1, 1, 23, 30)))
        self.assertIsNotNone(active_schedule(data, now=datetime(2026, 1, 1, 1, 30)))
        self.assertIsNone(active_schedule(data, now=datetime(2026, 1, 1, 10, 30)))
        self.assertIsNone(active_schedule(data, now=datetime(2026, 1, 1, 3, 0)))

    def test_overlap_helper_reports_other_index(self):
        schedules = [entry("20:00", "22:00"), entry("23:00", "01:00")]
        self.assertEqual(
            schedule_entry_overlaps(entry("21:00", "23:00"), schedules), 0
        )
        self.assertIsNone(
            schedule_entry_overlaps(entry("22:00", "23:00"), schedules)
        )
        self.assertIsNone(
            schedule_entry_overlaps(entry("21:00", "23:00", enabled=False), schedules)
        )
        self.assertEqual(
            schedule_entry_overlaps(entry("00:30", "01:30"), schedules), 1
        )

    def test_normalize_and_file_roundtrip(self):
        data = normalize_schedule(
            {
                "fallback": False,
                "schedules": [
                    {"game_id": "7", "game_name": "某游戏", "start": "9:00", "end": "10:00"},
                    {"game_id": "bad", "game_name": "坏", "start": "11:00", "end": "12:00"},
                ],
            }
        )
        self.assertFalse(data["fallback"])
        self.assertEqual(data["schedules"][0]["start"], "09:00")
        self.assertEqual(len(data["schedules"]), 1)
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "game_schedule.json"
            with patch.object(game_schedule, "GAME_SCHEDULE_FILE", target):
                save_game_schedule(data)
                self.assertEqual(load_game_schedule(), data)
                written = json.loads(target.read_text(encoding="utf-8"))
                self.assertEqual(written["schedules"][0]["game_name"], "某游戏")

    def test_load_missing_and_invalid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "game_schedule.json"
            with patch.object(game_schedule, "GAME_SCHEDULE_FILE", target):
                self.assertEqual(load_game_schedule()["schedules"], [])
                target.write_text("{not json", encoding="utf-8")
                self.assertEqual(load_game_schedule()["schedules"], [])


if __name__ == "__main__":
    unittest.main()
