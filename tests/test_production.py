import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from editor import production, quick
from editor.jobs import Job
from editor.legacy import ApiError
from editor.media import probe


class Production(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.bot = bot
        self.message = SimpleNamespace(
            from_user=SimpleNamespace(id=981), chat=SimpleNamespace(id=981), reply_video=AsyncMock()
        )

    def test_routing(self):
        for req in ("напиши код на python", "исправь скрипт", "сделай картинку", "сгенерируй 3д анимацию"):
            self.assertTrue(production.creative(req), req)
        for req in ("как дела?", "объясни этот код", "что на фото?", "кто снял видео?", "сгенерируй текст"):
            self.assertFalse(production.creative(req), req)
        for req in (
            "сделай видео и смонтируй его",
            "зделай 3д видео машины и сделай из него едит",
            "создай анимацию с монтажом",
        ):
            self.assertEqual(quick.intent(req), "video")
            self.assertTrue(production.post_requested(req))
        self.assertFalse(production.post_requested("видео кота без монтажа"))
        self.assertEqual(quick.intent("сделай видео без монтажа"), "video")
        self.assertIsNone(quick.intent("сделай 3д видео и нарисуй постер"))
        self.assertIsNone(quick.intent("сделай фото и видео"))
        self.assertIsNone(quick.intent("сделай эдит с этого видео"))
        self.assertIsNone(quick.intent("сделай видео из фото"))

    async def test_chat_selection_and_command(self):
        from aiogram.types import Message

        b = self.bot
        msg = Message.model_validate(
            dict(
                message_id=11,
                date=1770000000,
                chat=dict(id=-2002, type="group"),
                from_user=dict(id=994, is_bot=False, first_name="Test"),
            )
        )
        model = "deepseek-v4-pro"
        with (
            patch.object(b, "reply_model", return_value=model),
            patch.object(Message, "reply", AsyncMock(return_value=AsyncMock())),
            patch.object(b, "request_kind", AsyncMock(return_value="normal")),
            patch.object(b, "complete", AsyncMock(return_value={"content": "result"})) as api,
            patch.object(b, "send", AsyncMock()),
            patch.object(b, "dialog", {}),
        ):
            for req, creative in (("напиши код на Python", True), ("привет", False)):
                await b.handle(msg, req, None)
                self.assertEqual(api.await_args.kwargs["creative"], creative)
                self.assertEqual(api.await_args.kwargs["selected"], model)

            async def renderer(*args, **kwargs):
                self.assertEqual(b.ART_SELECTION.get(), model)

            with patch.object(b, "quick_send", side_effect=renderer) as render:
                await b.handle(msg, "зделай видео 3д котокроль едет на машине", None)
                render.assert_awaited_once()
            self.assertIsNone(b.ART_SELECTION.get())

    def test_deepseek_drawing_turns_thinking_off(self):
        plain = {"model": "deepseek/deepseek-v4.1-flash", "messages": []}
        tries = list(production.production_payloads(plain, None, True, 16384, no_thinking=True))
        self.assertEqual(tries[0]["reasoning_effort"], "none")
        self.assertEqual(tries[0]["thinking"], {"type": "disabled"})
        self.assertEqual(tries[0]["max_tokens"], 16384)
        self.assertNotIn("max", [x.get("reasoning_effort") for x in tries])

    async def test_negotiation_and_text(self):
        b = self.bot
        with (
            patch.object(b, "PROVIDERS", [("key", "url", "base-model")]),
            patch.object(b, "ART_MODEL", None),
            patch.object(b, "DEEP_MODEL", "base-model"),
            patch.object(b.aiohttp, "ClientSession") as session,
            patch.object(b, "read_reply", AsyncMock(return_value={"content": "ok"})),
        ):
            post = session.return_value.__aenter__.return_value.post = MagicMock()

            def response(status):
                ctx = MagicMock()
                resp = ctx.__aenter__.return_value
                resp.status = status
                resp.text = AsyncMock(return_value="invalid reasoning_effort")
                return ctx

            post.side_effect = [response(i) for i in (400, 422, 200, 200, 200, 200)]
            await b.complete([], art=True)
            await b.complete([], creative=True, selected="gpt-test", tools=[{"name": "test"}])
            await b.complete([])
            await b.complete([], deep=True)
            bodies = [c.kwargs["json"] for c in post.call_args_list]
            self.assertEqual(
                [x["reasoning_effort"] for x in bodies], ["max", "xhigh", "high", "xhigh", "low", "high"]
            )
            self.assertTrue(bodies[2]["stream"])
            self.assertIn("tools", bodies[3])

    async def test_production_chain(self):
        b = self.bot
        req = "зделай видео 3д котокроль едет на машине 1с и смонтируй в чб"
        artist_started, editor_started = asyncio.Event(), asyncio.Event()

        async def artist(system, prompt, *args, **kwargs):
            self.assertIn("world3d", system)
            self.assertEqual(prompt, req)
            artist_started.set()
            await asyncio.wait_for(editor_started.wait(), 2)
            return json.dumps(
                {"objects": [{"shape": "box", "size": [2, 1, 1], "spin": [0, 120, 0], "color": "#ff4010"}]}
            )

        async def editor(*args, **kwargs):
            self.assertTrue(kwargs["creative"])
            editor_started.set()
            await asyncio.wait_for(artist_started.wait(), 2)
            return '{"filter":"noir","beat":false}'

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(b, "VISION_MODEL", None),
            patch.object(b, "art_once", artist),
            patch.object(b, "ask", editor),
            patch.object(b, "make_edit", wraps=b.make_edit) as edit,
        ):
            await b.quick_send(self.message, req, "video", folder, Job())
            edit.assert_awaited_once()
            args, files, target = edit.await_args.args
            self.assertEqual(args["filter"], "noir")
            self.assertEqual(files[0][1], str(Path(folder) / "video.mp4"))
            self.assertEqual(probe(str(Path(folder) / "edit.mp4"))["duration"], 1)
            self.message.reply_video.assert_awaited_once()
            self.assertEqual(
                self.message.reply_video.await_args.args[0].data, (Path(folder) / "edit.mp4").read_bytes()
            )

    async def test_parallel_tools_and_isolation(self):
        started = []
        both = asyncio.Event()

        async def tool(name, args, req, msg, files, folder):
            started.append(folder)
            if len(started) == 2:
                both.set()
            await asyncio.wait_for(both.wait(), 1)
            self.assertTrue(Path(folder).is_dir())

        with tempfile.TemporaryDirectory() as folder, patch.object(self.bot, "run_tool", tool):
            await self.bot.run_tools([("animate", {}), ("draw_image", {})], "test", self.message, [], folder)
        self.assertEqual(len(set(started)), 2)

    async def test_tool_handoff(self):
        b = self.bot
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(b, "make_animation", AsyncMock(return_value=("source.mp4", "plan"))),
            patch.object(b, "make_edit", AsyncMock(return_value=str(Path(folder) / "final.mp4"))) as edit,
            patch.object(b, "send_mp4", AsyncMock()) as send,
        ):
            (Path(folder) / "final.mp4").write_bytes(b"final")
            await b.run_tools(
                [("animate", {}), ("make_edit", {"filter": "warm"})], "test", self.message, [], folder
            )
            self.assertEqual(edit.await_args.args[1], [("video", "source.mp4", None)])
            send.assert_awaited_once()
            self.assertEqual(send.await_args.args[2].data, b"final")

    async def test_stop_sibling_on_error(self):
        cancelled = asyncio.Event()

        async def slow():
            try:
                await asyncio.sleep(30)
            finally:
                cancelled.set()

        async def fail():
            raise ApiError("failed")

        with self.assertRaises(ApiError):
            await production.together(slow(), fail())
        self.assertTrue(cancelled.is_set())

    async def test_no_silent_fallback(self):
        b = self.bot
        with (
            patch.object(b, "quick_render", AsyncMock(return_value=({}, {"path": "original.mp4"}))),
            patch.object(b, "ask", AsyncMock(side_effect=ApiError("unavailable"))),
        ):
            _, result = await b.produce_clip(Job(), "видео с монтажом", ".")
        self.assertEqual(result["path"], "original.mp4")
        self.assertIn("исходный", result["caption"])
