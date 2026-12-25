import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.types import Message


class Models(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.b = bot
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "history.db"
        conn = sqlite3.connect(self.path)
        conn.execute(bot.db.execute("SELECT sql FROM sqlite_master WHERE name='reply_models'").fetchone()[0])
        self.addCleanup(conn.close)
        self.enterContext(patch.object(bot, "db", conn))

    async def test_menu(self):
        b = self.b
        text, kb = b.model_menu(-1)
        self.assertIn(b.MODEL, text)
        ids = [item.callback_data for row in kb.inline_keyboard for item in row]
        self.assertTrue(all(len(v.encode()) <= 64 for v in ids))
        self.assertEqual(len(ids), 18)
        self.assertIn("adxmodel:default", ids)
        self.assertNotIn("adxmodel:gpt-image-2.5-sunburst", ids)
        with self.assertRaises(ValueError):
            b.set_reply_model(-1, "unknown")
        for key in b.REPLY_MODELS:
            b.set_reply_model(-1, key)
            self.assertEqual(b.reply_model(-1), key)
            self.assertIsNone(b.reply_model(-2))
        other = sqlite3.connect(self.path)
        try:
            with patch.object(b, "db", other):
                self.assertEqual(b.reply_model(-1), key)
                b.set_reply_model(-1, "default")
        finally:
            other.close()
        self.assertIsNone(b.reply_model(-1))

    async def test_access_and_reset(self):
        b = self.b
        user = dict(id=7, first_name="user", is_bot=False)
        msg = Message.model_validate(
            dict(
                message_id=123,
                date=1711200100,
                chat=dict(id=-1, type="group"),
                from_user=user,
                text="/adx_model gpt-6.3-astra",
            )
        )
        api = NS(get_chat_member=AsyncMock(return_value=NS(status="member")))
        cb = NS(message=msg, from_user=msg.from_user, data="adxmodel:claude-opus-5-6", answer=AsyncMock())
        with (
            patch.object(Message, "reply", AsyncMock()),
            patch.object(Message, "edit_text", AsyncMock()) as edit,
        ):
            await b.choose_model(msg, api)
            self.assertIsNone(b.reply_model(-1))
            api.get_chat_member.reset_mock()
            special = msg.from_user.model_copy(update={"username": "Ax1zr"})
            await b.choose_model(msg.model_copy(update={"from_user": special}), api)
            self.assertEqual(b.reply_model(-1), "gpt-6.3-astra")
            cb.from_user = special.model_copy(update={"username": "AX1ZR"})
            await b.model_button(cb, api)
            self.assertEqual(b.reply_model(-1), "claude-opus-5-6")
            api.get_chat_member.assert_not_awaited()
            cb.from_user = msg.from_user
            edit.reset_mock()
            api.get_chat_member.return_value.status = "administrator"
            await b.choose_model(msg, api)
            self.assertEqual(b.reply_model(-1), "gpt-6.3-astra")
            await b.model_button(cb, api)
            edit.assert_awaited_once()
            self.assertEqual(b.reply_model(-1), "claude-opus-5-6")
            cb.data = "adxmodel:default"
            api.get_chat_member.return_value.status = "member"
            await b.model_button(cb, api)
            self.assertEqual(b.reply_model(-1), "claude-opus-5-6")
            api.get_chat_member.return_value.status = "creator"
            await b.choose_model(msg.model_copy(update={"text": "/adx_model default"}), api)
            self.assertIsNone(b.reply_model(-1))
            self.assertTrue(await b.may_change_model(NS(id=7, type="private"), msg.from_user, api))

    async def test_api_model(self):
        b = self.b
        with (
            patch.object(b, "PROVIDERS", [("test", "test", "host-model")]),
            patch.object(b, "DEEP_MODEL", "deep"),
            patch.object(b, "VISION_MODEL", "vision"),
            patch.object(b, "ART_MODEL", "art"),
            patch.object(b.aiohttp, "ClientSession") as session,
            patch.object(b, "read_reply", AsyncMock(return_value={"content": "ok"})),
        ):
            post = session.return_value.__aenter__.return_value.post = MagicMock()
            post.return_value.__aenter__.return_value.status = 200
            await b.ask("test", selected="kimi-k3.1-pro", deep=True)
            self.assertEqual(post.call_args.kwargs["json"]["model"], "kimi-k3.1-pro")
            await b.ask("test")
            self.assertEqual(post.call_args.kwargs["json"]["model"], "host-model")
            await b.complete([{"content": []}], selected="kimi-k3.1-pro")
            self.assertEqual(post.call_args.kwargs["json"]["model"], "vision")
            await b.complete([], art=True, selected="kimi-k3.1-pro")
            self.assertEqual(post.call_args.kwargs["json"]["model"], "art")
