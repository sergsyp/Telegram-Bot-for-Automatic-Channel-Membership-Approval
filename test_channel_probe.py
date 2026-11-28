import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import channel_probe


class ChannelProbeTests(unittest.TestCase):
    def test_channel_post_captured_with_caption(self):
        with tempfile.TemporaryDirectory() as directory:
            message = SimpleNamespace(
                chat_id=-100123, chat=SimpleNamespace(title="Test channel"),
                message_id=42, date=datetime(2026, 11, 28, tzinfo=timezone.utc),
                text=None, caption="Тестовая публикация", media_group_id="album-1",
            )
            with patch.object(channel_probe, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                asyncio.run(channel_probe.capture_channel_post(SimpleNamespace(channel_post=message), None))
            line = (Path(directory) / "channel-post-probe.jsonl").read_text(encoding="utf-8").strip()
            record = json.loads(line)
            self.assertEqual(record["text"], "Тестовая публикация")
            self.assertEqual(record["message_id"], 42)
            self.assertEqual(record["media_group_id"], "album-1")

