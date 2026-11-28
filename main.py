import logging
import os
from pathlib import Path
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, ChatJoinRequestHandler, ChatMemberHandler, CommandHandler, ContextTypes, MessageHandler, filters
from config import ADMIN_CHAT_ID, DATABASE_PATH, TOKEN
from database import Database
from podcasts import PODCASTS, search_text, season_text
from publication_links import PUBLICATION_LINKS
from view_stats import schedule_collection
from telegram_archive.service import ArchiveService, ArchiveSettings
from channel_probe import capture_channel_post, capture_test_group_message, retry_pending_notifications

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)
db = Database(DATABASE_PATH)
archive = ArchiveService(ArchiveSettings.from_env(ADMIN_CHAT_ID, str(Path(DATABASE_PATH).with_name("archive-test.db"))))

WELCOME_TEXT = """Привет! Я бот проекта «Мир 1С» 👋

Здесь ты можешь:
• посмотреть выпуски подкаста;
• узнать о клубе «Мир 1С» и вступить в него;
• познакомиться со мной и найти мои социальные сети;
• предложить интересную тему для подкаста;
• найти контакты для связи.

Выбери нужный раздел 👇"""
CLUB_TEXT = """👥 <b>Клуб «Мир 1С»</b>

Закрытое сообщество специалистов 1С для общения, обмена опытом и совместного разбора реальных рабочих кейсов.

В клубе проходят встречи с докладами и открытыми обсуждениями. Участники получают видеозаписи, транскрипции, краткие резюме и презентации спикеров.

Общаемся на «ты», без осуждения, менторского тона и обесценивания — с фокусом на поддержку и практическую пользу."""
ABOUT_TEXT = """👤 <b>Кратко обо мне</b>

Основу моей экспертизы составляет уникальное сочетание глубоких технических знаний и сильных управленческих компетенций, отточенных за четверть века практики в ИТ.

Мой путь начался в 1999 году с написания кода, что заложило фундаментальное понимание всех процессов разработки. Я прошел все ключевые этапы эволюции отрасли: от сопровождения и разработки проектов на 1С и Java до создания мобильных приложений и организации сложных системных интеграций.

Со временем моя роль трансформировалась из технического специалиста в архитектора решений и лидера команд. Я приобрел бесценный опыт не только в создании продуктов (как собственных, так и на базе типовых конфигураций), но и в формировании высокоэффективных команд: я нанимал, развивал и руководил штатными разработчиками, а также выстраивал продуктивную работу с внешними подрядчиками.

Этот многогранный опыт позволяет мне видеть проект целостно — от архитектурной концепции и линии кода до бизнес-результата и эффективной работы команды."""
SOCIAL_TEXT = """🌐 <b>Социальные сети</b>

• <a href="https://t.me/sergsyp">Канал «Мир 1С»</a>
• <a href="https://sergsyp.ru/">Сайт</a>
• <a href="https://www.youtube.com/@sergsyp">YouTube</a>
• <a href="https://vkvideo.ru/@sergsyp/">VK Видео</a>
• <a href="https://dzen.ru/sergsyp">Дзен</a>
• <a href="https://rutube.ru/channel/25725705/">Rutube</a>"""
CONTACTS_TEXT = """✉️ <b>Контакты</b>

Связаться со мной можно удобным способом:

• <a href="https://max.ru/u/f9LHodD0cOJu2apFmd-4ceDEioEv5nebgJpi4Irb8KSJzNHO8MtcxfKf628">MAX</a>
• <a href="https://t.me/ssypachev">Telegram</a>
• Почта: <a href="mailto:s@sypachev.ru">s@sypachev.ru</a>"""
PROPOSAL_TEXT = """🎤 <b>Попасть на подкаст</b>

Есть интересная тема или полезный опыт?

Напиши одним сообщением, о чём хочешь рассказать и почему это будет интересно слушателям. Я передам твоё предложение Сергею 👇"""

def main_menu(user_id=None):
    rows=[[InlineKeyboardButton("🎙 Подкасты",callback_data="podcasts")],
          [InlineKeyboardButton("👥 Клуб «Мир 1С»",callback_data="club")],
          [InlineKeyboardButton("👤 Обо мне",callback_data="about")],
          [InlineKeyboardButton("🎤 Попасть на подкаст",callback_data="proposal")],
          [InlineKeyboardButton("✉️ Контакты",callback_data="contacts")]]
    if user_id == ADMIN_CHAT_ID:
        rows.append([InlineKeyboardButton("🛠 Состояние загрузки",callback_data="admin_collection_status")])
    return InlineKeyboardMarkup(rows)

def navigation(back=None):
    buttons=[]
    if back: buttons.append(InlineKeyboardButton("⬅️ Назад",callback_data=back))
    buttons.append(InlineKeyboardButton("🏠 Главное меню",callback_data="menu"))
    return InlineKeyboardMarkup([buttons])

def podcasts_menu():
    rows=[[InlineKeyboardButton("📚 Все сезоны",callback_data="all_seasons")]]
    for start in range(1,len(PODCASTS)+1,3):
        rows.append([InlineKeyboardButton(f"Сезон {s}",callback_data=f"season:{s}") for s in range(start,min(start+3,len(PODCASTS)+1))])
    rows.append([InlineKeyboardButton("🔎 Поиск",callback_data="podcast_search")])
    rows.append([InlineKeyboardButton("🏠 Главное меню",callback_data="menu")])
    return InlineKeyboardMarkup(rows)

async def start(update,context):
    context.user_data.pop("awaiting_proposal",None)
    context.user_data.pop("awaiting_podcast_search",None)
    db.upsert_user(update.effective_user)
    db.log_action(update.effective_user.id,"command_start",{"command":update.message.text.split()[0]})
    await update.message.reply_text(WELCOME_TEXT,reply_markup=main_menu(update.effective_user.id))

async def on_callback(update,context):
    query=update.callback_query; action=query.data
    if action.startswith("archive:"):
        await archive.decision(update,context)
        return
    await query.answer()
    db.upsert_user(update.effective_user); db.log_action(update.effective_user.id,action)
    context.user_data.pop("awaiting_proposal",None)
    context.user_data.pop("awaiting_podcast_search",None)
    if action=="menu": await query.edit_message_text(WELCOME_TEXT,reply_markup=main_menu(update.effective_user.id))
    elif action=="podcasts": await query.edit_message_text("🎙 <b>Подкасты «Мир 1С»</b>\n\nВыбери сезон или открой весь каталог:",parse_mode=ParseMode.HTML,reply_markup=podcasts_menu())
    elif action=="all_seasons":
        await query.edit_message_text("📚 <b>Все сезоны подкаста «Мир 1С»</b>\n\nНиже — все выпуски, разделённые по сезонам.",parse_mode=ParseMode.HTML)
        episode_stats=db.latest_episode_view_stats()
        for season in PODCASTS:
            await query.message.reply_text(season_text(season,episode_stats),parse_mode=ParseMode.HTML,disable_web_page_preview=True,reply_markup=navigation("podcasts") if season==len(PODCASTS) else None)
    elif action.startswith("season:"):
        season=int(action.split(":",1)[1])
        await query.edit_message_text(season_text(season,db.latest_episode_view_stats()),parse_mode=ParseMode.HTML,disable_web_page_preview=True,reply_markup=navigation("podcasts"))
    elif action=="podcast_search":
        context.user_data["awaiting_podcast_search"]=True
        await query.edit_message_text("🔎 <b>Поиск по подкастам</b>\n\nВведи часть названия, темы или имени гостя.",parse_mode=ParseMode.HTML,reply_markup=navigation("podcasts"))
    elif action=="club": await query.edit_message_text(CLUB_TEXT,parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔗 Вступить в клуб",url="https://t.me/+y1om0bSvon1iODIy")],[InlineKeyboardButton("🏠 Главное меню",callback_data="menu")]]))
    elif action=="about": await query.edit_message_text("👤 <b>Обо мне</b>",parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Кратко обо мне",callback_data="about_short")],[InlineKeyboardButton("🌐 Социальные сети",callback_data="social")],[InlineKeyboardButton("🏠 Главное меню",callback_data="menu")]]))
    elif action=="about_short": await query.edit_message_text(ABOUT_TEXT,parse_mode=ParseMode.HTML,reply_markup=navigation("about"))
    elif action=="social": await query.edit_message_text(SOCIAL_TEXT,parse_mode=ParseMode.HTML,disable_web_page_preview=True,reply_markup=navigation("about"))
    elif action=="contacts": await query.edit_message_text(CONTACTS_TEXT,parse_mode=ParseMode.HTML,disable_web_page_preview=True,reply_markup=navigation())
    elif action=="proposal":
        context.user_data["awaiting_proposal"]=True
        await query.edit_message_text(PROPOSAL_TEXT,parse_mode=ParseMode.HTML,reply_markup=navigation())
    elif action=="admin_collection_status":
        if update.effective_user.id != ADMIN_CHAT_ID:
            db.log_action(update.effective_user.id,"callback_collection_status_denied",success=False)
            return
        db.log_action(update.effective_user.id,"callback_collection_status")
        await query.edit_message_text(collection_status_text(),parse_mode=ParseMode.HTML,
                                      reply_markup=navigation())

async def receive_proposal(update,context):
    if context.user_data.pop("awaiting_podcast_search",None):
        query=update.message.text.strip()
        if len(query)<2:
            db.log_action(update.effective_user.id,"podcast_search_invalid",{"query_length":len(query)},False)
            context.user_data["awaiting_podcast_search"]=True
            await update.message.reply_text("Введи не менее двух символов."); return
        results=search_text(query,db.latest_episode_view_stats())
        db.log_action(update.effective_user.id,"podcast_search",{"query":query,"results":len(results)})
        for index, result in enumerate(results):
            await update.message.reply_text(result,parse_mode=ParseMode.HTML,disable_web_page_preview=True,reply_markup=navigation("podcasts") if index==len(results)-1 else None)
        return
    if not context.user_data.get("awaiting_proposal"): return
    text=update.message.text.strip()
    if len(text)<20:
        db.log_action(update.effective_user.id,"podcast_proposal_invalid",{"text_length":len(text)},False)
        await update.message.reply_text("Расскажи чуть подробнее — сообщение должно содержать хотя бы 20 символов."); return
    user=update.effective_user; proposal_id=db.save_proposal(user,text)
    username=f"@{user.username}" if user.username else "не указан"
    admin_text=f"🎤 <b>Новое предложение для подкаста №{proposal_id}</b>\n\nОт: {escape(user.full_name)}\nUsername: {escape(username)}\nTelegram ID: <code>{user.id}</code>\n\n{escape(text)}"
    try: await context.bot.send_message(ADMIN_CHAT_ID,admin_text,parse_mode=ParseMode.HTML)
    except Exception:
        db.log_action(user.id,"podcast_proposal_delivery",{"proposal_id":proposal_id},False)
        logger.exception("Не удалось переслать предложение %s",proposal_id)
        await update.message.reply_text("Не удалось передать предложение. Попробуй ещё раз немного позже.",reply_markup=main_menu(update.effective_user.id)); return
    db.log_action(user.id,"podcast_proposal_delivery",{"proposal_id":proposal_id},True)
    context.user_data.pop("awaiting_proposal",None)
    await update.message.reply_text("✅ Спасибо! Предложение передано Сергею.",reply_markup=main_menu(update.effective_user.id))

async def auto_approve(update,context):
    request=update.chat_join_request
    approved_ids={int(value) for value in os.getenv("AUTO_APPROVE_CHAT_IDS", "").split(",") if value.strip()}
    excluded_ids={int(value) for value in os.getenv("AUTO_APPROVE_EXCLUDE_CHAT_IDS", "").split(",") if value.strip()}
    legacy_mode=os.getenv("AUTO_APPROVE_LEGACY_MODE") == "1"
    if request.chat.id in excluded_ids or (legacy_mode and archive.database.group(request.chat.id)):
        logger.info("Join request not auto-approved in archived/excluded chat %s",request.chat.id)
        return
    if (approved_ids and request.chat.id not in approved_ids) or (not approved_ids and not legacy_mode):
        logger.info("Join request not auto-approved in unlisted chat %s",request.chat.id)
        return
    try:
        await request.approve(); db.log_action(request.from_user.id,"join_request_approved",{"chat_id":request.chat.id})
    except Exception:
        db.log_action(request.from_user.id,"join_request_approved",{"chat_id":request.chat.id},False)
        logger.exception("Не удалось принять заявку пользователя %s",request.from_user.id)

async def stats(update,context):
    if update.effective_user.id != ADMIN_CHAT_ID:
        db.log_action(update.effective_user.id,"command_stats_denied",success=False)
        return
    labels=((1,"24 часа"),(7,"7 дней"),(30,"30 дней"))
    blocks=[]
    for days,label in labels:
        report=db.stats(days)
        top=", ".join(f"{escape(action)} — {amount}" for action,amount in report["actions"][:5]) or "нет данных"
        blocks.append(
            f"<b>{label}</b>: событий {report['events']}, пользователей {report['users']}, "
            f"ошибок {report['errors']}\nПопулярные действия: {top}"
        )
    db.log_action(update.effective_user.id,"command_stats")
    await update.message.reply_text("📊 <b>Статистика бота</b>\n\n"+"\n\n".join(blocks),parse_mode=ParseMode.HTML)

def _msk_time(value):
    if not value:
        return "нет данных"
    parsed=datetime.fromisoformat(value.replace(" ","T"))
    if parsed.tzinfo is None:
        parsed=parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y %H:%M мск")

def collection_status_text():
    report=db.collection_status(); run=report["last_run"]
    if not run:
        text=("📥 <b>Загрузка статистики</b>\n\nЗапуски ещё не выполнялись.\n"
              "Расписание: ежедневно в 23:50 мск.")
    else:
        status_labels={"running":"выполняется","success":"успешно",
                       "partial_failure":"частично успешно","failure":"ошибка"}
        duration=(f"{run['duration_seconds']} сек." if run["duration_seconds"] is not None
                  else "ещё выполняется")
        lines=["📥 <b>Загрузка статистики</b>","",
               f"Последний запуск: №{run['id']}",
               f"Начало: {_msk_time(run['started_at'])}",
               f"Состояние: {status_labels.get(run['status'],run['status'])}",
               f"Длительность: {duration}",
               f"Результат: {run['success_count']} успешно | {run['error_count']} ошибок | {run['planned_count']} запланировано",
               "", "<b>Площадки</b>"]
        for platform in report["platforms"]:
            total=platform["success_count"]+platform["error_count"]
            lines.append(f"{escape(platform['name'])} {platform['success_count']}/{total}")
        latest=report["latest"]
        lines.extend(["",f"Актуальных значений: {latest['count']}",
                      f"Последнее обновление: {_msk_time(latest['newest_at'])}",
                      "Следующий запуск: ежедневно в 23:50 мск"])
        if report["errors"]:
            lines.extend(["","<b>Ошибки последнего запуска</b>"])
            for error in report["errors"]:
                lines.append(f"{escape(error['platform_name'])} | {escape(error['title'])} | "
                             f"{escape(error['error_type'])}: {escape(error['error_message'])}")
        if len(report["recent_runs"])>1:
            lines.extend(["","<b>Последние запуски</b>"])
            for item in report["recent_runs"]:
                lines.append(f"№{item['id']} | {_msk_time(item['started_at'])} | "
                             f"{item['success_count']}/{item['planned_count']} | "
                             f"ошибок {item['error_count']}")
        text="\n".join(lines)
    return text[:4096]

async def collection_status(update,context):
    if update.effective_user.id != ADMIN_CHAT_ID:
        db.log_action(update.effective_user.id,"command_collection_status_denied",success=False)
        return
    db.log_action(update.effective_user.id,"command_collection_status")
    await update.message.reply_text(collection_status_text(),parse_mode=ParseMode.HTML)

async def error_handler(update,context):
    user_id=update.effective_user.id if update and update.effective_user else None
    db.log_action(user_id,"unhandled_error",{"type":type(context.error).__name__},False)
    logger.exception("Необработанная ошибка",exc_info=context.error)

def build_application():
    db.initialize(); db.sync_podcast_catalog(PODCASTS); db.sync_publication_links(PUBLICATION_LINKS)
    application=Application.builder().token(TOKEN).build()
    application.add_handler(MessageHandler(filters.ChatType.GROUPS,archive.incoming),group=-1)
    application.add_handler(MessageHandler(filters.ChatType.CHANNEL,capture_channel_post),group=-1)
    application.add_handler(MessageHandler(filters.ChatType.GROUPS,capture_test_group_message),group=1)
    application.add_handler(ChatMemberHandler(archive.membership,ChatMemberHandler.MY_CHAT_MEMBER))
    application.add_handler(CommandHandler("start",start)); application.add_handler(CommandHandler("menu",start)); application.add_handler(CommandHandler("stats",stats)); application.add_handler(CommandHandler("collection_status",collection_status))
    application.add_handler(CallbackQueryHandler(on_callback)); application.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,receive_proposal)); application.add_handler(ChatJoinRequestHandler(auto_approve)); application.add_error_handler(error_handler)
    schedule_collection(application,db,ADMIN_CHAT_ID)
    application.job_queue.run_repeating(archive.export_job,interval=archive.settings.interval,first=15,name="telegram_archive_export")
    application.job_queue.run_repeating(retry_pending_notifications,interval=120,first=5,name="test_channel_notice_retry")
    return application

def main(): build_application().run_polling(allowed_updates=Update.ALL_TYPES)
if __name__=="__main__": main()
