import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import channel_notice


class ChannelNoticeTests(unittest.TestCase):
    def _message(self, message_id, chat_id=None, album=None):
        return SimpleNamespace(chat_id=chat_id or channel_notice.SOURCE_CHAT_ID,
                               message_id=message_id, media_group_id=album)

    def test_new_source_post_sends_short_notice_to_mir1c_topic(self):
        with tempfile.TemporaryDirectory() as directory:
            bot = SimpleNamespace(send_message=AsyncMock())
            context = SimpleNamespace(bot=bot)
            with patch.object(channel_notice, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                update = SimpleNamespace(channel_post=self._message(52))
                asyncio.run(channel_notice.capture_channel_post(update, context))
                asyncio.run(channel_notice.retry_pending_notifications(context))
            bot.send_message.assert_awaited_once_with(
                chat_id=-1004389271380, message_thread_id=883,
                text="Новый пост: https://t.me/sergsyp/52\nСделать кросспостинг?",
            )

    def test_other_channel_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
            with patch.object(channel_notice, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                asyncio.run(channel_notice.capture_channel_post(
                    SimpleNamespace(channel_post=self._message(1, chat_id=-100999)), context))
            context.bot.send_message.assert_not_awaited()
            self.assertFalse((Path(directory) / "crosspost-channel-events.jsonl").exists())

    def test_transient_failure_retries_without_duplicate(self):
        with tempfile.TemporaryDirectory() as directory:
            bot = SimpleNamespace(send_message=AsyncMock(side_effect=[RuntimeError("temporary"), None]))
            context = SimpleNamespace(bot=bot)
            with patch.object(channel_notice, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                with self.assertLogs(channel_notice.logger, level="ERROR"):
                    asyncio.run(channel_notice.capture_channel_post(
                        SimpleNamespace(channel_post=self._message(53)), context))
                asyncio.run(channel_notice.retry_pending_notifications(context))
                asyncio.run(channel_notice.retry_pending_notifications(context))
            self.assertEqual(bot.send_message.await_count, 2)
            sent = json.loads((Path(directory) / "crosspost-notified.json").read_text())
            self.assertEqual(sent, [f"{channel_notice.SOURCE_CHAT_ID}:post:53"])

    def test_album_sends_one_notice(self):
        with tempfile.TemporaryDirectory() as directory:
            bot = SimpleNamespace(send_message=AsyncMock())
            context = SimpleNamespace(bot=bot)
            with patch.object(channel_notice, "DATABASE_PATH", str(Path(directory) / "bot.db")):
                for n in (54, 55):
                    asyncio.run(channel_notice.capture_channel_post(
                        SimpleNamespace(channel_post=self._message(n, album="album-1")), context))
            bot.send_message.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
