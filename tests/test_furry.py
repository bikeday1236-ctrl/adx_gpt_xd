import io
import json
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


SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000"><circle cx="500" cy="500" r="330" fill="#AA8855"/></svg>'
REVISED = SVG.replace("#AA8855", "#5588AA")
OK = '{"action_ok":true,"issue":""}'


class FreshDrawing(unittest.IsolatedAsyncioTestCase):
    async def test_default_draws_from_scratch_and_stops_on_success(self):
        refs = ["one", "two", "three", "four", "five"]
        data = {"samples": [{"line": name, "pose": "wave"} for name in refs[:4]], "identity": "cat"}
        model = AsyncMock(
            side_effect=[json.dumps(data), SVG, '{"action_ok":true,"score":12,"patch":{"pose":"wave"}}']
        )
        goal = "свободно лиса с зонтиком"
        _, plan, checked = await furry.illustrate(goal, refs, SimpleNamespace(), model)
        self.assertTrue(checked)
        self.assertEqual(plan["pose"], "free")
        extract, draw, review = model.await_args_list
        self.assertCountEqual(extract.kwargs["images"], refs[:4])
        self.assertEqual(draw.args[0], furry.DRAW)
        self.assertNotIn("images", draw.kwargs)
        brief = json.loads(draw.args[1])
        self.assertCountEqual(brief["style"]["techniques"], [{"line": n} for n in refs[:4]])
        self.assertNotIn("identity", brief["style"])
        self.assertEqual(review.args[0], furry.CHECK_DRAWING)
        self.assertEqual(json.loads(review.args[1]), {"request": goal})
        self.assertEqual(len(review.kwargs["images"]), 1)

    async def test_free_gesture_repaired_then_checked(self):
        bad = '{"action_ok":false,"issue":"лапка не касается головы"}'
        model = AsyncMock(side_effect=[SVG, bad, REVISED, OK])
        _, plan, checked = await furry.illustrate("свободно лапкой чешет головну", [], SimpleNamespace(), model)
        self.assertTrue(checked)
        self.assertEqual(plan["svg"], REVISED)
        draw, first, fix, second = model.await_args_list
        self.assertIn("касается", json.loads(draw.args[1])["contact"])
        self.assertEqual(fix.kwargs["previous"], SVG)
        self.assertIn("лапка не касается", fix.kwargs["feedback"])
        self.assertNotEqual(first.kwargs["images"], second.kwargs["images"])
        with self.assertRaisesRegex(ApiError, "действие"):
            await furry.illustrate(
                "свободно бежит", [], SimpleNamespace(), AsyncMock(side_effect=[SVG, bad, REVISED, bad])
            )

    async def test_unchanged_edit_is_retried_without_new_composition(self):
        model = AsyncMock(side_effect=[SVG, REVISED, OK])
        previous = {"svg": SVG, "pose": "free", "direction": 3}
        _, plan, checked = await furry.illustrate("добавь шарф", [], SimpleNamespace(), model, previous)
        self.assertTrue(checked)
        self.assertEqual(plan["svg"], REVISED)
        self.assertEqual(plan["direction"], 3)
        self.assertIn("остался прежним", model.await_args_list[1].kwargs["feedback"])

    async def test_free_sticker_options(self):
        raw = SVG.replace("<svg ", '<svg data-background="#112233" data-sticker="false" ')
        with Image.open(io.BytesIO(chibi.render_free(raw, {"pose": "free"}, 320))) as im:
            self.assertEqual(im.getpixel((0, 0)), (17, 34, 51, 255))
            self.assertNotIn((255, 255, 255, 255), [im.getpixel((x, 160)) for x in range(320)])


class Review(unittest.IsolatedAsyncioTestCase):
    async def test_compare_every_pass_and_rollback(self):
        model = AsyncMock(
            side_effect=[
                '{"samples":[{"line":"fine","pose":"wave"},{"shapes":"round"}],"identity":"copy me"}',
                '{"pose":"sit"}',
                '{"action_ok":true,"score":68,"issue":"scarf missing","patch":{"outfit":"scarf"}}',
                '{"action_ok":true,"score":92,"patch":{"pose":"paws"}}',
                '{"action_ok":true,"score":74,"patch":{"outfit":"none"}}',
            ]
        )
        refs = ["sample1", "sample2"]
        png, plan, reviewed = await furry.illustrate(
            "по шаблону серый кот в шарфе", refs, SimpleNamespace(), model, revisions=2
        )
        self.assertTrue(reviewed)
        self.assertEqual((plan["pose"], plan["outfit"]), ("sit", "scarf"))
        self.assertEqual(png, chibi.render(plan))
        self.assertCountEqual(model.await_args_list[0].kwargs["images"], refs)
        self.assertNotIn("images", model.await_args_list[1].kwargs)
        self.assertNotIn("copy me", model.await_args_list[1].args[1])
        self.assertNotIn("wave", model.await_args_list[1].args[1])
        self.assertIn("fine", model.await_args_list[1].args[1])
        actual = []
        for call in model.await_args_list[2:]:
            images = call.kwargs["images"]
            self.assertEqual(len(images), 1)
            actual.append(images[-1])
        self.assertEqual(len(set(actual)), 3)
        self.assertEqual(actual[1], furry.preview(png))
        self.assertEqual(model.await_count, 5)

    async def test_failed_or_invalid_review(self):
        model = AsyncMock(side_effect=['{"pose":"stand"}', ApiError("vision not available", 400)])
        png, _, checked = await furry.illustrate("по шаблону кот", [], SimpleNamespace(), model)
        self.assertFalse(checked)
        self.assertTrue(png.startswith(b"\x89PNG"))
        model = AsyncMock(
            side_effect=['{"pose":"sit"}', '{"action_ok":true,"score":80,"patch":{"tilt":360}}']
        )
        _, plan, checked = await furry.illustrate("по шаблону сидит", [], SimpleNamespace(), model)
        self.assertTrue(checked)
        self.assertEqual(plan["tilt"], 0)

    async def test_edit_previous_and_stop(self):
        model = AsyncMock(
            side_effect=['{"eyes":"bad"}', '{"outfit":"bell"}', '{"action_ok":true,"score":97,"patch":{}}']
        )
        old = chibi.update(chibi.DEFAULT, {"species": "fox", "fur": "#DF9388"})
        _, changed, checked = await furry.illustrate("добавь колокольчик", [], SimpleNamespace(), model, old)
        self.assertTrue(checked)
        self.assertEqual(model.await_count, 3)
        self.assertEqual(changed, {**old, "outfit": "bell"})
        self.assertEqual(old["outfit"], "none")

    async def test_scratch_beats_substituted_wave_and_uses_tilt(self):
        model = AsyncMock(
            side_effect=[
                '{"species":"catbunny","outfit":"hoodie","pose":"wave"}',
                '{"action_ok":true,"score":86,"patch":{"pose":"wave","tilt":15}}',
                '{"action_ok":true,"score":96,"patch":{}}',
            ]
        )
        png, plan, checked = await furry.illustrate(
            "по шаблону котокроль лапкой чешет головну", [], SimpleNamespace(), model
        )
        self.assertTrue(checked)
        self.assertEqual(plan["arms"], {"right": {"hand": "scratch", "target": "head"}})
        self.assertEqual(plan["pose"], "stand")
        self.assertEqual(plan["tilt"], 15)
        self.assertEqual(model.await_args.kwargs["images"], [furry.preview(png)])
        self.assertNotEqual(png, chibi.render({"species": "catbunny", "outfit": "hoodie", "pose": "wave"}))
        _, _, tip = chibi.joint_points(plan, "right")
        self.assertAlmostEqual(tip[0], 191.772, delta=1)
        self.assertAlmostEqual(tip[1], 207.947, delta=1)
        self.assertNotEqual(tip, chibi.joint_points({**plan, "tilt": 0}, "right")[2])

    async def test_action_rejected_even_with_high_score(self):
        model = AsyncMock(
            side_effect=[
                '{"pose":"stand"}',
                '{"action_ok":false,"score":99,"patch":{"arms":{"left":{"target":"eye"}}}}',
                '{"action_ok":true,"score":80,"patch":{}}',
            ]
        )
        _, plan, checked = await furry.illustrate("по шаблону трёт глаз", [], SimpleNamespace(), model)
        self.assertTrue(checked)
        self.assertIn("left", plan["arms"])
        model = AsyncMock(side_effect=['{"pose":"sit"}', '{"action_ok":false,"score":99,"patch":{}}'])
        _, plan, checked = await furry.illustrate("прыгает", [], SimpleNamespace(), model, revisions=0)
        self.assertEqual((plan["pose"], checked), ("sit", False))

    async def test_off_menu_action_can_draw_arbitrary_geometry(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000"><path fill="#127fed" d="M100 300 L900 400 L500 900 Z"/></svg>'
        model = AsyncMock(side_effect=[svg, '{"action_ok":true,"score":91,"patch":{}}'])
        png, plan, checked = await furry.illustrate(
            "свободно летит на дельтаплане", [], SimpleNamespace(), model
        )
        self.assertEqual(plan["pose"], "free")
        self.assertTrue(checked)
        self.assertEqual(model.await_args_list[0].args[0], furry.DRAW)
        with Image.open(io.BytesIO(png)) as im:
            self.assertEqual(im.getpixel((768, 768)), (18, 127, 237, 255))
        with self.assertRaises(ValueError):
            chibi.render_free(svg.replace("<path", "<script"), plan)

    def test_scratch_does_not_force_a_front_view(self):
        goal = "кот в профиль идёт и чешет голову"
        self.assertIsNone(furry.pose_plan(chibi.DEFAULT, {"pose": "free"}, goal))

    def test_contact_and_explicit_wave(self):
        old = chibi.update(chibi.DEFAULT, {"pose": "wave", "outfit": "scarf"})
        goal = "теперь правой лапкой почёсывает голову, не машет"
        plan = furry.pose_plan(old, {"pose": "wave"}, goal)
        self.assertEqual(plan["outfit"], "scarf")
        self.assertIn("left", plan["arms"])
        wave = furry.pose_plan(plan, {"pose": "wave"}, "теперь машет")
        self.assertEqual(wave["arms"], {})
        self.assertEqual(wave["pose"], "wave")
        self.assertIsNone(furry.scratch_side("не чешет голову, а машет"))
        for bad in ({"target": [0, float("nan")]}, {"target": "no"}, {"target": "head", "elbow": [1, 9999]}):
            with self.assertRaises(ValueError):
                chibi.update(chibi.DEFAULT, {"arms": {"left": bad}})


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
        ref = self.msg.model_copy(
            update={"photo": [SimpleNamespace(file_id="user-photo", file_size=len(img))]}
        )
        cmd = self.msg.model_copy(update={"text": "/фури по шаблону кот по фото", "reply_to_message": ref})
        calls = AsyncMock(
            side_effect=[
                {"content": '{"line":"thin","identity":"gray kitten"}'},
                {"content": '{"pose":"sit"}'},
                {"content": '{"action_ok":true,"score":98,"patch":{}}'},
                {"content": '{"outfit":"hoodie"}'},
                {"content": '{"action_ok":true,"score":97,"patch":{}}'},
            ]
        )
        with patch.object(b, "complete", calls), patch.object(b, "draw", AsyncMock()) as photo:
            await b.furry_command(cmd, bot)
            await b.furry_command(self.msg.model_copy(update={"text": "/фурри добавь худи"}), bot)
            photo.assert_not_awaited()
        self.assertEqual(calls.await_count, 5)
        first = calls.await_args_list[0].args[0][1]["content"]
        self.assertTrue(first[1]["image_url"]["url"].startswith("data:image/jpeg"))
        design = calls.await_args_list[1].args[0][1]["content"]
        self.assertIn("gray kitten", design)
        review = calls.await_args_list[2].args[0][1]["content"]
        self.assertEqual(len(review), 2)
        self.assertNotEqual(review[1], first[1])
        self.assertEqual(self.send.await_count, 2)
        self.assertEqual(self.send.await_args.args[0].filename, "chibi.png")
        plan = b.last_art[b.art_key(cmd, "furry")]
        self.assertEqual((plan["pose"], plan["outfit"]), ("sit", "hoodie"))
        self.assertIsNone(self.send.await_args.kwargs["caption"])
        self.assertIn("draw_furry", b.TOOL_NAMES)
        with self.assertRaises(ApiError):
            await b.send_furry(
                self.msg.model_copy(update={"message_thread_id": 6}), "добавь шарф", [], ".", edit=True
            )

    async def test_fresh_composition_then_edit(self):
        b = self.bot
        bot = AsyncMock()
        cmd = self.msg.model_copy(update={"text": "/фури свободно котик в лесу"})
        calls = AsyncMock(side_effect=[{"content": piece} for piece in (SVG, OK, REVISED, OK, SVG, OK)])
        with patch.object(b, "complete", calls):
            await b.furry_command(cmd, bot)
            await b.furry_command(cmd, bot)
            await b.furry_command(self.msg.model_copy(update={"text": "/фури добавь шарф"}), bot)
        draws = [c.args[0] for c in calls.await_args_list[::2]]
        first, second, edit = [json.loads(messages[1]["content"]) for messages in draws]
        self.assertNotEqual(first["direction"], second["direction"])
        self.assertNotIn("direction", edit)
        self.assertEqual(len(draws[1]), 2)
        self.assertEqual(draws[2][2]["content"], REVISED)
        self.assertEqual(self.send.await_count, 3)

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