import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage, SendVideo
from aiogram.types import FSInputFile

from editor.jobs import Job
from editor.telegram import FloodControl, clear_status, report_failure, start_status


class FloodTests(unittest.IsolatedAsyncioTestCase):
    async def test_upload_retry(self):
        async with Bot("123456:mock") as bot:
            guard = FloodControl()
            bot.session.middleware.register(guard)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "result.mp4"
                path.write_bytes(b"movie")
                method = SendVideo(chat_id=-42, video=FSInputFile(path))
                attempts = []

                async def send(client, request, **kwargs):
                    attempts.append(b"".join([part async for part in request.video.read(client)]))
                    if len(attempts) == 1:
                        raise TelegramRetryAfter(method=request, message="flood", retry_after=24)
                    return True

                async def advance(delay):
                    self.assertGreaterEqual(delay, 24)
                    guard.until.clear()

                with (
                    patch.object(bot.session, "make_request", send),
                    patch("asyncio.sleep", side_effect=advance),
                ):
                    self.assertTrue(await bot(method))
                self.assertEqual(attempts, [b"movie", b"movie"])

    async def test_pause_is_local_and_cancellable(self):
        guard = FloodControl()
        req = SendMessage(chat_id=-42, text="status")
        send = AsyncMock(side_effect=[TelegramRetryAfter(method=req, message="flood", retry_after=24), True])
        task = asyncio.create_task(guard(send, None, req))
        await asyncio.sleep(0)
        other = asyncio.create_task(guard(send, None, req))
        await asyncio.sleep(0)
        self.assertTrue(await guard(send, None, SendMessage(chat_id=-7, text="other")))
        self.assertEqual(send.await_count, 2)
        for t in (task, other):
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t

    async def test_status_refresh_and_finished_job_skip(self):
        guard = FloodControl()
        job = Job()
        message = AsyncMock()
        sent = []

        async def send(bot, request):
            sent.append(request.text)
            return AsyncMock(text=request.text)

        async def initial(text):
            return await guard(send, None, SendMessage(chat_id=-43, text=text))

        message.reply.side_effect = initial
        guard.defer(-43, 0.05)
        task = asyncio.create_task(start_status(message, job))
        await asyncio.sleep(0)
        job.status = "Рендер · 90%"
        status, updater = await task
        await clear_status(status, updater)
        self.assertEqual(sent, ["Рендер · 90%"])
        job.finished = True
        self.assertEqual(await start_status(message, job), (None, None))
        self.assertEqual(len(sent), 1)

    async def test_chat_flood_wait_is_fifo_after_cancellation(self):
        guard = FloodControl()
        delivered = []

        async def send(bot, request):
            delivered.append(request.text)

        def short_pause(chat, seconds):
            FloodControl.defer(guard, chat, 0.01)

        with patch.object(guard, "defer", short_pause):
            guard.defer(-5, 1)
            tasks = [
                asyncio.create_task(guard(send, None, SendMessage(chat_id=-5, text=text)))
                for text in ("a", "b", "c", "d")
            ]
            await asyncio.sleep(0)
            tasks[1].cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(delivered, ["a", "c", "d"])

    async def test_error_stays(self):
        status = AsyncMock()
        msg = AsyncMock()
        await report_failure(msg, status, None, "Ошибка рендера")
        status.edit_text.assert_awaited_once_with("Ошибка рендера")
        status.delete.assert_not_awaited()
        msg.reply.assert_not_awaited()
