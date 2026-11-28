"""Human-in-the-loop cross-post prompt for new Мир 1С channel publications."""

import asyncio
import json
import logging
from pathlib import Path

from config import DATABASE_PATH

logger = logging.getLogger(__name__)
SOURCE_CHAT_ID = -1001796038825  # @sergsyp, not @hum1c
SOURCE_USERNAME = "sergsyp"
TARGET_CHAT_ID = -1004389271380  # Агенство Вжух
TARGET_TOPIC_ID = 883  # Мир 1С
_delivery_lock = asyncio.Lock()


def _paths():
    root = Path(DATABASE_PATH).parent
    return root / "crosspost-channel-events.jsonl", root / "crosspost-notified.json"


async def capture_channel_post(update, context):
    message = update.channel_post
    if message is None or message.chat_id != SOURCE_CHAT_ID:
        return
    events, _ = _paths()
    events.parent.mkdir(parents=True, exist_ok=True)
    record = {"chat_id": message.chat_id, "message_id": message.message_id,
              "media_group_id": message.media_group_id}
    with events.open("a", encoding="utf-8") as output:
        output.write(json.dumps(record) + "\n")
    await retry_pending_notifications(context)


async def retry_pending_notifications(context):
    """Send each captured post once; retain failed sends for later retry."""
    async with _delivery_lock:
        events, ledger = _paths()
        if not events.exists():
            return
        sent = set(json.loads(ledger.read_text(encoding="utf-8"))) if ledger.exists() else set()
        for line in events.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["chat_id"] != SOURCE_CHAT_ID:
                continue
            key = (f'{record["chat_id"]}:album:{record["media_group_id"]}'
                   if record.get("media_group_id") else
                   f'{record["chat_id"]}:post:{record["message_id"]}')
            if key in sent:
                continue
            link = f'https://t.me/{SOURCE_USERNAME}/{record["message_id"]}'
            notice = f"Новый пост: {link}\nСделать кросспостинг?"
            try:
                await context.bot.send_message(
                    chat_id=TARGET_CHAT_ID, message_thread_id=TARGET_TOPIC_ID, text=notice
                )
            except Exception:
                logger.exception("Crosspost notice failed: source_chat=%s post=%s", record["chat_id"], record["message_id"])
                return
            sent.add(key)
            temporary = ledger.with_suffix(".tmp")
            temporary.write_text(json.dumps(sorted(sent)), encoding="utf-8")
            temporary.replace(ledger)
            logger.info("Crosspost notice sent: source_chat=%s post=%s", record["chat_id"], record["message_id"])
