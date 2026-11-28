import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
            self.assertEqual(record["kind"], "channel_post")

    def test_named_test_group_message_captured(self):
        with tempfile.TemporaryDirectory() as directory:
            message = SimpleNamespace(
                chat_id=-100456, chat=SimpleNamespace(title="Тестовый канал для бота"),
                message_id=43, date=datetime(2026, 11, 28, tzinfo=timezone.utc),
                text="Привет мир", caption=None, media_group_id=None,
            )
            with patch.object(channel_probe, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                asyncio.run(channel_probe.capture_test_group_message(SimpleNamespace(message=message), None))
            record = json.loads((Path(directory) / "channel-post-probe.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((record["text"], record["kind"]), ("Привет мир", "group_message"))

    def test_test_channel_notifies_owner_topic_without_crossposting(self):
        with tempfile.TemporaryDirectory() as directory:
            message = SimpleNamespace(
                chat_id=channel_probe.TEST_CHANNEL_ID,
                chat=SimpleNamespace(title="Тестовый канал", username="test_sersyp"),
                message_id=9, date=datetime(2026, 11, 28, tzinfo=timezone.utc),
                text="Новый тест", caption=None, media_group_id=None,
            )
            send_message = AsyncMock()
            context = SimpleNamespace(bot=SimpleNamespace(send_message=send_message))
            with patch.object(channel_probe, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                asyncio.run(channel_probe.capture_channel_post(SimpleNamespace(channel_post=message), context))
            send_message.assert_awaited_once()
            kwargs = send_message.await_args.kwargs
            self.assertEqual(kwargs["chat_id"], -1004317816210)
            self.assertNotIn("message_thread_id", kwargs)
            self.assertIn("https://t.me/test_sersyp/9", kwargs["text"])
            self.assertIn("Нужен кросспостинг?", kwargs["text"])
            with patch.object(channel_probe, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                asyncio.run(channel_probe.retry_pending_notifications(context))
            send_message.assert_awaited_once()

    def test_failed_send_is_retried_for_existing_post(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "channel-post-probe.jsonl"
            record = {"chat_id": channel_probe.TEST_CHANNEL_ID, "message_id": 4,
                      "text": "Сообщение в тестовом канале", "kind": "channel_post"}
            path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
            send_message = AsyncMock(side_effect=[RuntimeError("temporary"), None])
            context = SimpleNamespace(bot=SimpleNamespace(send_message=send_message))
            with patch.object(channel_probe, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                with self.assertLogs(channel_probe.logger, level="ERROR"):
                    asyncio.run(channel_probe.retry_pending_notifications(context))
                asyncio.run(channel_probe.retry_pending_notifications(context))
            self.assertEqual(send_message.await_count, 2)
            self.assertIn(str(channel_probe.TEST_CHANNEL_ID) + ":4",
                          json.loads((Path(directory) / "channel-notified.json").read_text()))

    def test_unrelated_group_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            message = SimpleNamespace(chat=SimpleNamespace(title="Другая группа"))
            with patch.object(channel_probe, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                asyncio.run(channel_probe.capture_test_group_message(SimpleNamespace(message=message), None))
            self.assertFalse((Path(directory) / "channel-post-probe.jsonl").exists())

