import os
import time
import unittest
from unittest.mock import AsyncMock, patch

from aiogram.types import Message


def call(name):
    return {"tool_calls": [{"function": {"name": name, "arguments": "{}"}}]}


class MediaContext(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.b = bot
        self.msg = Message.model_validate(
            dict(
                message_id=85,
                date=1711200100,
                chat=dict(id=-89756, type="group"),
                from_user=dict(id=456, is_bot=False, first_name="Test"),
            )
        )
        key = bot.user_key(self.msg)
        self.enterContext(patch.object(bot, "dialog", {key: [{"role": "user", "content": "old-dialog"}]}))
        self.enterContext(patch.object(bot, "recent_media", {}))
        self.api = self.enterContext(
            patch.object(bot, "complete", AsyncMock(return_value=call("draw_image")))
        )
        self.run = self.enterContext(patch.object(bot, "run_tools", AsyncMock()))
        self.archive = self.enterContext(patch.object(bot, "archive_read", AsyncMock(return_value="archive")))
        self.chain = self.enterContext(patch.object(bot, "reply_chain", return_value="reply-chain"))
        self.enterContext(patch.object(bot, "send", AsyncMock()))

    async def test_media_without_history(self):
        for prompt in ("нарисуй лису", "создай фото и видео", "сделай постер"):
            await self.b.agent(self.msg, prompt, None, ".", False)
            messages, _, tools = self.api.await_args.args
            self.assertEqual(len(messages), 2)
            self.assertEqual(messages[1]["content"], self.b.build(prompt, None))
            self.assertNotIn(self.b.MEDIA_TOOL, tools)
        self.archive.assert_not_called()
        self.chain.assert_not_called()

    async def test_edit_keeps_file_only(self):
        msg = self.msg.model_copy(
            update={"reply_to_message": self.msg.model_copy(update={"caption": "secret-caption"})}
        )
        with (
            patch.object(self.b, "media_of", return_value=[("video", 1)]),
            patch.object(self.b, "download", AsyncMock(return_value=[("video", "file", 1)])),
            patch.object(self.b, "supports_video", AsyncMock(return_value=False)),
            patch.object(
                self.b,
                "look",
                AsyncMock(return_value=([{"type": "image_url", "image_url": {"url": "frame"}}], "video")),
            ),
        ):
            await self.b.agent(msg, "смонтируй видео с титрами", None, ".", False)
        messages = self.api.await_args.args[0]
        self.assertEqual(len(messages), 2)
        self.assertIn("frame", str(messages))
        self.assertNotIn("secret-caption", str(messages))
        self.chain.assert_not_called()

    async def test_only_explicit_tool_once(self):
        self.api.side_effect = [call("media_context"), call("draw_image")]
        msg = self.msg.model_copy(
            update={"reply_to_message": self.msg.model_copy(update={"text": "blue owl" * 300})}
        )
        await self.b.agent(msg, "нарисуй по прошлому сообщению", None, ".", False)
        first, second = self.api.await_args_list
        self.assertIn(self.b.MEDIA_TOOL, first.args[2])
        self.assertNotIn("blue owl", str(first.args))
        self.assertNotIn(self.b.MEDIA_TOOL, second.args[2])
        self.assertIn("blue owl", str(second.args))
        self.assertNotIn("blue owl" * 120, str(second.args))
        self.assertNotIn("old-dialog", str(second.args))
        self.run.assert_awaited_once()
        self.chain.assert_not_called()

    async def test_scope_and_no_unrequested_reads(self):
        b = self.b
        with patch.object(b, "media_excerpt") as read:
            await b.agent(self.msg, "нарисуй по переписке", None, ".", False)
            read.assert_not_called()
        with b.db:
            for mid, topic in [(79, 0), (80, 0), (81, 0), (82, 0), (83, 1), (86, 0)]:
                b.db.execute(
                    "INSERT INTO log(chat,ts,uid,name,text,msg_id,topic) VALUES(?,?,?,?,?,?,?)",
                    (-89756, time.time(), 456, "a", str(mid), mid, topic),
                )
            self.assertEqual(b.media_excerpt(self.msg), "80\n81\n82")
            b.db.execute("DELETE FROM log WHERE chat=-89756")

    async def test_text_keeps_history(self):
        with patch.object(self.b, "request_kind", AsyncMock(return_value="normal")):
            await self.b.agent(self.msg, "объясни это", None, ".", False)
        messages = self.api.await_args.args[0]
        for text in ("old-dialog", "archive", "reply-chain"):
            self.assertIn(text, str(messages))
