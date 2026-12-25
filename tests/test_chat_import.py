import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ijson
from aiogram.types import Message

from chat_import import ImportIssue, import_group


class ImportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.b = bot
        self.chat = -1000000000123
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "result.json"
        self.db = sqlite3.connect(Path(temp.name) / "test.db")
        self.addCleanup(self.db.close)
        for name in ("log", "stats", "forgotten", "full_history", "topic_notes"):
            self.db.execute(
                bot.db.execute(
                    "select sql from sqlite_master where type='table' and name=?", (name,)
                ).fetchone()[0]
            )
        self.db.execute("insert into full_history values(?)", (self.chat,))
        self.db.commit()
        self.ts = int(time.time()) - 500
        self.entry = {
            "type": "message",
            "id": 9,
            "from_id": "user55",
            "from": "Bob",
            "date_unixtime": str(self.ts),
            "text": ["Hello ", {"type": "bold", "text": "world"}],
        }

    async def load(self, rows, group=123):
        if rows is not None:
            self.path.write_text(json.dumps({"messages": rows, "type": "private_supergroup", "id": group}))
        return await import_group(self.db, self.chat, True, True, 99, 400, SimpleNamespace(), self.path)

    async def test_merge_live_and_export(self):
        rows = [
            {"id": 8, "type": "service", "action": "topic_create"},
            dict(self.entry, reply_to_message_id=8),
            dict(self.entry, id=10, reply_to_message_id=9),
            dict(self.entry, id=11, from_id="user99"),
            dict(self.entry, id=12, reply_to_message_id=11111),
        ]
        self.assertEqual((await self.load(rows))["added"], 2)
        self.assertEqual((await self.load(rows))["duplicates"], 2)
        self.assertEqual(
            self.db.execute("select topic,text,parent from log where msg_id=10").fetchone(),
            (8, "Hello world", 9),
        )
        with patch.object(self.b, "db", self.db), patch.object(self.b, "archive_chats", {self.chat}):
            msg = Message.model_validate(
                dict(
                    message_id=13,
                    date=self.ts + 1,
                    chat=dict(id=self.chat, type="supergroup"),
                    from_user=dict(id=55, is_bot=False, first_name="Bob"),
                    text="new",
                    message_thread_id=8,
                    is_topic_message=True,
                )
            )
            self.assertTrue(self.b.record_message(msg))
            self.assertFalse(self.b.record_message(msg))
            self.assertIn(
                "Hello world", await self.b.archive_read(self.chat, self.b.memory_block, msg, "hello")
            )
        self.assertEqual(self.db.execute("select count(*) from stats").fetchone()[0], 3)
        self.assertEqual(self.db.execute("select count(*) from log").fetchone()[0], 3)

    async def test_invalid(self):
        with self.assertRaises(ImportIssue):
            await self.load([self.entry], 124)
        self.path.write_text(self.path.read_text()[:-1])
        with self.assertRaises(ijson.JSONError):
            await self.load(None)
        self.assertFalse(self.db.execute("select * from log").fetchall())

    async def test_forgotten_and_retention(self):
        self.db.execute("insert into forgotten values(?,?,?)", (self.chat, 55, self.ts))
        self.assertEqual((await self.load([self.entry]))["added"], 0)
        self.db.execute("delete from full_history")
        with self.assertRaises(ImportIssue):
            await self.load([self.entry])
