import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import DeleteMessage, GetChatMember, GetMe, SendMessage, SendPhoto, SendVideo
from aiogram.types import Message, Update


class SayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, {"STUDIO_DB": ":memory:", "HISTORY_DB": ":memory:"}):
            import bot
        self.app = bot
        self.calls = []

    async def run_cmd(
        self,
        text="/sayA Привет",
        role="administrator",
        name="alice",
        reply=False,
        fail=False,
        chat="supergroup",
        anonymous=False,
        media=None,
    ):
        self.calls.clear()
        data = dict(
            message_id=7,
            date=1700000000,
            chat=dict(id=-10, type=chat, is_forum=True),
            message_thread_id=3,
            is_topic_message=True,
            from_user=dict(id=5, first_name="A", username=name, is_bot=False),
            text=text,
        )
        if reply:
            data["reply_to_message"] = dict(data, message_id=6, text="hello")
        if media:
            data["caption"] = data.pop("text")
            data["has_media_spoiler"] = True
            file = dict(file_id="original", file_unique_id="unique", width=600, height=400)
            data[media] = [dict(file, file_id="small"), file] if media == "photo" else dict(file, duration=5)
        if anonymous:
            data["sender_chat"] = data["chat"]
        msg = Message.model_validate(data)
        self.assertFalse(self.app.record_message(msg))

        async def send(bot, method, **kwargs):
            self.calls.append(method)
            if isinstance(method, GetChatMember):
                return NS(status=role)
            if isinstance(method, GetMe):
                return NS(username="testbot", active_usernames=None)
            if isinstance(method, DeleteMessage) and fail:
                raise TelegramBadRequest(method=method, message="no permission")
            return True

        async with Bot("123456:mock") as client:
            with patch.object(client.session, "make_request", send):
                await self.app.dp.feed_update(client, Update(update_id=1, message=msg))

    async def test_admin_in_topic(self):
        await self.run_cmd("/sayA <b>Привет</b>\nвсем")
        self.assertEqual(list(map(type, self.calls)), [GetChatMember, DeleteMessage, SendMessage])
        self.assertEqual(self.calls[1].message_id, 7)
        sent = self.calls[-1]
        self.assertEqual(sent.text, "<b>Привет</b>\nвсем")
        self.assertIsNone(sent.parse_mode)
        self.assertIsNone(sent.reply_parameters)
        self.assertEqual(sent.message_thread_id, 3)

    async def test_ax1zr_reply(self):
        await self.run_cmd("/saya@testbot ответ", role="member", name="Ax1zr", reply=True)
        self.assertEqual(list(map(type, self.calls)), [GetMe, DeleteMessage, SendMessage])
        self.assertEqual(self.calls[-1].reply_parameters.message_id, 6)
        self.assertFalse(self.calls[-1].reply_parameters.allow_sending_without_reply)

    async def test_denied(self):
        for options in (
            dict(role="member"),
            dict(chat="private"),
            dict(anonymous=True),
            dict(text="/sayA@other test"),
            dict(name="Ax1zr_", role="member"),
        ):
            await self.run_cmd(**options)
            self.assertFalse(any(isinstance(c, (DeleteMessage, SendMessage)) for c in self.calls))

    async def test_delete_failure_and_empty(self):
        await self.run_cmd(role="creator", fail=True)
        self.assertIn("удалить", self.calls[-1].text)
        self.assertEqual(sum(isinstance(c, SendMessage) for c in self.calls), 1)
        await self.run_cmd("/sayA")
        self.assertIn("Напиши", self.calls[-1].text)

    async def test_media_caption_and_reply(self):
        for media, method, cmd in (("photo", SendPhoto, "/сауа"), ("video", SendVideo, "/sayA")):
            await self.run_cmd(cmd + " Привет!\nВторая строка", media=media, reply=True)
            self.assertEqual(list(map(type, self.calls)), [GetChatMember, DeleteMessage, method])
            sent = self.calls[-1]
            self.assertEqual(getattr(sent, media), "original")
            self.assertEqual(sent.caption, "Привет!\nВторая строка")
            self.assertTrue(sent.has_spoiler)
            self.assertEqual(sent.message_thread_id, 3)
            self.assertEqual(sent.reply_parameters.message_id, 6)

    async def test_media_no_caption_and_permissions(self):
        await self.run_cmd("/сауа", media="video", name="Ax1zr", role="member")
        self.assertEqual(list(map(type, self.calls)), [DeleteMessage, SendVideo])
        self.assertIsNone(self.calls[-1].caption)
        await self.run_cmd("/сауа текст", media="photo", role="member")
        self.assertEqual(list(map(type, self.calls)), [GetChatMember])
        await self.run_cmd(media="video", fail=True)
        self.assertEqual(list(map(type, self.calls)), [GetChatMember, DeleteMessage, SendMessage])
