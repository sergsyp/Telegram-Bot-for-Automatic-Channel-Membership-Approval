"""Temporary test-only capture of posts and the named test discussion group."""

import json
import logging
from pathlib import Path

from config import DATABASE_PATH

logger = logging.getLogger(__name__)
TEST_GROUP_TITLE = "Тестовый канал для бота"


def _capture(message, kind):
    text = message.text if message.text is not None else message.caption
    if text is None:
        return
    record = {
        "chat_id": message.chat_id,
        "channel": message.chat.title,
        "message_id": message.message_id,
        "date": message.date.isoformat(),
        "text": text,
        "media_group_id": message.media_group_id,
        "kind": kind,
    }
    path = Path(DATABASE_PATH).with_name("channel-post-probe.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(record, ensure_ascii=False) + "\n")
    logger.info("Test post captured: kind=%s chat_id=%s message_id=%s", kind, message.chat_id, message.message_id)


async def capture_channel_post(update, context):
    if update.channel_post is not None:
        _capture(update.channel_post, "channel_post")


async def capture_test_group_message(update, context):
    message = update.message
    if message is not None and message.chat.title == TEST_GROUP_TITLE:
        _capture(message, "group_message")
