"""Очередь с лимитом времени, отменой дерева процессов и обратной связью."""

import asyncio
import json
import os
import signal
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from .legacy import ApiError, media_lock


class Job:
    def __init__(self):
        self.started = asyncio.get_running_loop().time()
        self.task = asyncio.current_task()
        self.changed = asyncio.Event()
        self._status = "В очереди"
        self.cancelled = False
        self.running = False
        self.permit = None
        self.finished = False

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, value):
        if value != self._status:
            self._status = value
            self.changed.set()

    def stop(self):
        if self.cancelled or self.finished:
            return
        self.cancelled = True
        if self.task and not self.task.done():
            self.task.cancel()

    async def run(self, op, files, folder, **kwargs):
        if op == "render":
            from . import batches

            if batches.needed(kwargs["plan"], kwargs["options"]):
                return await batches.movie(self, files, folder, **kwargs)
        return await self._run(op, files, folder, **kwargs)

    async def _run(self, op, files, folder, window=None, **kwargs):
        if not window:
            self.status = "Ожидание свободного обработчика"
        async with media_lock:
            if not window:
                self.status = {
                    "render": "Проверяю кадры" if kwargs.get("options", {}).get("times") else "Рендер",
                    "inspect": "Чтение файлов",
                    "analyze": "Анализ звука и движения",
                    "frames": "Просмотр исходника",
                }[op]
            payload = dict(
                op=op,
                files=[(k, os.path.abspath(path), None) for k, path, _ in files],
                folder=os.path.abspath(folder),
                **kwargs,
            )
            env = {
                k: os.environ[k]
                for k in (
                    "PATH",
                    "HOME",
                    "PYTHONPATH",
                    "LD_LIBRARY_PATH",
                    "U2NET_HOME",
                    "BOT_FONT",
                    "STUDIO_MATTE",
                    "IMAGEIO_FFMPEG_EXE",
                    "SYSTEMROOT",
                )
                if k in os.environ
            }
            env.update(
                OPENBLAS_NUM_THREADS="1",
                OMP_NUM_THREADS="1",
                PYTHONUTF8="1",
                OPENCV_FFMPEG_CAPTURE_OPTIONS="protocol_whitelist;file,pipe",
            )
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "editor.worker",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=1_000_000,
                cwd=Path(__file__).resolve().parent.parent,
                env=env,
                start_new_session=os.name == "posix",
            )
            result = None
            try:
                seconds = 510 if op == "render" else 85
                async with asyncio.timeout(seconds):
                    proc.stdin.write(json.dumps(payload, allow_nan=False).encode())
                    await proc.stdin.drain()
                    proc.stdin.close()
                    async for line in proc.stdout:
                        try:
                            msg = json.loads(line)
                        except ValueError:
                            continue
                        if "progress" in msg:
                            percent = msg["progress"]
                            if window:
                                start, stop, total = window
                                percent = round((94 * start + percent * (stop - start)) / total)
                            self.status = f"Рендер · {percent}%"
                        if "error" in msg:
                            raise ApiError(msg["error"])
                        if "result" in msg:
                            result = msg["result"]
                    await proc.wait()
                    if result is None or proc.returncode:
                        raise ApiError("Обработчик остановлен. Снизь сложность или разрешение.")
                    return result
            except TimeoutError:
                raise ApiError(f"Превышено время обработки. Лимит этапа {op} — {seconds} с.")
            finally:
                if proc.returncode is None:
                    try:
                        if os.name == "posix":
                            os.killpg(proc.pid, signal.SIGKILL)
                        else:
                            proc.kill()
                    except ProcessLookupError:
                        pass
                    await proc.wait()


class RequestQueue:
    """One FIFO per sender. Register before any network await, remove in finally."""

    def __init__(self, per_user=6, capacity=100):
        self.lanes = {}
        self.waiting = []
        self.per_user = per_user
        self.capacity = capacity

    def add(self, uid, key):
        if len(self.lanes.get(uid, ())) >= self.per_user:
            raise ApiError(
                f"У тебя уже {self.per_user} запросов. Проверь /progress или отмени ожидающие через /stop queue."
            )
        if sum(map(len, self.lanes.values())) >= self.capacity:
            raise ApiError(f"Сейчас очередь заполнена. Общий лимит — {self.capacity} запросов.")
        job = Job()
        job.uid, job.key = uid, key
        job.ready = asyncio.Event()
        line = self.lanes.setdefault(uid, [])
        line.append(job)
        self._update(line)
        return job

    @staticmethod
    def _update(line):
        for index, job in enumerate(line):
            if index:
                job.status = f"В очереди · запросов перед тобой: {index}"
            elif not job.ready.is_set():
                job.status = "В очереди"
                job.ready.set()

    def _positions(self):
        for pos, job in enumerate(self.waiting, 1):
            job.status = f"Жду свободное место · позиция в общей очереди: {pos}"

    async def _acquire(self, job, semaphore):
        self.waiting.append(job)
        if semaphore.locked():
            self._positions()
        try:
            await semaphore.acquire()
            job.permit = semaphore
        finally:
            self.waiting.remove(job)
            self._positions()

    async def pause(self, job, seconds):
        """Keep the sender's place, but let another job work during provider backoff."""
        if not job or job.task is not asyncio.current_task() or job.permit is None:
            await asyncio.sleep(seconds)
            return
        semaphore, job.permit = job.permit, None
        semaphore.release()
        await asyncio.sleep(seconds)
        await self._acquire(job, semaphore)

    @asynccontextmanager
    async def slot(self, job, semaphore):
        """Only lane heads enter the global FIFO, after their own cooldown."""
        await self._acquire(job, semaphore)
        try:
            job.running = True
            job.started = asyncio.get_running_loop().time()
            yield
        finally:
            job.running = False
            if job.permit is not None:
                job.permit.release()
                job.permit = None

    def done(self, job):
        job.finished = True
        job.running = False
        line = self.lanes[job.uid]
        line.remove(job)
        if line:
            self._update(line)
        else:
            del self.lanes[job.uid]

    def matching(self, uid, key):
        return [job for job in self.lanes.get(uid, ()) if job.key == key and not job.cancelled]
