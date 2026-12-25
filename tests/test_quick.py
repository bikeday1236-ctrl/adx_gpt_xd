import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from editor import drive
from editor.jobs import Job
from editor.legacy import ApiError
from editor.media import Reader, probe
from editor.quick import intent, unpack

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

    def test_template_scope(self):
        self.assertIsNone(drive.match(REQ + " по Марсу", 4, "video", "horizontal"))
        self.assertIsNone(drive.match(REQ, 4, "video", "vertical"))
        self.assertIsNone(drive.match(REQ, 4, "png", "horizontal"))
        p = drive.match("видео кот едет на синей машине 3с без звука", 3, "video", "horizontal")
        self.assertEqual(p["audio"], [])
        self.assertIn("#247acf", next(o["svg"] for o in p["layers"] if o["id"] == "body"))

    def test_wheel_follows_parent(self):
        art = SVG.replace(
            '<circle cx="90" cy="300" r="21"/>',
            '<g data-turn="720" data-cx="0" data-cy="0"><circle cx="90" cy="300" r="21"/></g>',
        )
        plan = unpack(art, REQ, "video", "horizontal")
        wheel = next(l for l in plan["layers"] if l.get("keys") and l["keys"][0]["rotate"])
        parent = next(l for l in plan["layers"] if l["id"] == wheel["parent"])
        self.assertTrue(parent["group"])
        self.assertEqual(wheel["ax"], 90 / 800)
        self.assertEqual(wheel["ay"], 300 / 450)
        self.assertAlmostEqual(parent["keys"][0]["x"] - parent["x"], 350 / 800)
        self.assertEqual(wheel["keys"][0]["x"], wheel["ax"])

    async def test_drive(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(self.bot, "art_once", AsyncMock()) as ai:
            plan, out = await self.bot.quick_render(Job(), REQ, "video", folder, preview=True)
            ai.assert_not_awaited()
            self.assertEqual(out["warnings"], [])
            self.assertEqual(plan["fps"], 30)
            self.assertEqual(out["frames"], 60)
            self.assertEqual(probe(out["path"])["duration"], 4)

    async def test_catrabbit(self):
        req = "зделай 2д видео кодом 4секунды котокроль едет на машине"
        self.assertEqual(intent(req), "video")
        self.assertIsNone(drive.match(req + " по лесу", 4, "video", "horizontal"))
        with tempfile.TemporaryDirectory() as folder, patch.object(self.bot, "art_once", AsyncMock()) as ai:
            p, out = await self.bot.quick_render(Job(), req, "video", folder, preview=True)
            ai.assert_not_awaited()
            self.assertEqual(probe(out["path"])["duration"], 4)
            self.assertIn("#f19bad", next(o["svg"] for o in p["layers"] if o["id"] == "head"))

    async def test_timeout_retry(self):
        with patch.object(
            self.bot, "complete", AsyncMock(side_effect=[ApiError("timeout", 408), {"content": SVG}])
        ) as api:
            self.assertEqual(await self.bot.art_once("svg", "test"), SVG)
            self.assertTrue(api.await_args.kwargs["plain_art"])
            self.assertEqual(api.await_count, 2)

    async def test_no_motion_retry(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(self.bot, "VISION_MODEL", "vision"),
            patch.object(
                self.bot, "art_once", AsyncMock(side_effect=[SVG.replace('data-dx="350"', ""), SVG])
            ) as ai,
        ):
            p, out = await self.bot.quick_render(Job(), "мультфильм", "video", folder, preview=True)
            self.assertEqual(ai.await_count, 2)
            self.assertIn("движения", ai.await_args.args[3])
            self.assertNotIn("camera", p)

    async def test_review_timeout_keeps_scene(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(self.bot, "VISION_MODEL", "vision"),
            patch.object(self.bot, "art_once", AsyncMock(side_effect=[SVG, ApiError("Нет ответа")])) as ai,
        ):
            p, out = await self.bot.quick_render(Job(), "рисунок", "png", folder)
            self.assertEqual(ai.await_count, 2)
            self.assertTrue(ai.await_args.args[-1][0].startswith(b"\x89PNG"))
            self.assertEqual(out["frames"], 1)

    async def test_scene(self):
        self.assertEqual(intent(REQ), "video")
        self.assertIsNone(intent("как сделать видео"))
        self.assertIsNone(intent("сделай видео из фото"))
        self.assertEqual(intent("сделай фото кота"), "png")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(self.bot, "art_once", AsyncMock(side_effect=[SVG, "OK"])) as ai,
        ):
            p, out = await self.bot.quick_render(Job(), "видео машинка 4с", "video", folder)
            self.assertEqual(ai.await_count, 2)
            self.assertEqual(probe(out["path"])["duration"], 4)
            self.assertEqual(out["frames"], 120)
            self.assertEqual(out["size"], [1280, 720])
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

    async def test_hidden_motion(self):
        invisible = SVG.replace('data-dx="350"', 'opacity="0" data-dx="350"')
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(self.bot, "art_once", AsyncMock(return_value=invisible)) as ai,
        ):
            with self.assertRaisesRegex(ApiError, "Кадры одинаковые"):
                await self.bot.quick_render(Job(), "машина", "video", folder)
            self.assertEqual(ai.await_count, 3)
            self.assertFalse(os.path.exists(os.path.join(folder, "video.mp4")))

    async def test_timeout(self):
        self.assertEqual(self.bot.QUICK_SECONDS, 450)
        with (
            patch.object(self.bot, "QUICK_SECONDS", 0.05),
            patch.object(self.bot, "semaphore", asyncio.Semaphore(0)),
            patch.object(self.bot, "art_once", AsyncMock()) as ai,
        ):
            await asyncio.wait_for(self.bot.handle(self.m, "кот", None, force_photo=True), 1)
            ai.assert_not_awaited()
        self.assertNotIn(99, self.bot.busy)
        self.assertNotIn((99, 99, 0), self.bot.JOBS)
        self.assertIn("Лимит", self.m.reply.await_args.args[0])
