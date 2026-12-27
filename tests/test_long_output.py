import json
import os
import tempfile
import unittest
from pathlib import Path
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
        "choices": [
            {"finish_reason": finish, "message": {"content": text, "reasoning_content": "not-output"}}
        ]
    }


class LongOutputs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.b = bot
        for name, value in [
            ("COOLDOWN", 0),
            ("dialog", {}),
            ("code_drafts", {}),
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

    async def test_scene_empty_limit_does_not_simplify(self):
        post = self.responses(reply(None, "length"), reply("<svg/>"))
        with patch.dict(os.environ, {"ART_MAX_TOKENS": ""}):
            result = await self.b.art_once("full detail", "draw", images=["one", "two"])
        self.assertEqual(result, "<svg/>")
        a, b = [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual(b["max_tokens"], 2 * a["max_tokens"])
        self.assertEqual(b["reasoning_effort"], a["reasoning_effort"])
        self.assertEqual(b["messages"][1:], a["messages"][1:])
        self.assertNotIn("Упрости", b["messages"][0]["content"])
        self.assertNotIn("исчерпала", str(self.b.retry_notice.await_args))

    async def test_scene_empty_length_fallback_is_bounded(self):
        self.enterContext(patch.object(self.b, "ART_MODEL", "gpt-test"))
        empty = reply(None, "max_output_tokens")
        post = self.responses(empty, empty, reply("<svg>", "length"), reply("</svg>"))
        with patch.dict(os.environ, {"ART_MAX_TOKENS": "8192"}), patch.object(self.b, "ART_MAX_TOKENS", 8192):
            self.assertEqual(await self.b.art_once("svg", "draw"), "<svg></svg>")
        calls = [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual([p["reasoning_effort"] for p in calls], ["xhigh", "xhigh", "medium", "xhigh"])
        self.assertEqual([p["max_tokens"] for p in calls], [8192] * 4)
        self.assertNotIn("not-output", str(calls))
        post = self.responses(empty, empty, empty)
        with self.assertRaisesRegex(ApiError, "лимита одного ответа"):
            await self.b.art_once("svg", "draw")
        self.assertEqual(post.call_count, 3)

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

    async def test_incomplete_token_reason_and_filter(self):
        body = {
            **reply(None, "incomplete"),
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
        }
        post = self.responses(body, reply("ok"))
        with patch.dict(os.environ, {"CODE_MAX_TOKENS": ""}):
            await self.b.handle(self.msg, "напиши код python", None)
        self.assertEqual(post.call_args.kwargs["json"]["max_tokens"], 32768)
        body["incomplete_details"]["reason"] = "content_filter"
        post = self.responses(body)
        with self.assertRaisesRegex(ApiError, "Фильтр"):
            await self.b.art_once("world3d", "test")
        self.assertEqual(post.call_count, 1)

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

    async def test_continue_html_after_two_timeouts(self):
        title = "зделай хтмл сайт по фото"
        photo = SimpleNamespace(file_id="photo", file_size=15)
        original = self.msg.model_copy(update={"photo": [photo]})
        prefix = "<!doctype html><html>\r\n<body>Part "
        self.document.return_value = SimpleNamespace(message_id=108)
        post = self.responses(
            reply(prefix, "length"), (504, "timeout"), (504, "timeout"), reply("2</body></html>")
        )
        image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}

        async def download(file_id, destination):
            if file_id == "saved":
                Path(destination).write_bytes(self.document.await_args.args[0].data)

        bot = AsyncMock()
        bot.download.side_effect = download
        draft = self.msg.model_copy(
            update={"message_id": 108, "document": SimpleNamespace(file_id="saved", file_size=100)}
        )
        cmd = self.msg.model_copy(update={"text": "/continue", "reply_to_message": draft})
        with patch.object(self.b, "look", AsyncMock(return_value=([image], "sample"))):
            await self.b.handle(original, title, bot)
            self.assertEqual(self.document.await_args.args[0].filename, "partial.txt")
            self.assertIn("/continue", self.document.await_args.kwargs["caption"])
            self.b.dialog[self.b.user_key(cmd)] = [{"role": "user", "content": "other question"}]
            for other in (
                {"from_user": SimpleNamespace(id=42)},
                {"is_topic_message": True, "message_thread_id": 7},
                {"chat": SimpleNamespace(id=-400)},
                {"reply_to_message": None},
            ):
                await self.b.continue_code(cmd.model_copy(update=other), bot)
            self.assertEqual(post.call_count, 3)
            await self.b.continue_code(cmd, bot)
            await self.b.continue_code(cmd, bot)
        self.assertEqual([c.args[0] for c in bot.download.await_args_list], ["photo", "saved", "photo"])
        self.assertEqual(post.call_count, 4)
        msgs = post.call_args.kwargs["json"]["messages"]
        self.assertNotIn("other question", str(msgs))
        self.assertIn(image, msgs[1]["content"])
        self.assertEqual(msgs[-2]["content"], prefix)
        self.assertTrue(post.call_args_list[2].kwargs["json"]["stream"])
        self.assertEqual(self.document.await_count, 2)
        page = self.document.await_args.args[0]
        self.assertEqual(page.filename, "index.html")
        self.assertEqual(page.data.decode(), prefix + "2</body></html>")
        self.assertFalse(self.b.code_drafts)

    async def test_continue_no_progress_keeps_original(self):
        self.document.return_value = SimpleNamespace(message_id=55)
        original = "```python\ndef test():\n"
        with patch.object(continuation, "MAX_PARTS", 1):
            self.responses(reply(original, "length"), (504, "timeout"), reply("    pass\n```"))
            await self.b.handle(self.msg, "напиши код python", None)
            draft = self.msg.model_copy(
                update={"message_id": 55, "document": SimpleNamespace(file_id="saved", file_size=100)}
            )
            cmd = self.msg.model_copy(update={"reply_to_message": draft})
            bot = AsyncMock()
            bot.download.side_effect = lambda file_id, destination: Path(destination).write_text(original)
            await self.b.continue_code(cmd, bot)
            self.assertEqual(self.document.await_count, 1)
            self.assertTrue(self.b.code_drafts)
            with patch.object(self.b, "send", AsyncMock()) as send:
                await self.b.continue_code(cmd, bot)
                send.assert_awaited_once_with(cmd, original + "    pass\n```")
            self.assertFalse(self.b.code_drafts)

    async def test_timeout_in_middle_of_scene(self):
        prefix = '{"objects":[{"id":"hero","shape":"box"},'
        tail = '{"parent":"hero","shape":"cone"}]}'
        post = self.responses(reply(prefix, "length"), (504, "timeout"), reply(tail))
        result = await self.b.art_once("world3d", "3d")
        self.assertEqual(result, prefix + tail)
        world3d.validate(json.loads(result))
        last = post.call_args.kwargs["json"]
        self.assertEqual(last["messages"][-2]["content"], prefix)
        self.assertTrue(last["stream"])

    async def test_partial_base_after_504(self):
        post = self.responses(
            (504, "timeout"),
            (504, "timeout"),
            reply('{"objects":[', "length"),
            reply('{"id":"a","shape":"box","spin":[0,20,0]}]}'),
            reply('{"objects":[{"shape":"cone","parent":"a"}]}'),
        )
        job = Job()
        job.run = AsyncMock(return_value={"warnings": [], "path": "test.mp4"})
        with patch.object(self.b.asyncio, "sleep", AsyncMock()):
            plan, _ = await self.b.quick_render(job, "создай 3д видео 2 минуты", "video", ".")
        self.assertEqual(post.call_count, 5)
        self.assertEqual(plan["duration"], 120)
        self.assertEqual(len(plan["layers"][0]["world3d"]["objects"]), 2)

    async def test_stalled_scene_is_bounded(self):
        post = self.responses(reply('{"objects":[', "length"), (504, "timeout"), (504, "timeout"))
        with self.assertRaisesRegex(ApiError, "Код сцены не завершён"):
            await self.b.art_once("world3d", "3d")
        self.assertEqual(post.call_count, 3)

    async def test_scene_context_restart_only_trims_model_input(self):
        prefix = '{"sky":"#113355","objects":[' + " " * 8000
        tail = '{"shape":"box"}]}'
        post = self.responses(reply(prefix, "length"), (400, "context_length_exceeded"), reply(tail))
        answer = await self.b.art_once("world3d", "3d")
        self.assertEqual(answer, prefix + tail)
        self.assertEqual(post.call_args.kwargs["json"]["messages"][-2]["content"], prefix[-6000:])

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
