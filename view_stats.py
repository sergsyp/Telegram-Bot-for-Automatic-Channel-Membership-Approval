import asyncio
import logging
import re
import time
from datetime import time as clock_time
from html import unescape
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx

from analytics_delivery import deliver_history
from config import ANALYTICS_API_URL, ANALYTICS_INGEST_TOKEN, DATABASE_PATH, VK_SERVICE_TOKEN, YOUTUBE_API_KEY

logger = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 1_500_000


class ViewCountError(RuntimeError):
    pass


class PermanentViewCountError(ViewCountError):
    """Deterministic error; do not retry."""


class YouTubeConfigurationError(PermanentViewCountError):
    """Shared auth/quota failure for this run."""


def _number(value):
    cleaned = unescape(value).replace("\xa0", " ").replace(" ", "").replace(",", ".")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([KkКкMmМм]?)", cleaned)
    if not match:
        raise ViewCountError(f"Некорректный счётчик: {value!r}")
    amount = float(match.group(1))
    suffix = match.group(2).casefold()
    if suffix in ("k", "к"):
        amount *= 1_000
    elif suffix in ("m", "м"):
        amount *= 1_000_000
    return int(amount)


PATTERNS = {
    "telegram": (
        r'tgme_widget_message_views[^>]*>([\d\s.,KkКкMmМм]+)<',
    ),
    "vk_video": (
        r'"views"\s*:\s*(\d+)',
        r'"view_count"\s*:\s*(\d+)',
    ),
    "rutube": (
        r'ya:ovs:views_total(?:\\?"|&quot;)\s+content(?:\\?"|&quot;)?\s*[=:]\s*(?:\\?"|&quot;)(\d+)',
        r'"view_count"\s*:\s*(\d+)',
        r'"views"\s*:\s*(\d+)',
    ),
    "dzen": (
        r'ya:ovs:views_total["&quot;]*\s+content=["&quot;]+(\d+)',
        r'"viewsCount"\s*:\s*(\d+)',
        r'"views"\s*:\s*(\d+)',
    ),
    "max": (
        r'"viewsCount"\s*:\s*(\d+)',
        r'"views"\s*:\s*(\d+)',
    ),
    "yandex_music": (
        r'"(?:view|listen|play)Count"\s*:\s*(\d+)',
    ),
}


def extract_view_count(platform_code, body, external_id=None):
    if platform_code == "telegram" and external_id:
        message = re.search(
            rf'data-post="[^"]+/{re.escape(str(external_id))}"[\s\S]*?'
            r'tgme_widget_message_views[^>]*>([\d\s.,KkКкMmМм]+)<',
            body, re.IGNORECASE)
        if message:
            return _number(message.group(1))
        raise ViewCountError(f"Telegram-пост {external_id} не найден в публичной странице")
    for pattern in PATTERNS.get(platform_code, ()):
        match = re.search(pattern, body, re.IGNORECASE)
        if match:
            return _number(match.group(1))
    raise ViewCountError(f"Счётчик {platform_code} не найден в ответе")


async def fetch_limited(client, url):
    headers = {"Range": f"bytes=0-{MAX_RESPONSE_BYTES - 1}"}
    if "dzen.ru/" in url:
        headers["Cookie"] = "zen_sso_checked=1; zen_vk_sso_checked=1"
    async with client.stream("GET", url, headers=headers) as response:
        response.raise_for_status()
        chunks, size = [], 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise ViewCountError("Ответ площадки превышает лимит 1 МБ")
            chunks.append(chunk)
            if "dzen.ru/" in url and size >= 8_192:
                prefix = b"".join(chunks).decode(
                    response.encoding or "utf-8", errors="replace"
                )
                if re.search(PATTERNS["dzen"][0], prefix, re.IGNORECASE):
                    return prefix
        return b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")


def parse_vk_video_id(url):
    match = re.search(r"video(-?\d+)_(\d+)", url)
    if not match:
        raise ViewCountError("Не удалось определить owner_id и video_id из ссылки VK")
    return f"{match.group(1)}_{match.group(2)}"


def parse_youtube_video_id(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or parsed.port not in (None, 80, 443):
        raise ViewCountError("Некорректная ссылка YouTube")
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if parsed.path == "/watch":
            ids = parse_qs(parsed.query).get("v", [])
            video_id = ids[0] if len(ids) == 1 else ""
        elif parsed.path.startswith(("/shorts/", "/embed/")):
            video_id = parsed.path.split("/")[2]
        else:
            video_id = ""
    elif host == "youtu.be":
        video_id = parsed.path.lstrip("/")
    else:
        video_id = ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ViewCountError("Не удалось определить video_id из ссылки YouTube")
    return video_id


async def collect_youtube(client, publication):
    if not YOUTUBE_API_KEY:
        raise YouTubeConfigurationError("YouTube: YOUTUBE_API_KEY не настроен")
    started = time.monotonic()
    video_id = parse_youtube_video_id(publication["url"])
    try:
        response = await client.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={"part": "statistics", "id": video_id},
            headers={"X-Goog-Api-Key": YOUTUBE_API_KEY},
        )
    except httpx.RequestError:
        # Do not expose request headers or transport internals in error messages.
        raise ViewCountError("YouTube Data API: ошибка соединения") from None
    if response.status_code != 200:
        reason = None
        try:
            error = response.json().get("error", {})
            if isinstance(error, dict):
                reasons = error.get("errors", [])
                if isinstance(reasons, list) and reasons and isinstance(reasons[0], dict):
                    reason = reasons[0].get("reason")
        except (ValueError, AttributeError, TypeError):
            pass
        global_reasons = {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded",
                          "keyInvalid", "accessNotConfigured", "ipRefererBlocked",
                          "forbidden", "accountDisabled"}
        if not isinstance(reason, str):
            reason = None
        if (response.status_code in (401, 403) and (reason in global_reasons or not reason)) or (
            response.status_code == 400 and reason in global_reasons
        ):
            raise YouTubeConfigurationError(
                f"YouTube Data API: HTTP {response.status_code}, доступ или квота недоступны"
            )
        if response.status_code in (400, 401, 403, 404):
            raise PermanentViewCountError(f"YouTube Data API: HTTP {response.status_code}")
        raise ViewCountError(f"YouTube Data API: HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        raise ViewCountError("YouTube Data API: некорректный JSON") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ViewCountError("YouTube Data API: отсутствует список роликов")
    items = [item for item in payload["items"] if isinstance(item, dict) and item.get("id") == video_id]
    if len(items) != 1:
        raise PermanentViewCountError("YouTube Data API: ролик не найден или ответ неоднозначен")
    stats = items[0].get("statistics")
    count = stats.get("viewCount") if isinstance(stats, dict) else None
    if not isinstance(count, str) or not count.isascii() or not count.isdecimal():
        raise ViewCountError("YouTube Data API: поле viewCount отсутствует или некорректно")
    return int(count), int((time.monotonic() - started) * 1000)


async def collect_vk(client, publication):
    if not VK_SERVICE_TOKEN:
        raise ViewCountError("VK_SERVICE_TOKEN не настроен")
    started = time.monotonic()
    response = await client.get(
        "https://api.vk.com/method/video.get",
        params={
            "access_token": VK_SERVICE_TOKEN,
            "v": "5.199",
            "videos": parse_vk_video_id(publication["url"]),
        },
    )
    response.raise_for_status()
    payload = response.json()
    if "error" in payload:
        error = payload["error"]
        raise ViewCountError(
            f"VK API {error.get('error_code')}: {error.get('error_msg', 'unknown error')}"
        )
    items = payload.get("response", {}).get("items", [])
    if not items or "views" not in items[0]:
        raise ViewCountError("VK API не вернул ролик или поле views")
    return int(items[0]["views"]), int((time.monotonic() - started) * 1000)


async def collect_publication(client, publication):
    started = time.monotonic()
    url = publication["url"]
    if publication["platform_code"] == "youtube":
        return await collect_youtube(client, publication)
    if publication["platform_code"] == "vk_video":
        return await collect_vk(client, publication)
    if publication["platform_code"] == "telegram":
        url = re.sub(r"https://t\.me/([^/]+)/", r"https://t.me/s/\1/", url)
    body = await fetch_limited(client, url)
    count = extract_view_count(publication["platform_code"], body, publication["external_id"])
    return count, int((time.monotonic() - started) * 1000)


async def run_daily_collection(database, bot, admin_chat_id):
    publications = database.active_publications()
    run_id = database.start_stats_run(len(publications))
    successes, errors, warnings = 0, [], []
    youtube_blocked_error = None
    limits = httpx.Limits(max_connections=4, max_keepalive_connections=2)
    timeout = httpx.Timeout(12.0, connect=6.0)
    headers = {"User-Agent": "Mir1CStatsBot/1.0 (+https://t.me/sergsyp)"}
    async with httpx.AsyncClient(follow_redirects=True, limits=limits, timeout=timeout, headers=headers) as client:
        for publication in publications:
            last_error = None
            attempts = 0
            for attempt in range(1, 4):
                if publication["platform_code"] == "youtube" and youtube_blocked_error:
                    last_error = youtube_blocked_error
                    break
                attempts = attempt
                try:
                    count, elapsed = await collect_publication(client, publication)
                    database.save_publication_stat(run_id, publication["id"], count, elapsed)
                    if publication["previous_view_count"] is not None and count < publication["previous_view_count"]:
                        warnings.append(f"{publication['platform_name']}: {publication['title']} — счётчик уменьшился")
                    successes += 1
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
                    if isinstance(exc, YouTubeConfigurationError):
                        youtube_blocked_error = exc
                    if isinstance(exc, PermanentViewCountError):
                        break
                    if attempt < 3:
                        await asyncio.sleep(attempt * 2)
            if last_error is not None:
                database.save_stats_error(run_id, publication["id"], attempts, type(last_error).__name__, str(last_error))
                errors.append((publication, last_error))
    status = database.finish_stats_run(run_id, successes, len(errors))
    delivery_error = None
    try:
        if ANALYTICS_API_URL and ANALYTICS_INGEST_TOKEN:
            await asyncio.to_thread(
                deliver_history,
                DATABASE_PATH,
                ANALYTICS_API_URL,
                ANALYTICS_INGEST_TOKEN,
            )
        elif ANALYTICS_API_URL or ANALYTICS_INGEST_TOKEN:
            raise ValueError("analytics_delivery_partially_configured")
        else:
            logger.info("Центральная аналитика не настроена: локальные просмотры сохранены")
    except Exception as exc:
        delivery_error = exc
        logger.exception("Не удалось доставить статистику в sergsyp.ru")
        errors.append((
            {"platform_name": "sergsyp.ru", "title": "центральная аналитика",
             "url": ANALYTICS_API_URL, "last_success_at": None},
            exc,
        ))
    if errors:
        from datetime import datetime
        started_msk = datetime.now(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y %H:%M мск")
        lines = [f"⚠️ Сбор статистики {started_msk}: {status}", f"Успешно: {successes}; ошибок: {len(errors)}"]
        for publication, error in errors[:10]:
            last = publication["last_success_at"] or "ещё не было"
            lines.append(f"• {publication['platform_name']} — {publication['title']}\n{publication['url']}\n{type(error).__name__}: {error}; последний успех: {last}")
        if len(errors) > 10:
            lines.append(f"• Ещё ошибок: {len(errors) - 10}")
        if warnings:
            lines.append(f"Предупреждений: {len(warnings)}")
        await bot.send_message(admin_chat_id, "\n".join(lines)[:4000], disable_web_page_preview=True)


async def scheduled_collection(context):
    await run_daily_collection(context.application.bot_data["database"], context.bot,
                               context.application.bot_data["admin_chat_id"])


def schedule_collection(application, database, admin_chat_id):
    application.bot_data["database"] = database
    application.bot_data["admin_chat_id"] = admin_chat_id
    application.job_queue.run_daily(
        scheduled_collection,
        time=clock_time(hour=23, minute=50, tzinfo=ZoneInfo("Europe/Moscow")),
        name="daily-podcast-view-stats",
    )
