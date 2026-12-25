import base64
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.types import Message

from editor.legacy import ApiError
from editor.media import ff
from editor.telegram import video_info


class MediaReply(unittest.IsolatedAsyncioTestCase):
    async def test_reply_recolor(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot

        def msg(**data):
            return Message.model_validate(
                dict(
                    message_id=45,
                    date=1711200100,
                    chat=dict(id=-1, type="group"),
                    from_user=dict(id=123, is_bot=False, first_name="Test"),
                    **data,
                )
            )

        source = msg(photo=[dict(file_id="original", file_unique_id="abc", width=100, height=100)])
        request = "злелай етого фури черным"
        message = msg(reply_to_message=source, text="/адхгпт " + request)
        result = b"\x89PNG\r\n\x1a\nmock"
        client = SimpleNamespace(
            download=AsyncMock(side_effect=lambda fid, destination: Path(destination).write_bytes(b"source"))
        )
        with (
            patch.object(bot, "TOOKEN_IMAGE_MODEL", "gpt-image-2.5-sunburst"),
            patch.object(bot, "PROVIDERS", [("tc_live_test", "url", "model")]),
            patch.object(bot.aiohttp, "ClientSession") as session,
            patch.object(Message, "reply", AsyncMock(return_value=AsyncMock())),
            patch.object(Message, "reply_photo", AsyncMock()) as send,
            patch.object(bot, "agent", AsyncMock()) as agent,
            patch.object(bot, "ask", AsyncMock(side_effect=ApiError("Пустой ответ"))) as planner,
        ):
            for other in ("сделай видео", "зделай едит с этого", "что здесь", "сделай задание"):
                self.assertIsNone(bot.photo_edit_source(message, other, False))
            post = session.return_value.__aenter__.return_value.post = MagicMock()
            response = post.return_value.__aenter__.return_value
            response.status = 200
            response.json = AsyncMock(return_value={"data": [{"b64_json": base64.b64encode(result).decode()}]})
            await bot.handle(message, request, client)
            agent.assert_awaited_once()
            agent.reset_mock()
            post.assert_not_called()
            await bot.photo(message.model_copy(update={"text": "/фото " + request}), client)
            agent.assert_not_called()
            send.assert_awaited_once()
            self.assertEqual(send.await_args.args[0].data, result)
            self.assertEqual(post.call_args.args[0], "https://tooken.club/v1/images/edits")
            form = post.call_args.kwargs["data"]()
            self.assertEqual(
                [part[0].headers["Content-Disposition"].split(chr(34))[1] for part in form._parts],
                ["model", "prompt", "quality", "image"],
            )
            self.assertEqual(form._parts[2][0]._value, b"high")
            self.assertIn(request, form._parts[1][0]._value.decode())

            planner.side_effect = None
            planner.return_value = '{"mode":"new","prompt":"Новый герой Дизель, выразительные глаза"}'
            await bot.handle(message, "нарисуй в таком стиле фури дизель", client, force_photo=True)
            agent.assert_not_called()
            self.assertEqual(post.call_args.args[0], "https://tooken.club/v1/images/edits")
            form = post.call_args.kwargs["data"]()
            prompt = form._parts[1][0]._value.decode()
            self.assertIn("Дизель", prompt)
            self.assertIn("только стилистику", prompt)
            self.assertEqual(client.download.call_count, 2)
            self.assertEqual(client.download.call_args.args[0], "original")
            await bot.handle(message, "нарисуй дизеля без референса", client, force_photo=True)
            self.assertEqual(post.call_args.args[0], "https://tooken.club/v1/images/generations")
            self.assertEqual(client.download.call_count, 2)
            self.assertIn("Дизель", post.call_args.kwargs["json"]["prompt"])
            await bot.handle(msg(text="нарисуй дизеля"), "нарисуй дизеля", client, force_photo=True)
            self.assertIn("Дизель", post.call_args.kwargs["json"]["prompt"])
            self.assertEqual(planner.await_count, 4)
            self.assertEqual(send.await_count, 4)

    async def test_command_only(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        m = SimpleNamespace(
            chat=SimpleNamespace(id=909),
            from_user=SimpleNamespace(id=909),
            reply_photo=AsyncMock(),
            reply=AsyncMock(),
            text="/фото   ",
        )
        with (
            patch.object(bot, "TOOKEN_IMAGE_MODEL", "gpt-image-2.5-sunburst"),
            patch.object(bot, "draw", AsyncMock(return_value=b"png")) as draw,
            patch.object(bot, "svg_draw", AsyncMock(return_value=(b"png", "<svg/>"))) as svg,
            patch.object(bot, "quick_render", AsyncMock(side_effect=ApiError("svg"))) as render,
            patch.object(bot, "handle", AsyncMock()) as handle,
        ):
            await bot.photo(m, None)
            handle.assert_not_awaited()
            self.assertIsNone(bot.PHOTO_CMD.match("/photo test"))
            job = SimpleNamespace(status="")
            with self.assertRaisesRegex(ApiError, "svg"):
                await bot.quick_send(m, "нарисуй кота", "png", ".", job)
            render.assert_awaited_once()
            await bot.run_tool("draw_image", {"method": "photo"}, "нарисуй кота", m, [], ".")
            svg.assert_awaited_once()
            draw.assert_not_awaited()
            await bot.quick_send(m, "кот", "png", ".", job, force_photo=True)
            draw.assert_awaited_once()

    async def test_recent_reference(self):
        import time

        import bot

        photo = Message.model_validate(
            dict(
                message_id=55,
                date=1711200100,
                chat=dict(id=-8, type="group"),
                from_user=dict(id=42, is_bot=False, first_name="Test"),
                photo=[dict(file_id="mine", file_unique_id="xyz", width=50, height=50)],
            )
        )
        msg = photo.model_copy(update={"photo": None, "message_id": 56})
        with (
            patch.object(bot, "TOOKEN_IMAGE_MODEL", "gpt-image-2.5-sunburst"),
            patch.object(bot, "recent_media", {bot.user_key(msg): [(time.time(), photo)]}),
        ):
            self.assertIsNone(bot.photo_edit_source(msg, "нарисуй кота", False))
            self.assertEqual(bot.photo_edit_source(msg, "нарисуй в таком стиле кота", True)[1].file_id, "mine")
            bot.recent_media[bot.user_key(msg)] = [(time.time() - 901, photo)]
            self.assertIsNone(bot.photo_edit_source(msg, "нарисуй в таком стиле кота", True))

    def test_mp4_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "clip.mp4")
            ff(
                "-f",
                "lavfi",
                "-i",
                "color=red:size=480x270:rate=10:duration=2",
                "-c:v",
                "libx264",
                "-movflags",
                "+faststart",
                path,
            )
            info = video_info(path)
            self.assertEqual((info["duration"], info["width"], info["height"]), (2, 480, 270))
            self.assertTrue(info["supports_streaming"])
            self.assertTrue(info["thumbnail"].data.startswith(b"\xff\xd8"))

    def test_invalid_video(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.mp4"
            path.write_bytes(b"missing frames")
            with self.assertRaises(ApiError):
                video_info(str(path))
