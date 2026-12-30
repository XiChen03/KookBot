import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import custom_commands


class CustomCommandTests(unittest.TestCase):
    def test_save_and_load_deduplicates_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "custom_commands.json"
            with patch.object(custom_commands, "CUSTOM_COMMANDS_FILE", path):
                custom_commands.save_custom_commands(
                    [
                        {"command": "官网", "reply": "https://example.com"},
                        {"command": "官网", "reply": "重复的会被忽略"},
                        {"command": "  ", "reply": "空指令忽略"},
                        {"command": "公告", "reply": "第一行\n第二行"},
                    ]
                )
                entries = custom_commands.load_custom_commands()
            self.assertEqual(
                entries,
                [
                    {"command": "官网", "reply": "https://example.com"},
                    {"command": "公告", "reply": "第一行\n第二行"},
                ],
            )
