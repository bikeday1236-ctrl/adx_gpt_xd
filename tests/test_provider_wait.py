import asyncio
import unittest

from editor.jobs import RequestQueue


class ParkTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_allows_other_sender_and_cancel_does_not_leak_permit(self):
        for cancel in (True, False):
            queue = RequestQueue()
            sem = asyncio.BoundedSemaphore(1)
            order = []
            started = asyncio.Event()

            async def run(uid, wait=False):
                job = queue.add(uid, (uid,))
                try:
                    await job.ready.wait()
                    async with queue.slot(job, sem):
                        order.append(uid)
                        if wait:
                            started.set()
                            await queue.pause(job, 60 if cancel else 0.05)
                            order.append("resumed")
                finally:
                    queue.done(job)

            first = asyncio.create_task(run(1, True))
            await started.wait()
            second = asyncio.create_task(run(1))
            await asyncio.wait_for(run(2), 1)
            self.assertEqual(order, [1, 2])
            if cancel:
                queue.lanes[1][0].stop()
                with self.assertRaises(asyncio.CancelledError):
                    await first
            else:
                await first
            await asyncio.wait_for(second, 1)
            self.assertEqual(order, [1, 2, 1] if cancel else [1, 2, "resumed", 1])
            self.assertFalse(queue.lanes)
            self.assertFalse(sem.locked())
