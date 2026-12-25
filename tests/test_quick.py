import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from editor.jobs import Job
from editor.media import Reader, probe
from editor.quick import intent

SVG = """<svg viewBox="0 0 800 450"><rect width="800" height="450" fill="#445589"/>
<g data-dx="350"><path d="M50 300L70 245H120L150 215H220L260 245H290V300Z" fill="#ef4823"/>
<circle cx="180" cy="215" r="18" fill="#ffcd80"/>
<circle cx="90" cy="300" r="21"/><circle cx="245" cy="300" r="21"/></g></svg>"""
REQ = "зделай видео фури на едет на машине 4секунды"


class Fast(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.bot = bot
        self.m = SimpleNamespace(
            from_user=SimpleNamespace(id=99),
            chat=SimpleNamespace(id=99),
            reply=AsyncMock(),
            reply_video=AsyncMock(),
            reply_photo=AsyncMock(),
        )

    async def test_scene(self):
        self.assertEqual(intent(REQ), "video")
        self.assertIsNone(intent("как сделать видео"))
        self.assertIsNone(intent("сделай видео из фото"))
        self.assertEqual(intent("сделай фото кота"), "png")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(self.bot, "art_once", AsyncMock(return_value=SVG)) as ai,
        ):
            p, out = await self.bot.quick_render(Job(), REQ, "video", folder)
            self.assertEqual(ai.await_count, 1)
            self.assertEqual(probe(out["path"])["duration"], 4)
            self.assertEqual(out["frames"], 60)
            rd = Reader(out["path"], 800)
            try:
                self.assertGreater(rd.at(0)[270, 170, 0], 200)
                self.assertLess(rd.at(3.8)[270, 170, 0], 100)
                self.assertGreater(rd.at(3.8)[270, 500, 0], 200)
            finally:
                rd.close()

    async def test_photo(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(self.bot, "art_once", AsyncMock(side_effect=["<svg>bad", SVG])) as ai,
            patch.object(self.bot, "CF_TOKEN", None),
        ):
            await self.bot.quick_send(self.m, "картинка", "png", folder, Job())
            self.m.reply_photo.assert_awaited_once()
            self.assertEqual(ai.await_count, 2)

    async def test_timeout(self):
        async def slow(*a):
            await asyncio.sleep(10)

        with (
            patch.object(self.bot, "QUICK_SECONDS", 0.05),
            patch.object(self.bot, "art_once", slow),
            patch.object(self.bot, "CF_TOKEN", None),
        ):
            await asyncio.wait_for(self.bot.handle(self.m, "кот", None, force_photo=True), 1)
        self.assertNotIn(99, self.bot.busy)
        self.assertNotIn((99, 99, 0), self.bot.JOBS)
        self.assertIn("Лимит", self.m.reply.await_args.args[0])
