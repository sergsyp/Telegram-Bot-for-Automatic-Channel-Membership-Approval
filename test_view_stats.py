import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import view_stats

from view_stats import (
    ViewCountError,
    extract_view_count,
    parse_vk_video_id,
    parse_youtube_video_id,
)


class ViewStatsTest(unittest.TestCase):
    def test_extracts_telegram_compact_count(self):
        html = '<div data-post="sergsyp/314"><span class="tgme_widget_message_views">12.5K</span></div>'
        self.assertEqual(extract_view_count("telegram", html, "314"), 12500)

    def test_extracts_each_supported_video_platform(self):
        fixtures = {
            "vk_video": '"views":23456',
            "rutube": '"view_count":34567',
            "dzen": '"viewsCount":45678',
        }
        for platform, body in fixtures.items():
            with self.subTest(platform=platform):
                self.assertGreater(extract_view_count(platform, body), 0)

    def test_missing_public_counter_is_an_error(self):
        with self.assertRaises(ViewCountError):
            extract_view_count("yandex_music", "<html>Нет публичного счётчика</html>")

    def test_extracts_dzen_open_graph_counter(self):
        html = '<meta property="ya:ovs:views_total" content="106"/>'
        self.assertEqual(extract_view_count("dzen", html), 106)

    def test_parses_vk_video_url(self):
        self.assertEqual(
            parse_vk_video_id("https://vkvideo.ru/video-227129566_456239030"),
            "-227129566_456239030",
        )

    def test_parses_youtube_video_url(self):
        self.assertEqual(parse_youtube_video_id("https://youtu.be/EAZvhLhImec"), "EAZvhLhImec")
        self.assertEqual(parse_youtube_video_id("https://www.youtube.com/watch?feature=share&v=EAZvhLhImec"), "EAZvhLhImec")
        with self.assertRaises(ViewCountError):
            parse_youtube_video_id("https://youtube.com.evil.example/watch?v=EAZvhLhImec")


class LocalOnlyCollectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_no_cms_credentials_keeps_local_collection_without_delivery_alert(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        import view_stats

        database = MagicMock()
        database.active_publications.return_value = []
        database.start_stats_run.return_value = 1
        database.finish_stats_run.return_value = "success"
        bot = AsyncMock()
        with patch.object(view_stats, "ANALYTICS_API_URL", ""), patch.object(
            view_stats, "ANALYTICS_INGEST_TOKEN", ""
        ), patch.object(view_stats, "deliver_history") as deliver:
            await view_stats.run_daily_collection(database, bot, 127626487)
        deliver.assert_not_called()
        bot.send_message.assert_not_called()
        database.finish_stats_run.assert_called_once_with(1, 0, 0)


class YouTubeApiTest(unittest.IsolatedAsyncioTestCase):
    def publication(self, video_id="EAZvhLhImec", number=1):
        return {"id": number, "url": f"https://youtu.be/{video_id}",
                "platform_code": "youtube", "platform_name": "YouTube",
                "title": "Выпуск", "previous_view_count": 99, "last_success_at": "2026-12-01"}

    async def test_exact_matching_video_and_multi_video_collection(self):
        ids = ["EAZvhLhImec", "AbCdEfGhI12"]
        async def fake_get(url, params, headers):
            self.assertEqual(url, "https://www.googleapis.com/youtube/v3/videos")
            self.assertEqual(params["part"], "statistics")
            self.assertNotIn("key", params)
            self.assertEqual(headers["X-Goog-Api-Key"], "mock-key")
            return httpx.Response(200, json={"items": [
                {"id": "wrongVideo1", "statistics": {"viewCount": "999"}},
                {"id": params["id"], "statistics": {"viewCount": str(100 + ids.index(params["id"]))}},
            ]})
        client = MagicMock(get=AsyncMock(side_effect=fake_get))
        with patch.object(view_stats, "YOUTUBE_API_KEY", "mock-key"):
            counts = [(await view_stats.collect_youtube(client, self.publication(i)))[0] for i in ids]
        self.assertEqual(counts, [100, 101])
        self.assertEqual(client.get.await_count, 2)

    async def test_invalid_or_missing_count_does_not_save(self):
        client = MagicMock(get=AsyncMock(return_value=httpx.Response(200, json={"items": [
            {"id": "EAZvhLhImec", "statistics": {"viewCount": "-3"}}]})))
        with patch.object(view_stats, "YOUTUBE_API_KEY", "mock-key"):
            with self.assertRaises(view_stats.ViewCountError):
                await view_stats.collect_youtube(client, self.publication())

    async def test_missing_key_fails_without_network(self):
        client = MagicMock(get=AsyncMock())
        with patch.object(view_stats, "YOUTUBE_API_KEY", None):
            with self.assertRaises(view_stats.YouTubeConfigurationError):
                await view_stats.collect_youtube(client, self.publication())
        client.get.assert_not_called()

    async def test_403_and_missing_key_suppress_repeated_requests_preserve_counters(self):
        for response, key, expected_requests in (
            (httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}}), "mock-key", 1),
            (None, None, 0),
        ):
            with self.subTest(key_present=bool(key)):
                db = MagicMock()
                db.active_publications.return_value = [self.publication(number=i) for i in (1, 2)]
                db.start_stats_run.return_value = 7
                db.finish_stats_run.return_value = "error"
                client = AsyncMock()
                client.get.return_value = response
                client.__aenter__.return_value = client
                with patch.object(view_stats, "YOUTUBE_API_KEY", key), patch.object(
                    view_stats, "ANALYTICS_API_URL", ""
                ), patch.object(view_stats, "ANALYTICS_INGEST_TOKEN", ""), patch.object(
                    view_stats.httpx, "AsyncClient", return_value=client
                ):
                    await view_stats.run_daily_collection(db, AsyncMock(), 123)
                self.assertEqual(client.get.await_count, expected_requests)
                db.save_publication_stat.assert_not_called()
                self.assertEqual(db.save_stats_error.call_count, 2)
                self.assertEqual([c.args[2] for c in db.save_stats_error.call_args_list], [1, 0])
                db.finish_stats_run.assert_called_once_with(7, 0, 2)

    async def test_malformed_403_reason_is_safely_reported(self):
        client = MagicMock(get=AsyncMock(return_value=httpx.Response(
            403, json={"error": {"errors": [{"reason": ["unexpected"]}]}}
        )))
        with patch.object(view_stats, "YOUTUBE_API_KEY", "mock-key"):
            with self.assertRaises(view_stats.YouTubeConfigurationError):
                await view_stats.collect_youtube(client, self.publication())

    async def test_transport_error_never_leaks_key(self):
        request = httpx.Request("GET", "https://www.googleapis.com/youtube/v3/videos?key=mock-key")
        client = MagicMock(get=AsyncMock(side_effect=httpx.ConnectError("mock-key", request=request)))
        with patch.object(view_stats, "YOUTUBE_API_KEY", "mock-key"):
            with self.assertRaises(view_stats.ViewCountError) as caught:
                await view_stats.collect_youtube(client, self.publication())
        self.assertNotIn("mock-key", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
