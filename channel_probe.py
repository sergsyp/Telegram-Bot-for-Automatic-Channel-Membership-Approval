"""Temporary test-only capture of Telegram channel posts."""

import json
import logging
from pathlib import Path

from config import DATABASE_PATH

logger = logging.getLogger(__name__)


async def capture_channel_post(update, context):
    message = update.channel_post
    if message is None:
        return
    record = {
        "chat_id": message.chat_id,
        "channel": message.chat.title,
        "message_id": message.message_id,
        "date": message.date.isoformat(),
        "text": message.text if message.text is not None else message.caption,
        "media_group_id": message.media_group_id,
    }
    path = Path(DATABASE_PATH).with_name("channel-post-probe.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(record, ensure_ascii=False) + "\n")
    logger.info("Channel post captured: chat_id=%s message_id=%s", message.chat_id, message.message_id)
