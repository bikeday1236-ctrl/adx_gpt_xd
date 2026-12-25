import os
import sqlite3
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch


class GroupMemory(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, {"STUDIO_DB": ":memory:", "HISTORY_DB": ":memory:"}):
            import bot
        self.b = bot
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        for table in ("stats", "log", "roster", "topic_notes", "full_history"):
            db.execute(
                bot.db.execute(
                    "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone()[0]
            )
        patcher = patch.object(bot, "db", db)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = db
        self.msg = NS(
            chat=NS(id=-10, type="supergroup"), from_user=NS(id=12), message_id=40000, reply_to_message=None
        )

    async def test_archive(self):
        now = time.time()
        self.db.executemany(
            "INSERT INTO log(chat,topic,ts,uid,name,text,msg_id) VALUES(-10,0,?,1,'Bob (@bob)',?,?)",
            ((now - 22000 + i, "Ёлка" if i == 1 else f"строка{i}", i) for i in range(1, 20005)),
        )
        self.db.execute(
            "INSERT INTO log(chat,topic,ts,uid,name,text,msg_id) VALUES(-10,3,?,1,'Bob','секрет',30001)", (now,)
        )
        self.assertEqual(self.b.history((-10, 0), -1, 0, now, 1, ["елка"])[0][1], 1)
        self.assertEqual(
            self.b.history((-10, 0), -1, 0, now, 1, ["строка"], "bob", offset=10, search=True)[0][1], 19994
        )
        model = AsyncMock(return_value="сводка")
        with patch.object(self.b, "ask", model):
            text = await self.b.chat_report(self.msg, "перескажи весь чат")
        self.assertIn("20004 из 20004", text)
        blocks = [c.args[0] for c in model.await_args_list]
        self.assertIn("Ёлка", blocks[0])
        self.assertIn("строка20004", blocks[-1])
        self.assertNotIn("секрет", "".join(blocks))
        self.assertIn("сводка", blocks[-1])
        self.assertEqual("".join(blocks).count("строка"), 20003)

    async def test_partial(self):
        self.db.executemany(
            "INSERT INTO log(chat,topic,ts,uid,name,text,msg_id) VALUES(-10,0,?,1,'Bob',?,?)",
            ((time.time(), "a" * 4000, i) for i in range(20)),
        )
        with patch.object(self.b, "ask", AsyncMock(side_effect=["сводка", self.b.ApiError("недоступно")])):
            result = await self.b.chat_report(self.msg, "что обсуждали")
        self.assertIn("Неполный разбор", result)
        self.assertIn("сводка", result)

    async def test_members(self):
        self.assertIn("chat_member", self.b.dp.resolve_used_update_types())
        for q in ("чекни всех участников группы", "сколько участников в группе", "кто в чате?"):
            self.assertEqual(await self.b.request_kind(q), "members")

        def member(uid, status="member"):
            return NS(user=NS(id=uid, is_bot=False, full_name=f"User{uid}", username=None), status=status)

        bot = NS(
            get_chat=AsyncMock(return_value=NS(has_hidden_members=False)),
            get_chat_member_count=AsyncMock(return_value=68),
            get_chat_administrators=AsyncMock(return_value=[member(1, "administrator")]),
            get_chat_member=AsyncMock(
                side_effect=lambda chat, uid: member(uid, "left" if uid == 3 else "member")
            ),
        )
        for uid in range(2, 14):
            await self.b.membership_change(NS(chat=self.msg.chat, new_chat_member=member(uid)))
        await self.b.membership_change(NS(chat=self.msg.chat, new_chat_member=member(2, "left")))
        text = await self.b.member_report(self.msg, bot)
        self.assertIn("68", text)
        self.assertNotIn("User2", text)
        self.assertNotIn("User3", text)
        self.assertIn("User4", text)
        self.assertIn("/members 2", text)
        self.assertIn("User13", await self.b.member_report(self.msg, bot, 2))
        bot.get_chat.return_value.has_hidden_members = True
        self.assertNotIn("User", await self.b.member_report(self.msg, bot))

    async def test_admin_retention(self):
        self.msg.sender_chat = None
        self.msg.reply = AsyncMock()
        self.msg.text = "/history all"
        api = NS(get_chat_member=AsyncMock(return_value=NS(status="member")))
        with patch.object(self.b, "archive_chats", set()):
            await self.b.history_settings(self.msg, api)
            self.assertNotIn(-10, self.b.archive_chats)
            api.get_chat_member.return_value.status = "administrator"
            await self.b.history_settings(self.msg, api)
            self.assertEqual(self.b.history_start(-10), 0)
            self.assertGreater(self.b.history_start(-11), 0)
            self.db.execute(
                "INSERT INTO log(chat,topic,ts,uid,name,text,msg_id) VALUES(-10,0,?,1,'Bob','old',222)",
                (time.time() - 864000,),
            )
            self.assertEqual(len(self.b.history((-10, 0), -1, 0, time.time(), 1)), 1)
            self.msg.text = "/history 7"
            await self.b.history_settings(self.msg, api)
            self.assertEqual(self.db.execute("SELECT count(*) FROM log").fetchone()[0], 0)
