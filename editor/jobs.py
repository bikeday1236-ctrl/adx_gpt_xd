"""Очередь с лимитом времени, отменой дерева процессов и обратной связью."""

import asyncio
import json
import os
import signal
import sys
from pathlib import Path

from .legacy import ApiError, media_lock


class Job:
    def __init__(self):
        self.started = asyncio.get_running_loop().time()
        self.task = asyncio.current_task()
        self.changed = asyncio.Event()
        self._status = "В очереди"
        self.cancelled = False

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, value):
        if value != self._status:
            self._status = value
            self.changed.set()

    def stop(self):
        self.cancelled = True
        if self.task and not self.task.done():
            self.task.cancel()

    async def run(self, op, files, folder, **kwargs):
        self.status = "Ожидание свободного обработчика"
        async with media_lock:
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
                async with asyncio.timeout(510 if op == "render" else 85):
                    proc.stdin.write(json.dumps(payload, allow_nan=False).encode())
                    await proc.stdin.drain()
                    proc.stdin.close()
                    async for line in proc.stdout:
                        try:
                            msg = json.loads(line)
                        except ValueError:
                            continue
                        if "progress" in msg:
                            self.status = f"Рендер · {msg['progress']}%"
                        if "error" in msg:
                            raise ApiError(msg["error"])
                        if "result" in msg:
                            result = msg["result"]
                    await proc.wait()
                    if result is None or proc.returncode:
                        raise ApiError("Обработчик остановлен. Снизь сложность или разрешение.")
                    return result
            except TimeoutError:
                raise ApiError("Превышено время обработки. Сократи проект.")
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
