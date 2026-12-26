import asyncio
import sqlite3
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText

from editor.clan import IDLE, ClanTracker, fetch, report, scores


def sample():
    clan = {
        "Name": "B1ZE",
        "Owner": 1,
        "Members": [{"UserID": 1}, {"UserID": 2}, {"UserID": 3}],
        "Battles": {
            "B": {
                "Points": 501,
                "Place": 12,
                "PointContributions": [
                    {"UserID": 2, "Points": 300},
                    {"UserID": 1, "Points": 201},
                    {"UserID": 4, "Points": 999},
                ],
            }
        },
    }
    return dict(scores(clan, "B", {"meta": {"title": "Test"}}, []), names={"1": "Owner", "2": "Best"})


class TestClan(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.c = ClanTracker(self.db)
        self.bot = AsyncMock()
        self.bot.send_message.return_value.message_id = 88

    def test_report(self):
        d = sample()
        now = datetime(2026, 12, 24, 22, tzinfo=timezone.utc)
        txt = report(d, {"battle": "B", "points": {"1": 199}}, now)
        for s in [
            "25.12.2026 01:00 МСК",
            "Members: 3/50",
            "Total points: 501",
            "Place: 12",
            "🥇 Best - 300⭐",
            "🥈 Owner - 201⭐ (+2)",
            "🥉 ID3 - 0⭐",
        ]:
            self.assertIn(s, txt)
        self.assertNotIn("(+", report(d, {"battle": "A", "points": {"1": 1}}, now))

    async def test_idle_live_restart_and_off(self):
        with patch("editor.clan.fetch", AsyncMock(return_value=None)):
            await asyncio.gather(self.c.check(self.bot, -1, 77), self.c.check(self.bot, -1, 77))
            self.bot.send_message.assert_awaited_once_with(-1, IDLE, message_thread_id=77)
        with patch("editor.clan.fetch", AsyncMock(return_value=sample())):
            await ClanTracker(self.db).check(self.bot, -1, 99)
        self.assertEqual(self.bot.edit_message_text.await_args.kwargs, dict(chat_id=-1, message_id=88))
        self.assertIn("LIVE", self.bot.edit_message_text.await_args.args[0])
        before = self.c.get(-1)
        with patch("editor.clan.fetch", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            await ClanTracker(self.db).check(self.bot, -1)
        self.assertEqual(self.c.get(-1), before)
        await self.c.check(self.bot, -1, off=True)
        self.assertIsNone(self.c.get(-1))

    async def test_deleted(self):
        with patch("editor.clan.fetch", AsyncMock(return_value=None)):
            await self.c.check(self.bot, -1, 77)
            self.bot.edit_message_text.side_effect = TelegramBadRequest(
                method=EditMessageText(text="a"), message="message to edit not found"
            )
            await self.c.check(self.bot, -1)
            self.assertEqual(self.bot.send_message.await_count, 2)

    async def test_active_and_legacy_data(self):
        clan = {
            "Name": "B1ZE",
            "Owner": 5,
            "Members": [],
            "Contribution": {"Battle": [{"UserID": 5, "Points": 100}]},
        }
        with (
            patch(
                "editor.clan.game",
                side_effect=[
                    {"activeBattleConfigName": "B"},
                    {"meta": {"state": "live"}, "topClans": [{"name": "B1ZE", "rank": 10, "points": 101}]},
                    clan,
                ],
            ),
            patch("editor.clan.usernames", side_effect=TimeoutError),
        ):
            d = await fetch()
            self.assertEqual((d["total"], d["place"], d["points"]), (101, 10, {"5": 100}))
        with patch("editor.clan.game", return_value={"activeBattleConfigName": None}):
            self.assertIsNone(await fetch())
