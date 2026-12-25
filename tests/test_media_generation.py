import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
from aiogram.types import Message
from PIL import Image

from editor import quick, scene3d, world3d
from editor.jobs import Job
from editor.legacy import ApiError
from editor.media import probe
from editor.project import normalize

REQ = "зделай кодом видео про крека"
SVG = """<svg viewBox="0 0 800 450"><rect width="800" height="450" fill="#19283f"/>
<g data-dx="350"><circle cx="100" cy="200" r="50" fill="#ffc44e"/></g>
<g data-dx="-300"><circle cx="600" cy="300" r="35" fill="#6afaff"/></g></svg>"""


def message(**kwargs):
    return Message.model_validate(
        dict(
            message_id=65,
            date=1711200100,
            chat=dict(id=-10007, type="group"),
            from_user=dict(id=456, is_bot=False, first_name="Test"),
            **kwargs,
        )
    )


class Generation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.b = bot
        self.enterContext(patch.object(bot, "dialog", {}))
        self.enterContext(patch.object(bot, "recent_media", {}))
        self.enterContext(patch.object(bot, "VISION_MODEL", None))

    async def test_stream(self):
        async def chunks():
            yield b'data: {"choices":[{"delta":{"reasoning_content":"private"}}]}\r\n'
            yield b'data: {"choices":[{"message":{"content":[{"type":"text","text":"A'
            yield b'B"}]},"finish_reason":"stop"}]}'

        r = SimpleNamespace(
            headers={"Content-Type": "text/event-stream"}, content=SimpleNamespace(iter_any=chunks)
        )
        self.assertEqual((await self.b.read_reply(r))["content"], "AB")

    def api(self, *choices):
        self.enterContext(patch.object(self.b, "PROVIDERS", [("test", "test", "host")]))
        session = self.enterContext(patch.object(self.b.aiohttp, "ClientSession"))
        post = session.return_value.__aenter__.return_value.post = MagicMock()
        resp = post.return_value.__aenter__.return_value
        resp.status = 200
        resp.headers = {}
        resp.json = AsyncMock(side_effect=[dict(choices=[choice]) for choice in choices])
        return post

    async def test_empty_scene_then_success(self):
        self.assertEqual(quick.intent(REQ), "video")
        post = self.api(
            dict(message=dict(content=None, reasoning_content="internal")),
            dict(message=dict(content=[dict(type="text", text=SVG)])),
        )
        with tempfile.TemporaryDirectory() as folder:
            _, out = await self.b.quick_render(Job(), REQ, "video", folder, preview=True)
            self.assertEqual(probe(out["path"])["duration"], 4)
        first, second = [c.kwargs["json"] for c in post.call_args_list]
        self.assertTrue(first["stream"])
        self.assertNotIn("stream", second)
        self.assertEqual(second["model"], first["model"])
        self.assertEqual(second["messages"][1:], first["messages"][1:])
        self.assertIn(first["messages"][0]["content"], second["messages"][0]["content"])
        self.assertEqual(first["reasoning_effort"], second["reasoning_effort"])
        self.assertIn(first["reasoning_effort"], ("max", "xhigh"))

    async def test_retry_limit_and_filter(self):
        post = self.api(dict(message=dict(content=" ")), dict(message=dict(content="<think>hidden")))
        with self.assertRaisesRegex(ApiError, "код сцены"):
            await self.b.art_once("system", REQ)
        self.assertEqual(post.call_count, 2)
        post = self.api(dict(message={}, finish_reason="content_filter"))
        with self.assertRaisesRegex(ApiError, "Фильтр"):
            await self.b.art_once("system", REQ)
        self.assertEqual(post.call_count, 1)

    async def test_simple_edit(self):
        photo = message(photo=[dict(file_id="photo", file_unique_id="test", width=160, height=90)])
        m = message(reply_to_message=photo)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.jpg"
            Image.new("RGB", (160, 90), "#288ade").save(path)
            with (
                patch.object(self.b, "download", AsyncMock(return_value=[("photo", str(path), None)])),
                patch.object(self.b, "complete", AsyncMock()) as api,
                patch.object(Message, "reply_video", AsyncMock()) as send,
            ):
                await self.b.agent(m, "зделай едит с етого", None, folder, False)
                api.assert_not_awaited()
                send.assert_awaited_once()
                self.assertGreater(send.await_args.kwargs["duration"], 0)
                self.assertIn("thumbnail", send.await_args.kwargs)

    async def test_complex_edit_with_no_reply(self):
        photo = message(photo=[dict(file_id="photo", file_unique_id="test", width=160, height=90)])
        m = message(reply_to_message=photo)
        with (
            patch.object(self.b, "download", AsyncMock(return_value=[("photo", "unused", None)])),
            patch.object(self.b, "look", AsyncMock(return_value=([], ""))),
            patch.object(self.b, "complete", AsyncMock(return_value={"content": None})) as api,
            patch.object(self.b, "run_tool", AsyncMock()) as tool,
        ):
            await self.b.agent(m, "сделай эдит на 4 секунды без звука", None, ".", False)
            self.assertEqual(api.await_count, 1)
            self.assertEqual(tool.await_args.args[0], "make_edit")
            args = tool.await_args.args[1]
            self.assertEqual(args["clips"], [dict(file=1, duration=4)])
            self.assertTrue(args["mute"])
        with patch.object(self.b, "complete", AsyncMock()) as api:
            with self.assertRaisesRegex(ApiError, "прикрепи"):
                await self.b.agent(message(), "сделай эдит", None, ".", False)
            api.assert_not_awaited()
        self.assertIsNone(self.b.MUST_EDIT.search("как сделать эдит?"))
        self.assertIsNone(quick.intent("сделай едит из видео"))

    async def test_3d_render_and_repair(self):
        req = "зделай кодом видео в 3д с плавным облётом, 1с 9:16"
        self.assertEqual(quick.intent(req), "video")
        world = dict(objects=[dict(shape="box", color="#ED6936", spin=[0, 90, 0])])
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                self.b, "art_once", AsyncMock(side_effect=['{"objects":[]}', json.dumps(world)])
            ) as ai,
        ):
            plan, out = await self.b.quick_render(Job(), req, "video", folder, preview=True)
            self.assertIn("world3d", ai.await_args.args[3])
            self.assertEqual(plan["layers"][0]["world3d"], world)
            self.assertEqual(out["frames"], 15)
            self.assertEqual(probe(out["path"])["duration"], 1)
            self.assertLess(out["size"][0], out["size"][1])

    def test_3d_geometry_and_path(self):
        req = "демо 3D 4с"
        self.assertEqual(quick.intent(req), "video")
        normalize(scene3d.plan(scene3d.demo(req), "video", "horizontal", 4))
        world = dict(
            camera=[[0, 0, 5, 0, 0, 0, 40], [360, 0, 5, 0, 0, 0, 40]],
            ground=None,
            objects=[
                dict(shape="box", color="#ff0000", pos=[0, 0, 1]),
                dict(shape="sphere", color="#0000ff", pos=[0, 0, -1]),
            ],
        )
        warning = MagicMock()
        outside = {**world, "objects": [dict(shape="box", pos=[200, 0, 0])]}
        world3d.frame(outside, 240, 160, 0, on_empty=warning)
        warning.assert_called_once()
        start = world3d.frame(world, 240, 160, 0)
        mid = world3d.frame(world, 240, 160, 0.5)
        self.assertGreater(start[80, 120, 0], start[80, 120, 2])
        self.assertGreater(mid[80, 120, 2], mid[80, 120, 0])

        def eye(t):
            return world3d.camera_at(world, t)[0]

        self.assertLess(np.linalg.norm(eye(0.01) - eye(0)), np.linalg.norm(eye(0.51) - eye(0.5)) * 0.05)
        np.testing.assert_allclose(eye(0), eye(1), atol=1e-6)
        for bad in [
            dict(objects=[]),
            dict(objects=world["objects"] * 33),
            dict(camera=[[0] * 7]),
            dict(objects=[dict(shape="box", parent="missing")]),
            dict(objects=[dict(shape="python")]),
        ]:
            with self.assertRaises(ValueError):
                world3d.validate({**world, **bad})
