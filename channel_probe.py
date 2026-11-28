"""Temporary test-only capture and human notification for channel posts."""

import json
import logging
from pathlib import Path

from config import DATABASE_PATH

logger = logging.getLogger(__name__)
TEST_GROUP_TITLE = "Тестовый канал для бота"
TEST_CHANNEL_ID = -1005604616499
TEST_CHANNEL_USERNAME = "test_sersyp"
NOTIFICATION_CHAT_ID = -1004317816210
# General topic: Telegram rejects message_thread_id=1; omit it to post there.
FIRST_NOTIFICATION_MESSAGE_ID = 4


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


def _paths():
    root = Path(DATABASE_PATH).parent
    return root / "channel-post-probe.jsonl", root / "channel-notified.json"


async def retry_pending_notifications(context):
    """Deliver captured test posts; retry only failed sends after restart/transient errors."""
    probe, ledger = _paths()
    if not probe.exists():
        return
    sent = set(json.loads(ledger.read_text(encoding="utf-8"))) if ledger.exists() else set()
    for line in probe.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record["chat_id"] != TEST_CHANNEL_ID or record["message_id"] < FIRST_NOTIFICATION_MESSAGE_ID:
            continue
        key = f'{record["chat_id"]}:{record["message_id"]}'
        if key in sent:
            continue
        link = f'https://t.me/{TEST_CHANNEL_USERNAME}/{record["message_id"]}'
        excerpt = (record.get("text") or "[публикация без текста]")[:180]
        notice = (
            f"Новый пост в тестовом канале: {link}\n{excerpt}\n\n"
            "Нужен кросспостинг? Если да, напиши Василию в теме «Мир 1С» "
            f"«Сделай кросспостинг {link}». Сам бот ничего не публикует."
        )
        try:
            # No thread ID means the General topic of this forum group.
            await context.bot.send_message(chat_id=NOTIFICATION_CHAT_ID, text=notice)
        except Exception:
            logger.exception("Test notification failed: chat_id=%s message_id=%s", record["chat_id"], record["message_id"])
            return
        sent.add(key)
        temporary = ledger.with_suffix(".tmp")
        temporary.write_text(json.dumps(sorted(sent)), encoding="utf-8")
        temporary.replace(ledger)
        logger.info("Test notification sent: chat_id=%s message_id=%s", record["chat_id"], record["message_id"])


async def capture_channel_post(update, context):
    message = update.channel_post
    if message is None:
        return
    _capture(message, "channel_post")
    if message.chat_id == TEST_CHANNEL_ID:
        await retry_pending_notifications(context)


async def capture_test_group_message(update, context):
    message = update.message
    if message is not None and message.chat.title == TEST_GROUP_TITLE:
        _capture(message, "group_message")
