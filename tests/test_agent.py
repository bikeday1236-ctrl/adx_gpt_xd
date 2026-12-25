import asyncio
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from editor.director import Director
from editor.jobs import Job
from editor.legacy import ApiError
from editor.project import normalize
from editor.store import Store
from editor.telegram import clear_status, update_status


def fn(name, **args):
    return {"tool_calls": [{"function": dict(name=name, arguments=json.dumps(args))}]}


class Agent(unittest.IsolatedAsyncioTestCase):
    async def test_review_and_correction(self):
        old = normalize(dict(duration=0.5, layers=[dict(id="title", text="Тест", x=0.4)]))
        results = iter(
            [
                {"content": "битый JSON"},
                fn("apply", actions=[dict(op="update", id="missing", data={"x": 0.8})]),
                fn("apply", actions=[dict(op="update", id="title", data={"x": 1.3})]),
                fn("inspect_result", times=[0.1]),
                {"content": "Подпись снаружи"},
                fn("apply", actions=[dict(op="update", id="title", data={"x": 0.5})]),
                fn("export"),
                {"content": "Подпись в кадре"},
                fn("render_range", start=0, end=0.4),
                {"content": "Кадры читаются"},
                fn("export"),
            ]
        )
        seen = []

        async def api(messages, deep, tools):
            seen.append((str(messages), tools))
            return next(results)

        with tempfile.TemporaryDirectory() as folder:
            d = Director(Job(), [], folder, [], api, vision=True)
            plan = await d.plan("Подвинь подпись", old, "PRO")
            self.assertEqual(d.tests, 3)
            self.assertEqual(plan["layers"][0]["x"], 0.5)
            self.assertEqual(old["layers"][0]["x"], 0.4)
            self.assertTrue(any("Подпись снаружи" in text for text, _ in seen))
            self.assertTrue(any("data:image/jpeg;base64" in text for text, _ in seen))
            self.assertFalse(any(t["function"]["name"] == "track" for t in seen[0][1]))
            self.assertTrue((Path(folder) / "video.mp4").exists())

    async def test_limit_and_invalid(self):
        fake = AsyncMock(return_value={"content": "{}"})
        d = Director(Job(), [], ".", [], fake, budget=4)
        with self.assertRaises(ApiError):
            await d.plan("видео", None, "FAST")
        self.assertLessEqual(fake.await_count, 4)
        with self.assertRaises(ValueError):
            await d.plan('{"layers":[]}', None, "FAST")

    async def test_offline_json(self):
        fake = AsyncMock()
        d = Director(Job(), [], ".", [], fake)
        p = await d.plan('{"layers":[{"text":"Привет","id":"greeting"}]}', None, "NORMAL")
        p = await d.plan('{"actions":[{"op":"update","id":"greeting","data":{"x":0.8}}]}', p, "NORMAL")
        self.assertEqual(p["layers"][0]["x"], 0.8)
        self.assertFalse(fake.called)

    async def test_cancel(self):
        async def run():
            job = Job()
            asyncio.get_running_loop().call_later(0.15, job.stop)
            with tempfile.TemporaryDirectory() as folder:
                await job.run(
                    "render",
                    [],
                    folder,
                    meta=[],
                    plan={"duration": 12, "layers": [{"solid": "#DDAA22"}]},
                    options={},
                )

        with self.assertRaises(asyncio.CancelledError):
            await asyncio.create_task(run())


class Telegram(unittest.IsolatedAsyncioTestCase):
    async def test_live_progress(self):
        message = AsyncMock()
        job = Job()
        message.text = job.status
        seen = asyncio.Queue()
        message.edit_text.side_effect = seen.put
        updater = asyncio.create_task(update_status(message, job, interval=0.01))
        try:
            job.status = "Рисую сцену"
            self.assertEqual(await asyncio.wait_for(seen.get(), 1), job.status)
            for i in range(51):
                job.status = f"Рендер · {i}%"
            self.assertEqual(await asyncio.wait_for(seen.get(), 1), "Рендер · 50%")
            job.status = "Рендер · 50%"
            self.assertFalse(job.changed.is_set())
            job.status = "Отправляю файл"
        finally:
            await clear_status(message, updater)
        self.assertTrue(updater.done())
        self.assertEqual(message.edit_text.await_count, 2)
        message.delete.assert_awaited_once()

    async def test_dispatch(self):
        with patch.dict(os.environ, {"STUDIO_DB": ":memory:", "HISTORY_DB": ":memory:"}):
            import bot
        from aiogram import Bot
        from aiogram.methods import (
            AnswerCallbackQuery,
            EditMessageText,
            SendDocument,
            SendMessage,
            SendVideo,
        )
        from aiogram.types import CallbackQuery, Message, Update

        called = []

        def msg(text, author=211):
            return Message.model_validate(
                {
                    "message_id": 1,
                    "date": 1711200100,
                    "from": {"id": author, "is_bot": False, "first_name": "Тест"},
                    "chat": {"id": 211, "type": "private"},
                    "text": text,
                }
            )

        async def session(client, method, **kw):
            called.append(method)
            if isinstance(method, SendMessage):
                return msg(method.text).as_(client)
            return True

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(bot, "STORE", Store(Path(folder) / "db")),
            patch.object(bot, "PROJECTS", {}),
        ):
            client = Bot(f"{secrets.randbelow(10**8) + 1}:{secrets.token_urlsafe(28)}")
            try:
                with patch.object(
                    type(client.session), "__call__", lambda self, *args, **kwargs: session(*args, **kwargs)
                ):
                    for i, text in enumerate(
                        ["/studio", '/preview {"duration":0.4,"layers":[{"text":"Тест"}]}', "/plan"]
                    ):
                        await bot.dp.feed_update(client, Update(update_id=i, message=msg(text)))
                    self.assertTrue(any(isinstance(x, SendVideo) for x in called), str(called[-1]))
                    self.assertTrue(any(isinstance(x, SendDocument) for x in called))
                    status = [m for m in called if isinstance(m, SendMessage) and m.text == "В очереди"]
                    self.assertEqual(len(status), 1)
                    self.assertIsNone(status[0].reply_markup)
                    edits = [m for m in called if isinstance(m, EditMessageText)]
                    self.assertTrue(edits)
                    self.assertTrue(all(m.message_id == 1 and m.reply_markup is None for m in edits))
                    button = CallbackQuery(
                        id="c",
                        from_user=msg("x").from_user,
                        message=msg("test", 334),
                        chat_instance="topic",
                        data="es:211:quality FAST",
                    )
                    for action in ("stop", "progress"):
                        before = len(called)
                        stale = button.model_copy(update={"data": "es:211:" + action})
                        await bot.dp.feed_update(client, Update(update_id=4, callback_query=stale))
                        self.assertEqual(len(called), before + 1)
                        self.assertIsInstance(called[-1], AnswerCallbackQuery)
                    await bot.dp.feed_update(client, Update(update_id=5, callback_query=button))
                    self.assertEqual(bot.STORE.load((211, 211, 0))["mode"], "FAST")
                    await bot.dp.feed_update(
                        client,
                        Update(
                            update_id=6,
                            callback_query=button.model_copy(update={"data": "es:212:quality ULTRA"}),
                        ),
                    )
                    self.assertIsInstance(called[-1], AnswerCallbackQuery)
                    self.assertEqual(bot.STORE.load((211, 211, 0))["mode"], "FAST")
                    await bot.dp.feed_update(client, Update(update_id=7, message=msg("/clear")))
                    self.assertIsNone(bot.STORE.load((211, 211, 0)))
            finally:
                await client.session.close()
                bot.STORE.db.close()
