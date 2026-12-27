import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram.types import Message
from PIL import Image

from editor import chibi, furry
from editor.legacy import ApiError


class Artwork(unittest.TestCase):
    def test_poses_and_transparency(self):
        samples = set()
        for i, pose in enumerate(chibi.OPTIONS["pose"]):
            png = chibi.render(
                {"pose": pose, "species": chibi.OPTIONS["species"][i], "tilt": (-1) ** i * 16}, 320
            )
            with Image.open(io.BytesIO(png)) as im:
                self.assertEqual(im.mode, "RGBA")
                l, t, r, b = im.getbbox()
                self.assertTrue(min(l, t, 320 - r, 320 - b) > 8)
                self.assertGreater(im.getchannel("A").getextrema()[1], 250)
            samples.add(png)
        self.assertEqual(len(samples), len(chibi.OPTIONS["pose"]))

    def test_custom_layer(self):
        change = {
            "details": [{"layer": "head", "fill": "#60C8DA", "d": "M -20 165 L 20 165 L 0 195 Z"}],
            "species": "catbunny",
            "tail": "puff",
            "background": "#F1E3D6",
        }
        plan = chibi.update(chibi.DEFAULT, change)
        with Image.open(io.BytesIO(chibi.render(plan, 512))) as im:
            self.assertIn(
                (96, 200, 218, 255),
                set(im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()),
            )
            self.assertEqual(im.getpixel((0, 0)), (241, 227, 214, 255))
        self.assertEqual(chibi.DEFAULT["details"], [])

    def test_invalid_data(self):
        for patch_data in [
            {"tilt": float("nan")},
            {"eyes": "url(http://example.invalid)"},
            {"ear": True},
            {"pose": "missing"},
            {"fur": None},
            {"svg": "<script/>"},
            {"details": [{"fill": "none", "d": "M 3 4 <image/>"}]},
            {"details": [{"d": "M 0 1 L 0 9999", "fill": "none"}]},
        ]:
            with self.assertRaises(ValueError):
                chibi.update(chibi.DEFAULT, patch_data)

    def test_route(self):
        for text in ["нарисуй кота фурри", "зделай стикер фури с голубыми глазами", "Намалюй фурсону"]:
            self.assertTrue(furry.requested(text))
        for text in [
            "сделай видео с фурри",
            "нарисуй кота",
            "сделай промт фурри",
            "нарисуй фурри в реалистичном стиле",
            "кто такие фурри?",
        ]:
            self.assertFalse(furry.requested(text))


class Review(unittest.IsolatedAsyncioTestCase):
    async def test_compare_every_pass_and_rollback(self):
        model = AsyncMock(
            side_effect=[
                '{"pose":"sit"}',
                '{"score":68,"issue":"scarf missing","patch":{"outfit":"scarf"}}',
                '{"score":92,"patch":{"pose":"paws"}}',
                '{"score":74,"patch":{"outfit":"none"}}',
            ]
        )
        refs = ["sample1", "sample2"]
        png, plan, reviewed = await furry.illustrate("серый кот в шарфе", refs, SimpleNamespace(), model)
        self.assertTrue(reviewed)
        self.assertEqual((plan["pose"], plan["outfit"]), ("sit", "scarf"))
        self.assertEqual(png, chibi.render(plan))
        actual = []
        for call in model.await_args_list[1:]:
            images = call.kwargs["images"]
            self.assertEqual(images[0], furry.style_card())
            self.assertEqual(images[1:3], refs)
            actual.append(images[-1])
        self.assertEqual(len(set(actual)), 3)
        self.assertEqual(actual[1], furry.preview(png))
        self.assertEqual(model.await_count, 4)

    async def test_failed_or_invalid_review(self):
        model = AsyncMock(side_effect=['{"pose":"stand"}', ApiError("vision not available", 400)])
        png, _, checked = await furry.illustrate("кот", [], SimpleNamespace(), model)
        self.assertFalse(checked)
        self.assertTrue(png.startswith(b"\x89PNG"))
        model = AsyncMock(side_effect=['{"pose":"sit"}', '{"score":80,"patch":{"tilt":360}}'])
        _, plan, checked = await furry.illustrate("сидит", [], SimpleNamespace(), model)
        self.assertTrue(checked)
        self.assertEqual(plan["tilt"], 0)

    async def test_edit_previous_and_stop(self):
        model = AsyncMock(side_effect=['{"eyes":"bad"}', '{"outfit":"bell"}', '{"score":97,"patch":{}}'])
        old = chibi.update(chibi.DEFAULT, {"species": "fox", "fur": "#DF9388"})
        _, changed, checked = await furry.illustrate("добавь колокольчик", [], SimpleNamespace(), model, old)
        self.assertTrue(checked)
        self.assertEqual(model.await_count, 3)
        self.assertEqual(changed, {**old, "outfit": "bell"})
        self.assertEqual(old["outfit"], "none")


class Telegram(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.bot = bot
        self.msg = Message.model_validate(
            dict(
                chat=dict(id=-789, type="supergroup"),
                message_id=141,
                date=1721001111,
                from_user=dict(id=55, is_bot=False, first_name="User"),
                is_topic_message=True,
                message_thread_id=5,
            )
        )
        self.enterContext(patch.object(bot, "COOLDOWN", 0))
        self.enterContext(patch.object(bot, "last_art", {}))
        self.enterContext(patch.object(Message, "reply", AsyncMock(return_value=AsyncMock())))
        self.send = self.enterContext(patch.object(Message, "reply_document", AsyncMock()))

    async def test_photo_command_and_followup(self):
        b = self.bot
        bot = AsyncMock()
        img = chibi.render({"pose": "wave"}, 300)
        bot.download.side_effect = lambda fid, destination: Path(destination).write_bytes(img)
        ref = self.msg.model_copy(update={"photo": [SimpleNamespace(file_id="user-photo", file_size=len(img))]})
        cmd = self.msg.model_copy(update={"text": "/фури кот по фото", "reply_to_message": ref})
        calls = AsyncMock(
            side_effect=[
                {"content": '{"pose":"wave"}'},
                {"content": '{"score":98,"patch":{}}'},
                {"content": '{"outfit":"hoodie"}'},
                {"content": '{"score":97,"patch":{}}'},
            ]
        )
        with patch.object(b, "complete", calls), patch.object(b, "draw", AsyncMock()) as photo:
            await b.furry_command(cmd, bot)
            await b.furry_command(self.msg.model_copy(update={"text": "/фурри добавь худи"}), bot)
            photo.assert_not_awaited()
        self.assertEqual(calls.await_count, 4)
        first = calls.await_args_list[0].args[0][1]["content"]
        self.assertTrue(first[1]["image_url"]["url"].startswith("data:image/jpeg"))
        review = calls.await_args_list[1].args[0][1]["content"]
        self.assertEqual(len(review), 4)
        self.assertEqual(review[2], first[1])
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual(self.send.await_args.args[0].filename, "chibi.png")
        plan = b.last_art[b.art_key(cmd, "furry")]
        self.assertEqual((plan["pose"], plan["outfit"]), ("wave", "hoodie"))
        self.assertIsNone(self.send.await_args.kwargs["caption"])
        self.assertIn("draw_furry", b.TOOL_NAMES)
        with self.assertRaises(ApiError):
            await b.send_furry(
                self.msg.model_copy(update={"message_thread_id": 6}), "добавь шарф", [], ".", edit=True
            )

    async def test_tool_and_routing(self):
        b = self.bot
        with (
            patch.object(b, "draw_furry", AsyncMock()) as automatic,
            patch.object(b, "quick_send", AsyncMock()) as quick,
        ):
            await b.handle(self.msg, "нарисуй фурри котика", None)
            await b.handle(self.msg, "нарисуй фурри котика", None, force_photo=True)
            await b.handle(self.msg, "сделай 3д видео про фурри", None)
            self.assertEqual(automatic.await_count, 1)
            self.assertEqual(quick.await_count, 2)
            self.assertTrue(quick.await_args_list[0].kwargs["force_photo"])
        with patch.object(b, "send_furry", AsyncMock()) as send, tempfile.TemporaryDirectory() as tmp:
            await b.run_tool("draw_furry", {"edit": True}, "добавь бантик", self.msg, [], tmp)
            send.assert_awaited_once_with(self.msg, "добавь бантик", [], tmp, edit=True)
