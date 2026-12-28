import asyncio
import os
import sqlite3
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.types import Message

from editor import provider, quotum
from editor.legacy import ApiError


class Quotum(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.b = bot
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE reply_models(chat INTEGER PRIMARY KEY, model TEXT NOT NULL)")
        self.catalog = quotum.Catalog(self.db)
        self.routes = [("qk_one", quotum.URL, "host"), ("qk_two", quotum.URL, "host")]
        self.cool = provider.KeyCooldowns()
        self.enterContext(
            patch.multiple(
                bot,
                PROVIDERS=self.routes,
                QUOTUM=True,
                QUOTUM_CATALOG=self.catalog,
                db=self.db,
                REPLY_MODELS=self.catalog.models,
                KEY_COOLDOWNS=self.cool,
                VISION_MODEL=None,
                ART_MODEL=None,
                DEEP_MODEL="deep",
            )
        )
        self.session = self.enterContext(
            patch.object(bot.aiohttp, "ClientSession")
        ).return_value.__aenter__.return_value
        self.post = self.session.post = MagicMock()

    def test_secrets(self):
        env = {
            "UNCENSOREDLABS_KEY_10": " qpayg_ten ",
            "UNCENSOREDLABS_KEY_2": "qk_two",
            "UNCENSOREDLABS_KEY_1": "qf_first",
            "UNCENSOREDLABS_KEY_4": "qk_two",
            "UNCENSOREDLABS_KEY_5": " ",
            "UNCENSOREDLABS_KEY_3": "tc_live_photo",
            "API_URL": quotum.TOOKEN,
            "API_URL_2": quotum.LEGACY,
            "MODEL_2": "other",
        }
        mode, model, routes, image = quotum.configure(env)
        self.assertTrue(mode)
        self.assertEqual(model, quotum.DEFAULT)
        self.assertEqual(routes, [(key, quotum.URL, model) for key in ("qf_first", "qk_two", "qpayg_ten")])
        self.assertEqual(image, "tc_live_photo")
        self.assertTrue(
            quotum.configure({"API_URL": "https://api.quotum.org/v1/", "UNCENSOREDLABS_KEY_2": "opaque"})[0]
        )
        self.assertFalse(quotum.configure({"UNCENSOREDLABS_KEY_1": "tc_live_old"})[0])

    async def test_catalog_cache_and_buttons(self):
        get = self.session.get = MagicMock()
        resp = get.return_value.__aenter__.return_value
        resp.raise_for_status = MagicMock()
        long = "z" * 90
        rows = [{"id": f"a-{i}", "name": f"Model {i}"} for i in range(10)]
        rows.extend(
            [
                {"id": long, "type": "text", "display_name": "Zed"},
                {"id": "bad", "available": False},
                {"id": "image", "type": "image"},
            ]
        )
        resp.json = AsyncMock(return_value={"data": rows})
        msg = Message.model_validate(
            dict(
                message_id=55,
                date=1711200100,
                chat=dict(id=-1, type="group"),
                from_user=dict(id=7, username="Ax1zr", first_name="t", is_bot=False),
                text="/adx_model",
            )
        )
        cb = NS(message=msg, from_user=msg.from_user, data="adxmodel:page:1", answer=AsyncMock())
        with (
            patch.object(Message, "reply", AsyncMock()) as send,
            patch.object(Message, "edit_text", AsyncMock()) as edit,
        ):
            await asyncio.gather(self.b.choose_model(msg, None), self.b.choose_model(msg, None))
            get.assert_called_once_with(quotum.CATALOG_URL)
            self.assertIn("стр. 1/2", send.await_args.args[0])
            await self.b.model_button(cb, None)
            self.assertIsNone(self.b.reply_model(-1))
            keyboard = edit.await_args.kwargs["reply_markup"]
            button = keyboard.inline_keyboard[1][0]
            self.assertEqual(button.text, "Zed")
            self.assertLessEqual(len(button.callback_data.encode()), 64)
            cb.data = button.callback_data
            await self.b.model_button(cb, None)
            self.assertEqual(self.b.reply_model(-1), long)
            await self.b.choose_model(msg.model_copy(update={"text": "/adx_model default"}), None)
            self.assertIsNone(self.b.reply_model(-1))
        backup = quotum.Catalog(self.db)
        resp.json = AsyncMock(return_value={"data": []})
        await backup.refresh(self.db)
        self.assertTrue(backup.stale)
        self.assertEqual(len(backup.models), 11)
        self.b.set_reply_model(-1, long)
        with patch.object(self.b, "REPLY_MODELS", backup.models):
            self.assertEqual(self.b.reply_model(-1), long)
        self.assertEqual(backup.models[long], "Zed")

    def respond(self, *results):
        def context(result):
            m = MagicMock()
            r = m.__aenter__.return_value
            r.headers = {}
            r.status = 200
            if isinstance(result, tuple):
                r.status, body = result[:2]
                r.text = AsyncMock(return_value=body)
                r.headers = {"Retry-After": result[2] if len(result) > 2 else "7"}
            elif isinstance(result, list):

                async def chunks():
                    for part in result:
                        yield part

                r.headers = {"Content-Type": "text/event-stream"}
                r.content = NS(iter_any=chunks)
            else:
                r.json = AsyncMock(return_value=result or {"choices": [{"message": {"content": "ok"}}]})
            return m

        self.post.side_effect = [context(r) for r in results]
        self.post.reset_mock()
        self.cool.until.clear()

    async def test_failover_and_return(self):
        for limit in [
            (402, "insufficient_credit"),
            (429, "free-daily-cap"),
            (400, "insufficient_quota"),
            {"error": {"code": "officina-quota-spent"}},
            [b'data: {"error":{"code":"daily-budget"}}\n'],
        ]:
            self.respond(limit, None, None, None)
            for i in range(3):
                if i == 2:
                    self.cool.until[self.routes[0][0], quotum.URL, "selected"] = (0, 429)
                result = await self.b.complete([], selected="selected")
                self.assertEqual(result["content"], "ok")
            calls = [call.kwargs for call in self.post.call_args_list]
            self.assertEqual(
                [c["headers"]["Authorization"] for c in calls],
                ["Bearer qk_one", "Bearer qk_two", "Bearer qk_two", "Bearer qk_one"],
            )
            self.assertEqual(calls[0]["json"], calls[1]["json"])
            ids = [c["headers"]["Idempotency-Key"] for c in calls]
            self.assertEqual(ids[0], ids[1])
            self.assertNotEqual(ids[1], ids[2])

    async def test_role_kept_on_backup(self):
        for params, model in [
            ({"deep": True}, "deep"),
            ({"art": True}, "artist"),
            ({"source": True, "creative": True}, "host"),
        ]:
            self.respond((402, "low"), None)
            with patch.object(self.b, "ART_MODEL", "artist"):
                await self.b.complete([], **params)
            self.assertEqual(
                [call.kwargs["json"]["model"] for call in self.post.call_args_list], [model, model]
            )
        self.respond((429, "daily-budget"), None)
        with patch.object(self.b, "VISION_MODEL", "vision"):
            await self.b.complete([{"content": []}])
        self.assertEqual(self.post.call_args.kwargs["json"]["model"], "vision")

    async def test_no_repeat_after_partial_or_filter(self):
        for error in [
            (403, "content_filter"),
            (400, "context_length_exceeded"),
            [
                b'data: {"choices":[{"delta":{"content":"abc"}}]}\n',
                b'data: {"error":{"code":"daily-budget"}}\n',
            ],
        ]:
            self.respond(error)
            with self.assertRaises(ApiError):
                await self.b.complete([], art=True)
            self.assertEqual(self.post.call_count, 1)

    async def test_all_limited(self):
        self.respond((429, "daily-budget"), (402, "insufficient_credit"))
        for _ in range(2):
            with self.assertRaises(ApiError) as error:
                await self.b.complete([])
            self.assertNotIn("qk_", str(error.exception))
            self.assertIn("Ключ 1 · HTTP 429", str(error.exception))
            self.assertIn("daily-budget", str(error.exception))
            self.assertIn("Ключ 2 · HTTP 402", str(error.exception))
            self.assertIsNone(error.exception.retry_in)
        self.assertEqual(self.post.call_count, 2)

    async def test_duplicate_and_pending_are_not_replayed(self):
        for result in [(202, "pending"), {"duplicate_response": True}]:
            self.respond(result)
            with self.assertRaises(ApiError):
                await self.b.complete([])
            self.assertEqual(self.post.call_count, 1)

    async def test_retry_body_ids_and_distinct_turns(self):
        self.respond((400, "invalid reasoning_effort"), None)
        await self.b.complete([])
        ids = [c.kwargs["headers"]["Idempotency-Key"] for c in self.post.call_args_list]
        self.assertNotEqual(ids[0], ids[1])
        self.respond((429, "free-quota-spent"), None, None)
        await self.b.complete([], selected="one")
        await self.b.complete([], selected="two")
        self.assertEqual(self.post.call_args.kwargs["headers"]["Authorization"], "Bearer qk_one")

    async def test_quotum_local_classifier(self):
        for prompt, kind in [
            ("привет", "normal"),
            ("кто самый активный", "stats"),
            ("перескажи чат", "chat"),
            ("сводка чата", "chat"),
        ]:
            self.assertEqual(await self.b.request_kind(prompt), kind)
        self.post.assert_not_called()

    async def test_busy_then_recover(self):
        self.respond((429, "free-queue-full"), (503, "free-preempted"), None)

        async def advance(seconds):
            self.assertEqual(seconds, 7)
            self.cool.until.clear()

        with patch.object(asyncio, "sleep", side_effect=advance) as sleep:
            self.assertEqual((await self.b.complete([]))["content"], "ok")
            sleep.assert_awaited_once()
        self.assertEqual(self.post.call_count, 3)

    async def test_no_infinite_wait(self):
        self.respond(*[(429, "free-queue-full")] * 4)
        with patch.object(asyncio, "sleep", side_effect=lambda seconds: self.cool.until.clear()) as sleep:
            with self.assertRaisesRegex(ApiError, "free-queue-full"):
                await self.b.complete([])
            sleep.assert_awaited_once()
        self.assertEqual(self.post.call_count, 4)

    async def test_shorter_request_not_blocked_by_price(self):
        self.respond(
            {"error": {"code": "insufficient_credit"}}, {"error": {"code": "insufficient_credit"}}, None
        )
        with self.assertRaisesRegex(ApiError, "средств"):
            await self.b.complete([])
        self.assertEqual((await self.b.complete([]))["content"], "ok")

    async def test_free_calls_serialize(self):
        active = 0
        peak = 0

        async def inference(*args, **kwargs):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            return {"content": "ok"}

        with patch.multiple(
            self.b,
            PROVIDERS=[("qf_demo", quotum.URL, "host")],
            FREE_QUEUE=asyncio.Lock(),
            complete_once=inference,
        ):
            await asyncio.gather(self.b.complete([]), self.b.complete([], art=True))
        self.assertEqual(peak, 1)

    async def test_source_recovers_mixed_three_keys(self):
        self.routes.append(("qk_three", quotum.URL, "host"))
        self.respond(
            {"choices": [{"message": {"content": "<html>\n<<<ADX_MORE>>>"}}]},
            (429, "free-queue-full"),
            (429, "unknown"),
            (429, "free-daily-cap"),
            (429, "free-queue-full"),
            (429, "unknown"),
            {"choices": [{"message": {"content": "done</html>"}}]},
        )
        waits = []

        async def advance(job, seconds):
            waits.append(seconds)
            for k in list(self.cool.until):
                if k[0] != "qk_three":
                    del self.cool.until[k]

        async def generate(messages, **kw):
            return await self.b.complete(messages, selected=quotum.DEFAULT, source=True, creative=True, **kw)

        with patch.object(self.b.request_queue, "pause", side_effect=advance):
            result = await self.b.continuation.source(
                [dict(role="user", content="site")], generate, AsyncMock(), html=True
            )
        self.assertEqual(result, ("<html>\ndone</html>", ""))
        self.assertEqual(waits, [7, 10])
        calls = [c.kwargs for c in self.post.call_args_list]
        self.assertEqual(len(calls), 7)
        self.assertEqual(len({c["headers"]["Idempotency-Key"] for c in calls[1:]}), 1)
        self.assertEqual(calls[1]["json"]["reasoning_effort"], "medium")
        self.assertEqual(calls[-1]["json"]["messages"][-2]["content"], "<html>\n")
        self.assertEqual(sum(c["headers"]["Authorization"] == "Bearer qk_three" for c in calls), 1)

    async def test_code_partial_stream_429_resume(self):
        self.respond(
            [
                b'data: {"choices":[{"delta":{"content":"<html>visible"}}]}\n',
                b'data: {"error":{"code":"free-queue-full"}}\n',
            ],
            {"choices": [{"message": {"content": "</html>"}}]},
        )

        async def generate(messages, **kw):
            return await self.b.complete(messages, source=True, creative=True, **kw)

        result = await self.b.continuation.source(
            [dict(role="user", content="site")], generate, AsyncMock(), html=True
        )
        self.assertEqual(result, ("<html>visible</html>", ""))
        self.assertEqual(self.post.call_args.kwargs["json"]["messages"][-2]["content"], "<html>visible")

    async def test_unknown_429_without_header_and_long_retry_after(self):
        self.routes[:] = [("qf_example", quotum.URL, quotum.DEFAULT)]
        self.respond({"error": {"status": 429}}, (429, "free-queue-full", "42"), None)
        waits = []

        def advance(job, seconds):
            waits.append(seconds)
            self.cool.until.clear()

        with patch.object(self.b.request_queue, "pause", side_effect=advance):
            await self.b.complete([], creative=True, source=True)
        self.assertEqual(waits, [5, 42])
        self.assertLessEqual(self.post.call_args.kwargs["json"]["max_tokens"], 8192)

    async def test_daily_only_no_wait_and_complete_caption(self):
        self.routes.append(("qk_three", quotum.URL, "host"))
        msg = NS(
            chat=NS(id=123, type="private"),
            from_user=NS(id=10),
            sender_chat=None,
            reply_document=AsyncMock(return_value=NS(message_id=55)),
        )
        task = self.b.CodeTask("write html", "site", [], [], False)
        with (
            patch.object(self.b.request_queue, "pause", new_callable=AsyncMock) as sleep,
            patch.object(self.b, "retry_notice", AsyncMock()),
            patch.object(self.b, "code_drafts", {}),
            patch.object(self.b, "user_key", return_value=(123, 10, 0)),
        ):
            self.respond(
                {"choices": [{"message": {"content": "<html>\n<<<ADX_MORE>>>"}}]},
                (429, "free-daily-cap"),
                (429, "daily-budget"),
                (429, "free-quota-spent"),
            )
            await self.b.write_source(msg, None, ".", task, quotum.DEFAULT)
            sleep.assert_not_awaited()
            caption = msg.reply_document.await_args.kwargs["caption"]
            self.assertIn("free-quota-spent", caption)
            self.assertIn("/continue", caption)
            self.assertLess(len(caption), 1024)
