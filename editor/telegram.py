"""Представление и маршрутизация действий студии."""

import asyncio
import logging
import math
import os
import subprocess
from contextvars import ContextVar
from importlib.util import find_spec
from weakref import WeakValueDictionary

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramRetryAfter
from aiogram.types import (
    BufferedInputFile,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from .legacy import ApiError, ffmpeg_path
from .project import MODES

HELP = (
    "Открыт проект. Пришли до 10 файлов без подписи или опиши рисунок с нуля.\n"
    "/preview — черновик с описанием или правкой\n"
    "/preview с 1 по 3 секунду покажи фото 2 поверх видео 1, добавь мягкую тень\n"
    "/render — экспорт. Можно добавить описание\n"
    "/files — исходники · /plan — JSON проекта\n"
    "/undo и /redo — история · /quality PRO — качество\n"
    "/sheet — раскадровка · /range 1 3 — пробный отрезок\n"
    "/srt и /ass — сохранить титры. Для импорта приложи файл с подписью /preview\n"
    "/fx — эффекты · /diagnostics — состояние · /stop — остановить\n"
    "Планы и ссылки Telegram хранятся на диске до /clear. Через 30 минут открой /studio для продолжения."
)


_progress_job = ContextVar("progress_job", default=None)


async def start_status(message, job):
    """Post progress independently. A slow or rejected status must not delay generation."""
    token = _progress_job.set(job)
    try:
        status = await message.reply(job.status)
        if status is None or job.finished:
            return status, None
        return status, asyncio.create_task(update_status(status, job))
    except (TelegramAPIError, TimeoutError):
        logging.warning("Telegram не принял начальный статус, продолжаю работу")
        return None, None
    finally:
        _progress_job.reset(token)


class FloodControl:
    """Share Telegram's pause across sends and edits in one chat, including all topics."""

    def __init__(self):
        self.until = {}
        self.gates = WeakValueDictionary()

    def defer(self, chat, seconds):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        if deadline <= self.until.get(chat, 0):
            return
        self.until[chat] = deadline

        def expire():
            if self.until.get(chat) == deadline:
                self.until.pop(chat, None)

        loop.call_at(deadline, expire)

    async def __call__(self, make_request, bot, method):
        chat = getattr(method, "chat_id", None)
        name = method.__api_method__
        if (
            chat is None
            or not name.startswith(("send", "editMessage", "copyMessage", "forwardMessage"))
            or name == "sendChatAction"
        ):
            return await make_request(bot, method)
        loop = asyncio.get_running_loop()
        # Keep a strong reference across retries. Waiting for a slot is FIFO per chat.
        # Release the gate before uploading so a large video does not block the whole chat.
        gate = self.gates.setdefault(chat, asyncio.Lock())
        progress = _progress_job.get()
        while True:
            async with gate:
                while (delay := self.until.get(chat, 0) - loop.time()) > 0:
                    if progress and progress.finished:
                        return None
                    await asyncio.sleep(delay)
                if progress:
                    if progress.finished:
                        return None
                    if name in ("sendMessage", "editMessageText"):
                        method = method.model_copy(update={"text": progress.status})
                if str(chat).startswith("-"):
                    self.defer(chat, 3.25)
            try:
                return await make_request(bot, method)
            except TelegramRetryAfter as exc:
                delay = max(1, exc.retry_after) + 0.5
                self.defer(chat, delay)
                logging.info("Telegram %s: повтор через %.1f с", name, delay)
                # Only retry explicit rejections. A network timeout may mean it was delivered.


async def report_failure(message, status, updater, text):
    await clear_status(None, updater)
    if status is not None:
        try:
            await status.edit_text(text)
            return
        except (TelegramAPIError, TimeoutError):
            pass
    try:
        await message.reply(text)
    except (TelegramAPIError, TimeoutError):
        logging.warning("Telegram не принял сообщение об ошибке")


async def update_status(message, job, interval=1.2):
    """Keep one edit in flight and coalesce rapid render ticks into the newest value."""
    loop = asyncio.get_running_loop()
    next_edit = loop.time()
    shown = message.text
    while True:
        await job.changed.wait()
        if next_edit > loop.time():
            await asyncio.sleep(next_edit - loop.time())
        job.changed.clear()
        current = job.status
        if current == shown:
            continue
        try:
            await message.edit_text(current)
        except TelegramRetryAfter as exc:
            next_edit = loop.time() + exc.retry_after
            job.changed.set()
            continue
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.lower():
                return
        except (TelegramAPIError, TimeoutError):
            # A failed edit must never abort the render or create a second message.
            next_edit = loop.time() + 5
            continue
        shown = current
        next_edit = loop.time() + interval


async def clear_status(message, updater):
    if updater is not None:
        updater.cancel()
        await asyncio.gather(updater, return_exceptions=True)
    if message is not None:
        try:
            await message.delete()
        except (TelegramAPIError, TimeoutError):
            pass


def controls(uid, quality=False):
    if quality:
        rows = [[(k, "quality " + k) for k in MODES]]
    else:
        rows = [
            [("Предпросмотр", "preview"), ("Рендер", "render"), ("Изменить", "edit")],
            [("Отменить", "undo"), ("Вернуть", "redo"), ("Качество", "quality")],
            [("Оригинал", "original"), ("Проект", "plan"), ("Кадры", "sheet")],
        ]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"es:{uid}:{cmd}") for label, cmd in row]
            for row in rows
        ]
    )


def video_info(path):
    from .media import INPUT, ff, probe

    try:
        info = probe(path)
        seconds = info.get("video_duration") or info["duration"]
        if not math.isfinite(seconds) or seconds <= 0 or min(info["width"], info["height"]) <= 0:
            raise ValueError("Empty video")
        cover = ff(
            *INPUT,
            "-i",
            path,
            "-ss",
            min(0.6, seconds * 0.2) if seconds >= 0.5 else 0,
            "-frames:v",
            1,
            "-vf",
            "scale=320:320:force_original_aspect_ratio=decrease",
            "-c:v",
            "mjpeg",
            "-q:v",
            4,
            "-f",
            "image2pipe",
            "pipe:1",
            timeout=15,
        )
        if not cover:
            raise ValueError("No frame")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise ApiError("Не удалось прочитать кадр или длительность готового видео. Файл не отправлен.") from exc
    opts = dict(
        width=info["width"], height=info["height"], duration=max(1, round(seconds)), supports_streaming=True
    )
    if len(cover) < 200000:
        opts["thumbnail"] = BufferedInputFile(cover, "cover.jpg")
    return opts


async def send_mp4(message, path, data, **opts):
    metadata = await asyncio.to_thread(video_info, path)
    await message.reply_video(data, **metadata, **opts)


async def deliver(message, path, preview, notes, document=False):
    if os.path.getsize(path) > 49_000_000:
        raise ApiError("Результат больше 49 МБ. Выбери HD или сократи проект.")
    ext = os.path.splitext(path)[1]
    caption = "Черновик" if preview else "Результат"
    if notes:
        caption += "\nСтоит проверить\n" + "\n".join(dict.fromkeys(notes))[:800]
    data = FSInputFile(path, filename=("preview" if preview else "result") + ext)
    opts = dict(caption=caption, reply_markup=controls(message.from_user.id))
    if document or ext in (".png", ".jpg"):
        await message.reply_document(data, **opts)
    elif ext == ".gif":
        await message.reply_animation(data, **opts)
    else:
        await send_mp4(message, path, data, **opts)


def diagnostics(has_api, has_vision):
    names = {
        "Модель": has_api,
        "Vision": has_vision,
        "FFmpeg": bool(ffmpeg_path()),
        "OpenCV": find_spec("cv2"),
        "Автомаска": find_spec("rembg") and find_spec("onnxruntime"),
        "CairoSVG": find_spec("cairosvg"),
    }
    return (
        "Студия 2 · CPU\n"
        + "\n".join(f"{k} — {'настроено' if v else 'нет'}" for k, v in names.items())
        + "\nПодключение к API здесь не проверяется."
    )
