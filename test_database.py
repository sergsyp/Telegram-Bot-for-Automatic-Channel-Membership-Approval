import tempfile
import unittest
from pathlib import Path

from database import Database
from podcasts import PODCASTS
from publication_links import PUBLICATION_LINKS


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tempdir.name) / "bot.db"))
        self.db.initialize()

    def tearDown(self):
        self.tempdir.cleanup()

    def test_logs_structured_action_and_builds_stats(self):
        self.db.log_action(123, "podcast_search", {"query": "1С", "results": 2})
        self.db.log_action(123, "podcast_search_invalid", {"query_length": 1}, False)

        report = self.db.stats(1)

        self.assertEqual(report["events"], 2)
        self.assertEqual(report["users"], 1)
        self.assertEqual(report["errors"], 1)
        self.assertEqual(report["actions"][0], ("podcast_search", 1))

    def test_migrates_existing_audit_log(self):
        legacy_path = Path(self.tempdir.name) / "legacy.db"
        import sqlite3
        with sqlite3.connect(legacy_path) as connection:
            connection.execute("""CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER, action TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        legacy = Database(str(legacy_path))
        legacy.initialize()
        legacy.log_action(1, "menu", {"source": "button"})
        self.assertEqual(legacy.stats(1)["events"], 1)

    def test_syncs_catalog_platforms_and_first_telegram_posts(self):
        self.db.sync_podcast_catalog(PODCASTS)
        with self.db.connect() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM platforms").fetchone()[0], 7)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM podcast_episodes").fetchone()[0], 60)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM episode_publications").fetchone()[0], 60)
            self.assertEqual(connection.execute(
                "SELECT type FROM platforms WHERE code='yandex_music'").fetchone()[0], "audio")
            self.assertEqual(connection.execute(
                "SELECT stats_status FROM platforms WHERE code='yandex_music'"
            ).fetchone()[0], "unsupported")

    def test_saves_history_latest_value_and_run_result(self):
        self.db.sync_podcast_catalog({1: [("Выпуск", "Описание", 999)]})
        publication = self.db.active_publications()[0]
        run_id = self.db.start_stats_run(1)
        self.db.save_publication_stat(run_id, publication["id"], 123, 45)
        self.assertEqual(self.db.finish_stats_run(run_id, 1, 0), "success")
        with self.db.connect() as connection:
            self.assertEqual(connection.execute(
                "SELECT view_count FROM publication_latest_stats").fetchone()[0], 123)
            self.assertEqual(connection.execute(
                "SELECT view_count FROM publication_stats_history").fetchone()[0], 123)

    def test_syncs_approved_external_publication_links(self):
        self.db.sync_podcast_catalog({1: [("Выпуск", "Описание", 999)]})
        self.db.sync_publication_links({999: {"youtube": "https://youtu.be/abc123"}})
        rows = self.db.active_publications()
        self.assertEqual({row["platform_code"] for row in rows}, {"telegram", "youtube"})

    def test_vk_video_catalog_links_are_complete_and_unique(self):
        expected = {
            104: "https://vkvideo.ru/video-227129566_456239019",
            107: "https://vkvideo.ru/video-227129566_456239017",
            109: "https://vkvideo.ru/video-227129566_456239020",
            112: "https://vkvideo.ru/video-227129566_456239026",
            115: "https://vkvideo.ru/video-227129566_456239060",
            121: "https://vkvideo.ru/video-227129566_456239028",
        }
        self.assertEqual(
            {post_id: PUBLICATION_LINKS[post_id]["vk_video"] for post_id in expected},
            expected,
        )
        vk_urls = [links["vk_video"] for links in PUBLICATION_LINKS.values() if "vk_video" in links]
        self.assertEqual(len(vk_urls), len(set(vk_urls)))

    def test_season_three_youtube_links_are_complete_and_unique(self):
        expected = {
            64: "https://youtu.be/e53bitBmVOk",
            69: "https://youtu.be/zqQozVSn-fo",
            74: "https://youtu.be/GkvvdkwxJog",
            79: "https://youtu.be/IRfzZtO91Yw",
            81: "https://youtu.be/uXWOXO6SI3A",
        }
        self.assertEqual(
            {post_id: PUBLICATION_LINKS[post_id]["youtube"] for post_id in expected},
            expected,
        )
        youtube_urls = [
            links["youtube"]
            for links in PUBLICATION_LINKS.values()
            if "youtube" in links
        ]
        self.assertEqual(len(youtube_urls), len(set(youtube_urls)))

    def test_season_twelve_first_episode_links_are_complete(self):
        self.assertEqual(PUBLICATION_LINKS[353], {
            "dzen": "https://dzen.ru/video/watch/6ab5115836926d6212ed3251",
            "rutube": "https://rutube.ru/video/b41c7d33bbcc34f0feb9bc53d131af3b/",
            "vk_video": "https://vkvideo.ru/video-227129566_456239086",
            "yandex_music": "https://music.yandex.ru/album/27600967/track/156259791",
            "youtube": "https://youtu.be/liRdiVqP8Hs",
        })

    def test_latest_episode_is_in_stats_collection_without_duplicates(self):
        self.db.sync_podcast_catalog(PODCASTS)
        self.db.sync_publication_links(PUBLICATION_LINKS)
        self.db.sync_podcast_catalog(PODCASTS)
        self.db.sync_publication_links(PUBLICATION_LINKS)
        with self.db.connect() as connection:
            rows = connection.execute("""SELECT p.code, ep.url FROM episode_publications ep
                JOIN podcast_episodes pe ON pe.id=ep.episode_id
                JOIN platforms p ON p.id=ep.platform_id
                WHERE pe.telegram_post_id=379 ORDER BY p.code""").fetchall()
        self.assertEqual(len(rows), 5)
        self.assertEqual(dict(rows), {**PUBLICATION_LINKS[379], "telegram": "https://t.me/sergsyp/379"})
        self.assertEqual({row["platform_code"] for row in self.db.active_publications() if row["url"] in dict(rows).values()}, set(dict(rows)))

    def test_episode_398_registration_and_idempotence(self):
        for _ in range(2):
            self.db.sync_podcast_catalog(PODCASTS)
            self.db.sync_publication_links(PUBLICATION_LINKS)
        with self.db.connect() as connection:
            episodes = connection.execute("SELECT id,season_number,episode_number,title FROM podcast_episodes WHERE telegram_post_id=398").fetchall()
            rows = connection.execute("SELECT p.code,ep.url FROM episode_publications ep JOIN podcast_episodes pe ON pe.id=ep.episode_id JOIN platforms p ON p.id=ep.platform_id WHERE pe.telegram_post_id=398 ORDER BY p.code").fetchall()
        self.assertEqual(len(episodes), 1)
        self.assertEqual(episodes[0][1:3], (12, 4))
        self.assertNotIn("(1/2)", episodes[0][3])
        self.assertEqual(len(rows), 5)
        self.assertEqual(dict(rows), {**PUBLICATION_LINKS[398], "telegram": "https://t.me/sergsyp/398"})
        selected = [row for row in self.db.active_publications() if row["url"] in dict(rows).values()]
        self.assertEqual(len(selected), 5)

    def test_failed_run_does_not_replace_latest_value(self):
        self.db.sync_podcast_catalog({1: [("Выпуск", "Описание", 999)]})
        publication = self.db.active_publications()[0]
        first = self.db.start_stats_run(1)
        self.db.save_publication_stat(first, publication["id"], 100, 20)
        self.db.finish_stats_run(first, 1, 0)
        failed = self.db.start_stats_run(1)
        self.db.save_stats_error(failed, publication["id"], 3, "Timeout", "timeout")
        self.db.finish_stats_run(failed, 0, 1)
        with self.db.connect() as connection:
            self.assertEqual(connection.execute(
                "SELECT view_count FROM publication_latest_stats").fetchone()[0], 100)

    def test_collection_status_reports_run_platforms_and_errors(self):
        self.db.sync_podcast_catalog({1: [("Выпуск", "Описание", 999)]})
        publication = self.db.active_publications()[0]
        run_id = self.db.start_stats_run(1)
        self.db.save_publication_stat(run_id, publication["id"], 321, 40)
        self.db.finish_stats_run(run_id, 1, 0)

        report = self.db.collection_status()

        self.assertEqual(report["last_run"]["id"], run_id)
        self.assertEqual(report["last_run"]["status"], "success")
        self.assertEqual(report["platforms"][0]["name"], "Telegram")
        self.assertEqual(report["platforms"][0]["success_count"], 1)
        self.assertEqual(report["latest"]["count"], 1)


if __name__ == "__main__":
    unittest.main()
