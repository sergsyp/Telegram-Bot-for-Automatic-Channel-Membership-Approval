"""Temporary test-only capture of posts and the named test discussion group."""

import json
import logging
from pathlib import Path

from config import DATABASE_PATH

logger = logging.getLogger(__name__)
TEST_GROUP_TITLE = "Тестовый канал для бота"
TEST_CHANNEL_ID = -1005604616499
NOTIFICATION_CHAT_ID = -1004317816210
NOTIFICATION_TOPIC_ID = 1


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
    message = update.channel_post
    if message is None:
        return
    _capture(message, "channel_post")
    if message.chat_id != TEST_CHANNEL_ID:
        return
    link = f"https://t.me/{message.chat.username}/{message.message_id}"
    excerpt = (message.text or message.caption or "[публикация без текста]")[:180]
    notice = (
        f"Новый пост в тестовом канале: {link}\n"
        f"{excerpt}\n\n"
        "Нужен кросспостинг? Если да, напиши Василию в теме «Мир 1С» "
        f"«Сделай кросспостинг {link}». Сам бот ничего не публикует."
    )
    await context.bot.send_message(
        chat_id=NOTIFICATION_CHAT_ID, message_thread_id=NOTIFICATION_TOPIC_ID, text=notice
    )
    logger.info("Test notification sent: chat_id=%s message_id=%s", message.chat_id, message.message_id)


async def capture_test_group_message(update, context):
    message = update.message
    if message is not None and message.chat.title == TEST_GROUP_TITLE:
        _capture(message, "group_message")
