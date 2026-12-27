import asyncio
import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch

from editor import provider
from editor.jobs import RequestQueue
from editor.legacy import ApiError


def message(uid=401, chat=500, text="request"):
    return NS(
        from_user=NS(id=uid),
        chat=NS(id=chat, type="group"),
        text=text,
        caption=None,
        reply_to_message=None,
        reply=AsyncMock(return_value=AsyncMock()),
        document=None,
    )


class QueueRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"HISTORY_DB": ":memory:", "STUDIO_DB": ":memory:"}):
            import bot
        self.bot = bot
        self.enterContext(patch.object(bot, "COOLDOWN", 0))
        self.enterContext(patch.object(bot, "last_request", {}))
        self.enterContext(patch.object(bot, "semaphore", asyncio.Semaphore(3)))
        self.enterContext(patch.object(bot, "recent_media", {}))
        self.enterContext(patch.object(provider, "_stream_pause", {}))
        self.enterContext(patch.object(bot, "retry_notice", AsyncMock()))
        self.enterContext(patch.object(bot, "media_of", return_value=[]))

    def tearDown(self):
        self.assertNotIn(401, self.bot.busy)
        self.assertFalse(any(key[1] == 401 for key in self.bot.JOBS))

    async def test_slow_status_cannot_block_workers_or_next_sender(self):
        b = self.bot
        slow = message()
        release = asyncio.Event()
        order = []

        async def slow_send(text):
            await release.wait()
            return AsyncMock()

        async def run(job):
            order.append(job.uid)
            self.assertIs(b.ACTIVE_JOB.get(), job)
            self.assertIs(b.JOBS[job.key], job)

        slow.reply.side_effect = slow_send
        with patch.object(b, "semaphore", asyncio.Semaphore(1)):
            first = asyncio.create_task(b.run_queued(slow, run))
            try:
                await asyncio.sleep(0.02)
                await asyncio.wait_for(b.run_queued(message(402), run), 1)
                await asyncio.wait_for(b.run_queued(message(), run), 1)
                self.assertEqual(order, [401, 402, 401])
            finally:
                release.set()
                await first
        slow.reply.assert_awaited_once()

    async def test_failed_status_still_runs_work(self):
        b = self.bot
        msg = message()
        msg.reply.side_effect = TimeoutError()
        work = AsyncMock()
        await b.run_queued(msg, work)
        work.assert_awaited_once()

    async def test_many_users_cancel_middle_then_release(self):
        b = self.bot
        order = []
        release = asyncio.Event()
        started = asyncio.Event()

        async def run(job):
            order.append(job.uid)
            if len(order) == 1:
                started.set()
                await release.wait()
                raise ApiError("сбой первой задачи")

        with patch.object(b, "semaphore", asyncio.Semaphore(1)):
            tasks = [
                asyncio.create_task(b.run_queued(message(uid), run)) for uid in (401, 402, 403, 404, 401)
            ]
            try:
                await asyncio.wait_for(started.wait(), 1)
                await asyncio.sleep(0.01)
                self.assertEqual([j.uid for j in b.request_queue.waiting], [402, 403, 404])
                self.assertIn("очереди: 3", b.busy[404][0].status)
                await b.studio_command(message(403, text="/stop queue"), None)
                await asyncio.wait_for(tasks[2], 1)
                self.assertFalse(b.busy.get(403))
                self.assertIn("очереди: 2", b.busy[404][0].status)
                self.assertTrue(b.busy[401][0].running)
            finally:
                release.set()
                await asyncio.wait_for(asyncio.gather(*tasks), 2)
            self.assertEqual(order, [401, 402, 404, 401])
            self.assertFalse(b.request_queue.waiting)
            self.assertFalse(b.semaphore.locked())

    async def test_parallel_burst_preserves_owner_order_and_model(self):
        b = self.bot
        expected = {uid: list(range(5)) for uid in range(411, 423)}
        done = {uid: [] for uid in expected}
        active = set()
        peak = 0

        async def handle(uid, index):
            async def work(job):
                nonlocal peak
                self.assertNotIn(uid, active)
                active.add(uid)
                peak = max(peak, len(active))
                await asyncio.sleep(0.001)
                self.assertIs(b.ACTIVE_JOB.get(), job)
                self.assertEqual(b.ART_SELECTION.get(), f"model-{uid}")
                self.assertEqual(job.uid, uid)
                done[uid].append(index)
                active.remove(uid)

            await b.run_queued(message(uid, chat=uid), work)

        with patch.object(b, "reply_model", lambda chat: f"model-{chat}"):
            await asyncio.wait_for(
                asyncio.gather(*(handle(uid, idx) for idx in range(5) for uid in expected)), 5
            )
        self.assertEqual(done, expected)
        self.assertEqual(peak, 3)
        self.assertFalse(b.request_queue.waiting)
        self.assertFalse(b.busy)
        self.assertFalse(b.JOBS)

    async def test_fifo_and_error(self):
        b = self.bot
        order = []
        started = asyncio.Event()
        release = asyncio.Event()

        async def agent(m, request, *args):
            order.append(request)
            if request == "first":
                started.set()
                await release.wait()
                raise ApiError("ошибка первой задачи")

        first, second, third = message(), message(), message()
        with patch.object(b, "agent", agent):
            tasks = [asyncio.create_task(b.handle(first, "first", None))]
            await asyncio.wait_for(started.wait(), 1)
            tasks.extend(
                [
                    asyncio.create_task(b.handle(second, "second", None)),
                    asyncio.create_task(b.handle(third, "third", None)),
                ]
            )
            await asyncio.sleep(0.03)
            self.assertEqual(order, ["first"])
            self.assertIn("перед тобой: 1", second.reply.await_args.args[0])
            self.assertIn("перед тобой: 2", third.reply.await_args.args[0])
            await b.handle(message(402), "independent", None)
            release.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 2)
        self.assertEqual(order, ["first", "independent", "second", "third"])
        self.assertEqual(second.reply.await_count, 1)
        second.reply.return_value.edit_text.assert_awaited()
        second.reply.return_value.delete.assert_awaited_once()

    async def test_stop_and_studio(self):
        b = self.bot
        started = asyncio.Event()

        async def wait(*args):
            started.set()
            await asyncio.sleep(10)

        with (
            patch.object(b, "agent", wait),
            patch.object(b, "current_project", return_value={"items": []}),
            patch.object(b, "studio_render", AsyncMock()) as render,
        ):
            active = asyncio.create_task(b.handle(message(), "first", None))
            await asyncio.wait_for(started.wait(), 1)
            queued = asyncio.create_task(b.studio_command(message(text="/preview second"), None))
            await asyncio.sleep(0.02)
            check = message(text="/progress")
            await b.studio_command(check, None)
            self.assertIn("теме: 1", check.reply.await_args.args[0])
            render.assert_not_called()
            await b.studio_command(message(text="/stop"), None)
            await asyncio.wait_for(asyncio.gather(active, queued), 1)
            render.assert_awaited_once()
            self.assertEqual(render.await_args.args[3], "second")

    async def test_stop_queue_and_forget_scope(self):
        b = self.bot
        release = asyncio.Event()

        async def work(job):
            await release.wait()

        queued = AsyncMock()
        other = AsyncMock()
        tasks = [
            asyncio.create_task(b.run_queued(message(), work)),
            asyncio.create_task(b.run_queued(message(), queued)),
            asyncio.create_task(b.run_queued(message(chat=501), other)),
        ]
        await asyncio.sleep(0.03)
        await b.studio_command(message(text="/stop queue"), None)
        release.set()
        await asyncio.wait_for(asyncio.gather(*tasks), 1)
        queued.assert_not_called()
        other.assert_awaited_once()

    async def test_no_dropped_burst_or_lost_budget(self):
        b = self.bot
        msg = message(text="/адхгпт проверь")
        b.last_request[401] = asyncio.get_running_loop().time()
        with patch.object(b, "COOLDOWN", 5):
            handler = AsyncMock()
            await b.cooldown(handler, msg, {})
            handler.assert_awaited_once()
        with patch.object(b, "semaphore", asyncio.Semaphore(0)):
            work = AsyncMock()
            task = asyncio.create_task(b.run_queued(msg, work))
            await asyncio.sleep(0.1)
            self.assertFalse(task.done())
            b.semaphore.release()
            await asyncio.wait_for(task, 1)
            work.assert_awaited_once()

    async def test_limits(self):
        q = RequestQueue(2, 3)
        a = q.add(1, "a")
        second = q.add(1, "a")
        with self.assertRaises(ApiError):
            q.add(1, "a")
        q.add(2, "b")
        with self.assertRaises(ApiError):
            q.add(3, "c")
        q.done(a)
        self.assertTrue(second.ready.is_set())

    def responses(self, *replies):
        b = self.bot
        self.enterContext(patch.object(b, "PROVIDERS", [("test", "test", "host")]))
        self.enterContext(patch.object(b, "ART_MODEL", "artist"))
        session = self.enterContext(patch.object(b.aiohttp, "ClientSession"))
        post = session.return_value.__aenter__.return_value.post = MagicMock()

        def ctx(reply):
            async def chunks():
                for part in reply:
                    yield part

            c = MagicMock()
            r = c.__aenter__.return_value
            r.status = 200
            if isinstance(reply, tuple):
                r.status, body = reply
                r.headers = {"Retry-After": "21"} if r.status == 429 else {}
                r.text = AsyncMock(return_value=body)
            elif isinstance(reply, list):
                r.headers = {"Content-Type": "text/event-stream"}
                r.content = NS(iter_any=chunks)
            else:
                r.headers = {}
                r.json = AsyncMock(return_value=reply)
            return c

        post.side_effect = [ctx(r) for r in replies]
        return post

    async def test_broken_stream_once_then_no_stream(self):
        good = {"choices": [{"message": {"content": "complete"}}]}
        post = self.responses(
            [
                b'data: {"choices":[{"delta":{"content":"partial"}}]}\n',
                b'data: {"error":{"code":"upstream_error"}}\n',
            ],
            good,
            good,
        )
        b = self.bot
        self.assertEqual(await b.art_once("svg", "first"), "complete")
        self.assertEqual(await b.art_once("svg", "second"), "complete")
        payloads = [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual([bool(p.get("stream")) for p in payloads], [True, False, False])
        self.assertNotIn("partial", str(payloads[1]))
        self.assertEqual(payloads[0]["reasoning_effort"], payloads[1]["reasoning_effort"])

    async def test_persistent_failure_bounded(self):
        post = self.responses([b'data: {"choices":['], {"error": {"code": "upstream_error"}})
        with self.assertRaisesRegex(ApiError, "двух попыток"):
            await self.bot.art_once("svg", "first")
        self.assertEqual(post.call_count, 2)

    async def test_resume_svg(self):
        post = self.responses(
            [b'data: {"choices":[{"delta":{"content":"<svg><rect"}}]}'],
            {"choices": [{"message": {"content": " width='2'/></svg>"}}]},
        )
        self.assertEqual(
            await self.bot.art_once("svg", "draw", images=["a", "b"]), "<svg><rect width='2'/></svg>"
        )
        attempt = post.call_args.kwargs["json"]
        self.assertEqual(attempt["messages"][-2]["content"], "<svg><rect")
        self.assertEqual(len(attempt["messages"][1]["content"]), 3)

    async def test_resume_world(self):
        post = self.responses(
            {
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": '{"objects":[', "reasoning_content": "private"},
                    }
                ]
            },
            {"choices": [{"message": {"content": '{"shape":"box"}]}'}}]},
        )
        self.assertEqual(await self.bot.art_once("world3d", "draw"), '{"objects":[{"shape":"box"}]}')
        self.assertNotIn("private", str(post.call_args))

    async def test_complete_without_done(self):
        post = self.responses([b'data: {"choices":[{"delta":{"content":"<svg><rect/></svg>"}}]}'])
        self.assertEqual(await self.bot.art_once("svg", "draw"), "<svg><rect/></svg>")
        self.assertEqual(post.call_count, 1)

    async def test_capacity_not_payment(self):
        post = self.responses(
            [b'data: {"error":{"message":"insufficient resources","request_id":402}}'],
            {"choices": [{"message": {"content": "scene"}}]},
        )
        self.assertEqual(await self.bot.art_once("world3d", "3D"), "scene")
        self.assertEqual(post.call_count, 2)

    async def test_reduced_output_preserves_references(self):
        post = self.responses(
            (402, "Requested 16384 tokens but can only afford 8,192"),
            {"choices": [{"message": {"content": "svg"}}]},
        )
        self.assertEqual(await self.bot.art_once("svg", "2D", images=["ref1", "ref2"]), "svg")
        a, b = [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual(b, {**a, "max_tokens": 8192})
        self.assertEqual(len(b["messages"][1]["content"]), 3)

    async def test_provider_causes(self):
        for status, detail, expected in [
            (429, "rate limit: quota per minute", "частоты"),
            (429, "rate limit: requests per minute", "RPM.*21 с"),
            (402, "payment required", "средств"),
            (400, "image input is not supported", "VISION_MODEL"),
            (400, "context_length_exceeded", "контекст"),
        ]:
            post = self.responses((status, detail + " private"))
            with self.assertRaisesRegex(ApiError, expected) as err:
                await self.bot.art_once("svg", "test")
            self.assertNotIn("private", str(err.exception))
            self.assertEqual(post.call_count, 1)

    async def test_non_retryable(self):
        for code in ("invalid_api_key", "insufficient_quota", "content_filter", "rate_limit_exceeded"):
            post = self.responses({"error": {"code": code}})
            with self.assertRaises(ApiError):
                await self.bot.art_once("svg", "first")
            self.assertEqual(post.call_count, 1)

    async def test_recover_text_and_tools(self):
        post = self.responses(
            [b'data: {"error":"connection closed"}\n'],
            {
                "choices": [
                    {"message": {"tool_calls": [{"function": {"name": "make_edit", "arguments": "{}"}}]}}
                ]
            },
        )
        reply = await self.bot.complete([], tools=self.bot.TOOLS)
        self.assertEqual(self.bot.tool_calls(reply), [("make_edit", {})])
        self.assertEqual(post.call_count, 2)

    async def test_keep_valid_scene_on_optional_review_failure(self):
        post = self.responses([b'data: {"error":{"code":"upstream_error"}}\n'])
        with self.assertRaises(ApiError):
            await self.bot.art_once("svg", "first", previous="<svg/>", feedback="review", optional=True)
        self.assertEqual(post.call_count, 1)
        self.bot.retry_notice.assert_not_awaited()

    async def test_photo_queued_with_its_original_input(self):
        b = self.bot
        started, release = asyncio.Event(), asyncio.Event()

        async def wait(job):
            started.set()
            await release.wait()

        src = ("photo", object())
        with (
            patch.object(b, "photo_edit_source", return_value=src) as pick,
            patch.object(b, "edit_tooken_photo", AsyncMock()) as edit,
        ):
            active = asyncio.create_task(b.run_queued(message(), wait))
            await started.wait()
            pending = asyncio.create_task(b.handle(message(), "edit me", None, force_photo=True))
            await asyncio.sleep(0.02)
            pick.return_value = ("photo", object())
            edit.assert_not_called()
            release.set()
            await asyncio.wait_for(asyncio.gather(active, pending), 1)
            self.assertEqual(edit.await_args.args[4], src)
