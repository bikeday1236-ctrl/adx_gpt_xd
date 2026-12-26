import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
from aiogram.types import Message

from editor import continuation, production, provider, quick, scene3d, world3d
from editor.jobs import Job
from editor.legacy import ApiError
from editor.media import probe
from editor.project import normalize


def reply(text, finish="stop"):
    return {
        "choices": [{"finish_reason": finish, "message": {"content": text, "reasoning_content": "not-output"}}]
    }


class LongOutputs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.b = bot
        for name, value in [
            ("COOLDOWN", 0),
            ("dialog", {}),
            ("PROVIDERS", [("key", "url", "gpt-test")]),
            ("reply_model", lambda _: "gpt-test"),
            ("ART_MODEL", None),
            ("retry_notice", AsyncMock()),
        ]:
            self.enterContext(patch.object(bot, name, value))
        self.enterContext(patch.object(provider, "_stream_pause", {}))
        self.msg = Message.model_validate(
            dict(
                message_id=7,
                date=1711200100,
                chat=dict(id=-500, type="group"),
                from_user=dict(id=111, is_bot=False, first_name="Test"),
            )
        )
        self.enterContext(patch.object(Message, "reply", AsyncMock(return_value=AsyncMock())))
        self.document = self.enterContext(patch.object(Message, "reply_document", AsyncMock()))

    def responses(self, *bodies):
        session = self.enterContext(patch.object(self.b.aiohttp, "ClientSession"))
        post = session.return_value.__aenter__.return_value.post = MagicMock()

        def make(body):
            ctx = MagicMock()
            r = ctx.__aenter__.return_value
            r.status = 200
            r.headers = {}
            if isinstance(body, bytes):

                async def chunks():
                    yield body

                r.headers = {"Content-Type": "text/event-stream"}
                r.content = SimpleNamespace(iter_any=chunks)
            elif isinstance(body, tuple):
                r.status, why = body
                r.text = AsyncMock(return_value=why)
            else:
                r.json = AsyncMock(return_value=body)
            return ctx

        post.side_effect = [make(b) for b in bodies]
        return post

    async def test_html_photo_no_visible_tokens(self):
        site_request = "зделай кодом хтмл сайт где будет моделтка етого чела очень проработаная можно пообглядывать повертеть"
        self.assertTrue(production.source_request(site_request))
        self.assertTrue(production.source_request("зделай кодом хтмл сайт с 3д моделью с фото"))
        self.assertFalse(production.html_request("напиши на Python парсер HTML"))
        msg = self.msg.model_copy(update={"photo": [SimpleNamespace(file_id="picture", file_size=200)]})
        image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}
        post = self.responses(
            reply(None, "length"), reply("<!doctype html><html><body>", "length"), reply("Result</body></html>")
        )
        with (
            patch.object(self.b, "look", AsyncMock(return_value=([image], "sample"))),
            patch.dict(os.environ, {"CODE_MAX_TOKENS": ""}),
        ):
            await self.b.handle(msg, site_request, AsyncMock())
        payloads = [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual([p["max_tokens"] for p in payloads], [16384, 32768, 16384])
        for p in payloads:
            self.assertIn(image, p["messages"][1]["content"])
            self.assertNotIn("tools", p)
            self.assertNotIn("not-output", str(p))
        self.assertNotEqual(payloads[0]["messages"][0], payloads[1]["messages"][0])
        self.document.assert_awaited_once()
        page = self.document.await_args.args[0]
        self.assertEqual(page.filename, "index.html")
        self.assertEqual(page.data, b"<!doctype html><html><body>Result</body></html>")

    async def test_explicit_token_budget_is_preserved(self):
        post = self.responses(reply("", "length"), reply("result"))
        with patch.dict(os.environ, {"CODE_MAX_TOKENS": "8192"}), patch.object(self.b, "CODE_MAX_TOKENS", 8192):
            await self.b.handle(self.msg, "напиши код на Lua", None)
        self.assertEqual([c.kwargs["json"]["max_tokens"] for c in post.call_args_list], [8192, 8192])

    async def test_web_budget_rejected(self):
        post = self.responses(reply(None, "length"), (400, "context_length_exceeded"), reply("<html>OK</html>"))
        with patch.dict(os.environ, {"CODE_MAX_TOKENS": ""}):
            await self.b.handle(self.msg, "сделай сайт html", None)
        self.assertEqual([c.kwargs["json"]["max_tokens"] for c in post.call_args_list], [16384, 32768, 16384])
        self.assertEqual(self.document.await_args.args[0].filename, "index.html")

    async def test_http_504_recovery_with_details(self):
        request = "зделай мега крутую 3д сцену все проработаное видео где котокроль едет на машине порше 911 5секунд видео все очень крутое крутые модели"
        self.assertEqual(quick.intent(request), "video")
        base = {"objects": [{"shape": "box", "id": "root", "spin": [0, 90, 0]}]}
        extra = {"objects": [{"shape": "sphere", "parent": "root", "pos": [0, 0.7, 0]}]}
        post = self.responses(
            b'data: {"error":"upstream_error"}\n',
            (504, "timeout"),
            reply(json.dumps(base)),
            reply(json.dumps(extra)),
        )
        with tempfile.TemporaryDirectory() as tmp:
            plan, result = await self.b.quick_render(Job(), request, "video", tmp, preview=True)
            self.assertEqual(probe(result["path"])["duration"], 5)
            self.assertEqual(plan["layers"][0]["world3d"]["objects"], base["objects"] + extra["objects"])
        self.assertEqual(post.call_count, 4)
        calls = [c.kwargs["json"] for c in post.call_args_list]
        self.assertNotIn("stream", calls[1])
        self.assertTrue(calls[2]["stream"])
        self.assertEqual(calls[2]["messages"][1]["content"], request)
        self.assertIn(scene3d.BASE_PASS, calls[2]["messages"][0]["content"])
        self.assertIn(scene3d.DETAIL_PASS, calls[3]["messages"][-1]["content"])

    async def test_details_fail_keep_base(self):
        job = Job()
        job.run = AsyncMock(return_value={"warnings": [], "path": "mock.mp4"})
        base = {"objects": [{"shape": "box", "spin": [0, 90, 0]}]}
        self.responses((504, "timeout"), (504, "timeout"), reply(json.dumps(base)), (504, "timeout"))
        with patch.object(self.b.asyncio, "sleep", AsyncMock()):
            plan, result = await self.b.quick_render(job, "сделай видео 3д 5с", "video", ".")
        self.assertEqual(plan["layers"][0]["world3d"], base)
        self.assertIn("базовую", result["caption"])
        self.assertEqual(job.run.await_count, 2)

    async def test_no_recovery_on_permanent_errors(self):
        for status in (401, 402, 403, 429):
            post = self.responses((status, "rejected"))
            with self.assertRaises(ApiError):
                await self.b.quick_render(Job(), "создай 3д видео 5 секунд", "video", ".")
            self.assertEqual(post.call_count, 1)

    async def test_code_round_trip(self):
        code = "".join(f"v{i} = {i}\n" for i in range(6000))
        first = "```python\n" + code[:20503]
        event = b"data: " + json.dumps(reply(first, "length")).encode() + b"\n"
        post = self.responses(event, reply(code[20503:40107], "max_tokens"), reply(code[40107:] + "```"))
        await self.b.handle(self.msg, "напиши много кода на Python для обработки видео", None)
        self.document.assert_awaited_once()
        f = self.document.await_args.args[0]
        self.assertEqual(f.filename, "code1.py")
        self.assertEqual(f.data.decode(), code)
        self.assertEqual(post.call_count, 3)
        for call in post.call_args_list:
            payload = call.kwargs["json"]
            self.assertNotIn("tools", payload)
            self.assertEqual(payload["max_tokens"], 16384)
            self.assertEqual(payload["reasoning_effort"], "xhigh")
            self.assertNotIn("not-output", str(payload))

    async def test_cap_and_dropped_stream(self):
        post = self.responses(
            (400, "use max_completion_tokens instead of max_tokens"),
            b'data: {"choices":[{"delta":{"content":"def f():\\n"}}]}\n',
            reply("    return 42"),
        )
        data, why = await continuation.source(
            [{"role": "user", "content": "code"}],
            lambda messages, **kw: self.b.complete(messages, creative=True, source=True, **kw),
            AsyncMock(),
        )
        self.assertEqual(data, "def f():\n    return 42")
        self.assertFalse(why)
        self.assertIn("max_completion_tokens", post.call_args_list[1].kwargs["json"])

    async def test_logical_parts_and_unclosed_block(self):
        generate = AsyncMock(
            side_effect=[
                {"content": "```python\ndef f():\n<<<ADX_MORE>>>"},
                {"content": "    x = 2\n"},
                {"content": "    return x\n```"},
            ]
        )
        code, reason = await continuation.source([], generate, AsyncMock())
        self.assertEqual(code, "```python\ndef f():\n    x = 2\n    return x\n```")
        self.assertEqual(reason, "")

    async def test_compact_on_context_error(self):
        text = "a" * 8000 + "\n"
        post = self.responses(reply(text, "length"), (400, "context_length_exceeded"), reply("end"))
        data, reason = await continuation.source(
            [{"role": "user", "content": "test"}],
            lambda messages, **kw: self.b.complete(messages, creative=True, source=True, **kw),
            AsyncMock(),
        )
        self.assertEqual(data, text + "end")
        self.assertFalse(reason)
        self.assertEqual(len(post.call_args.kwargs["json"]["messages"][-2]["content"]), 6000)

    async def test_cutoff_sends_draft(self):
        with patch.object(continuation, "MAX_PARTS", 2):
            self.responses(reply("function test()", "length"), reply(" return 8", "length"))
            await self.b.handle(self.msg, "напиши скрипт на Luau", None)
        f = self.document.await_args.args[0]
        self.assertEqual((f.filename, f.data), ("partial.txt", b"function test() return 8"))
        self.assertIn("не завершён", self.document.await_args.kwargs["caption"])

    async def test_incomplete_status(self):
        self.responses({**reply("def demo():\n", None), "status": "incomplete"}, reply("    pass"))
        data, why = await continuation.source(
            [{"role": "user", "content": "code"}],
            lambda messages, **kw: self.b.complete(messages, creative=True, source=True, **kw),
            AsyncMock(),
        )
        self.assertEqual(data, "def demo():\n    pass")
        self.assertFalse(why)

    async def test_long_prompt_review(self):
        job = Job()
        job.run = AsyncMock(return_value={"warnings": [], "path": "mock.mp4"})
        scene = json.dumps({"objects": [{"shape": "box"}]})
        with (
            patch.object(self.b, "VISION_MODEL", None),
            patch.object(self.b, "art_once", AsyncMock(side_effect=[scene, "OK"])) as ai,
        ):
            plan, _ = await self.b.quick_render(job, "сделай 3д видео на 2 минуты", "video", ".")
        self.assertEqual(plan["duration"], 120)
        self.assertIn("cameraKeys", ai.await_args.args[3])
        self.assertEqual(ai.await_count, 2)

    async def test_partial_tools_not_run(self):
        body = reply("", "length")
        body["choices"][0]["message"]["tool_calls"] = [{"function": {"name": "animate", "arguments": "{}"}}]
        self.responses(body, body)
        with self.assertRaises(ApiError):
            await self.b.complete([], tools=self.b.TOOLS)

    async def test_3d_many_parts(self):
        post = self.responses(
            reply('{"objects":[', "length"),
            reply('{"shape":"box"},', "max_tokens"),
            reply('{"shape":"cone"}]}'),
        )
        doc = await self.b.art_once("world3d", "draw")
        self.assertEqual(post.call_count, 3)
        world3d.validate(json.loads(doc))

    def test_routing(self):
        for text, seconds in (
            ("зделай видео 3д на 1 минуту 30 секунд", 90),
            ("3d анимация 1,5 мин", 90),
            ("создай видео кодом 3д на 55с", 55),
            ("сделай 3D видео на 5 минут", 300),
            ("создай видео 3д 01:35", 95),
            ("зделай 3д видео 9:16 на 2 минуты", 120),
            ("создай 3д видео 9:16 1:20", 80),
            ("зделай 3д видео на одну минуту и 15 секунд", 75),
        ):
            self.assertEqual(quick.intent(text), "video")
            self.assertEqual(quick.duration(text), seconds)
        self.assertTrue(production.source_request("напиши код для 3д видео"))
        self.assertIsNone(quick.intent("создай код для 3д видео"))
        self.assertIsNone(quick.intent("сделай видео на 100 секунд"))

    def test_timed_scene(self):
        keys = [[0, 0, 2, 0, 0, 0, 0], [0.5, 4, 4, 0, 0, 90, 0], [1, 3, 3, 0, 0, 140, 0]]
        scene = dict(
            objects=[dict(shape="box", motion=keys)],
            cameraKeys=[[0, 0, 10, 7, 0, 1, 0, 50], [1, 120, 15, 6, 0, 1, 0, 40]],
        )
        np.testing.assert_allclose(world3d.interpolate(keys, 0.5), keys[1][1:])
        normalize(scene3d.plan(scene, "video", "vertical", 300))
        with self.assertRaises(ValueError):
            normalize(scene3d.plan(scene, "video", "vertical", 301))
        with self.assertRaises(ValueError):
            world3d.validate({**scene, "cameraKeys": scene["cameraKeys"][::-1]})

    async def test_long_real_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            scene = dict(objects=[dict(shape="box", spin=[0, 360, 0])])
            plan = scene3d.plan(scene, "video", "horizontal", 16.2)
            plan["fps"] = 5
            result = await Job().run("render", [], tmp, meta=[], plan=plan, options={"preview": True})
            self.assertEqual(result["frames"], 81)
            self.assertAlmostEqual(probe(result["path"])["duration"], 16.2, places=1)
