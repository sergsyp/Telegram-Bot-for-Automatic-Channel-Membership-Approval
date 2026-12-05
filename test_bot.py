import os
import asyncio
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("BOT_TOKEN", "123456:TEST_TOKEN_FOR_LOCAL_TESTS_ONLY")
os.environ.setdefault("DATABASE_PATH", ":memory:")
os.environ.setdefault("ARCHIVE_DATABASE_PATH", ":memory:")

from database import Database
from main import ABOUT_TEXT, CLUB_TEXT, CONTACTS_TEXT, SOCIAL_TEXT, WELCOME_TEXT, auto_approve, build_application, main_menu, podcasts_menu, _msk_time
from podcasts import GUESTS, PODCASTS, search_text, season_text, stats_text


class BotTests(unittest.TestCase):
    def test_catalog_is_complete(self):
        self.assertEqual(list(PODCASTS), list(range(1, 13)))
        self.assertEqual(sum(len(items) for items in PODCASTS.values()), 60)
        self.assertEqual([len(PODCASTS[i]) for i in range(1, 13)], [5]*8+[6,5,5,4])

    def test_season_messages_fit_telegram_limit(self):
        for season in PODCASTS:
            text = season_text(season)
            self.assertLessEqual(len(text), 4096)
            self.assertIn(f"Сезон {season}", text)
            for episode in PODCASTS[season]:
                self.assertIn(f"https://t.me/sergsyp/{episode[2]}", text)

    def test_all_texts_fit_telegram_limit(self):
        for text in (WELCOME_TEXT, CLUB_TEXT, ABOUT_TEXT, SOCIAL_TEXT, CONTACTS_TEXT):
            self.assertLessEqual(len(text), 4096)

    def test_main_menu_has_five_sections(self):
        self.assertEqual(len(main_menu().inline_keyboard), 5)
        admin_menu = main_menu(127626487)
        self.assertEqual(len(admin_menu.inline_keyboard), 6)
        self.assertEqual(admin_menu.inline_keyboard[-1][0].callback_data, "admin_collection_status")
        self.assertFalse(any(
            button.callback_data == "admin_collection_status"
            for row in main_menu(42).inline_keyboard for button in row
        ))
        self.assertEqual(podcasts_menu().inline_keyboard[0][0].callback_data, "all_seasons")
        self.assertTrue(any(button.callback_data == "podcast_search" for row in podcasts_menu().inline_keyboard for button in row))

    def test_season_twelve_is_available_from_podcast_menu(self):
        buttons = [
            button
            for row in podcasts_menu().inline_keyboard
            for button in row
        ]
        season_twelve = next(
            button for button in buttons if button.callback_data == "season:12"
        )
        self.assertEqual(season_twelve.text, "Сезон 12")

    def test_guests_and_search(self):
        self.assertEqual(GUESTS[260], "Кирилл Комаров, Александр Гречушкин")
        result = "\n".join(search_text("дорошкевич"))
        self.assertIn("Антон Дорошкевич", result)
        self.assertIn("https://t.me/sergsyp/253", result)
        self.assertIn("Ничего не найдено", search_text("несуществующая-тема-xyz")[0])
        self.assertIn("https://t.me/sergsyp/353", "\n".join(search_text("Цап")))
        self.assertIn("https://t.me/sergsyp/359", "\n".join(search_text("Чегодаев")))
        self.assertIn("https://t.me/sergsyp/379", "\n".join(search_text("Бурлаков")))
        self.assertIn("https://t.me/sergsyp/398", "\n".join(search_text("Сидоренко")))
        self.assertIn("Локальный ИИ в работе", season_text(12))
        self.assertIn('4. <a href="https://t.me/sergsyp/398">', season_text(12))
        self.assertNotIn("(1/2)", season_text(12))
        broad_results = search_text("1с")
        self.assertGreater(len(broad_results), 1)
        self.assertTrue(all(len(message) <= 4096 for message in broad_results))

    def test_view_stats_format(self):
        text = stats_text({
            "youtube": 1240, "vk_video": 980, "rutube": 630,
            "dzen": 570, "telegram": 1430,
        })
        self.assertEqual(
            text,
            "YouTube 1 240 | VK Видео 980 | RuTube 630 | Дзен 570 | "
            "Всего 3 420 просмотров",
        )
        self.assertNotIn("Telegram", text)
        self.assertNotIn("—", text)

    def test_telegram_views_are_not_shown_or_included_in_total(self):
        self.assertIsNone(stats_text({"telegram": 1430}))

    def test_season_three_renders_available_view_stats_for_every_episode(self):
        episode_stats = {
            episode[2]: {"youtube": 1000 + index}
            for index, episode in enumerate(PODCASTS[3], 1)
        }
        text = season_text(3, episode_stats)
        self.assertEqual(text.count("YouTube "), len(PODCASTS[3]))
        self.assertEqual(text.count("Всего "), len(PODCASTS[3]))
        self.assertLessEqual(len(text), 4096)

    def test_collection_time_is_shown_in_moscow_timezone(self):
        self.assertEqual(_msk_time("2026-08-23 12:00:00"), "23.08.2026 15:00 мск")

    def test_email_is_explicit_link(self):
        self.assertIn('href="mailto:s@sypachev.ru"', CONTACTS_TEXT)
        self.assertIn('>s@sypachev.ru</a>', CONTACTS_TEXT)

    def test_application_registers_all_handler_groups(self):
        app = build_application()
        names = {handler.__class__.__name__ for handler in app.handlers[0]}
        self.assertEqual(names, {"CommandHandler", "CallbackQueryHandler", "MessageHandler", "ChatJoinRequestHandler", "ChatMemberHandler"})

    def test_new_group_join_requests_are_not_auto_approved(self):
        approved = []
        async def approve():
            approved.append(True)
        request = SimpleNamespace(chat=SimpleNamespace(id=-1001234567890), approve=approve)
        old = os.environ.pop("AUTO_APPROVE_CHAT_IDS", None)
        try:
            asyncio.run(auto_approve(SimpleNamespace(chat_join_request=request), None))
        finally:
            if old is not None:
                os.environ["AUTO_APPROVE_CHAT_IDS"] = old
        self.assertEqual(approved, [])

    def test_legacy_join_approval_excludes_new_group(self):
        approved = []
        async def approve():
            approved.append(True)
        old_mode = os.environ.get("AUTO_APPROVE_LEGACY_MODE")
        old_exclusions = os.environ.get("AUTO_APPROVE_EXCLUDE_CHAT_IDS")
        old_allowlist = os.environ.pop("AUTO_APPROVE_CHAT_IDS", None)
        os.environ["AUTO_APPROVE_LEGACY_MODE"] = "1"
        os.environ["AUTO_APPROVE_EXCLUDE_CHAT_IDS"] = "-1004317816210"
        try:
            for chat_id in (-1004317816210, -1009000000001):
                request = SimpleNamespace(chat=SimpleNamespace(id=chat_id), from_user=SimpleNamespace(id=123), approve=approve)
                asyncio.run(auto_approve(SimpleNamespace(chat_join_request=request), None))
        finally:
            for key, value in (("AUTO_APPROVE_LEGACY_MODE", old_mode), ("AUTO_APPROVE_EXCLUDE_CHAT_IDS", old_exclusions), ("AUTO_APPROVE_CHAT_IDS", old_allowlist)):
                if value is None: os.environ.pop(key, None)
                else: os.environ[key] = value
        self.assertEqual(approved, [True])

    def test_database_persists_user_proposal_and_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "bot.db")
            database = Database(path); database.initialize()
            user = SimpleNamespace(id=42, username="tester", first_name="Test", last_name="User")
            proposal_id = database.save_proposal(user, "Интересная тема для нового выпуска подкаста")
            self.assertEqual(proposal_id, 1)
            with sqlite3.connect(path) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM users").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM podcast_proposals").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
