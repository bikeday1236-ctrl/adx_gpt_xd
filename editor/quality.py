"""Проверки временных границ, видимости слоёв и реального результата кодирования."""

import cv2 as cv
import numpy as np
from PIL import Image, ImageDraw

from .media import Reader, probe
from .project import require


def contact(frames, path):
    width = 320
    height = 230
    cols = min(3, len(frames))
    sheet = Image.new("RGB", (width * cols, (height + 26) * ((len(frames) + cols - 1) // cols)), "#101522")
    draw = ImageDraw.Draw(sheet)
    for i, (t, pic) in enumerate(frames):
        img = Image.fromarray(pic)
        img.thumbnail((width - 6, height - 6))
        x = i % cols * width
        y = i // cols * (height + 26)
        sheet.paste(
            img,
            (x + (width - img.width) // 2, y + (height - img.height) // 2),
            img if img.mode == "RGBA" else None,
        )
        draw.text((x + 10, y + height), f"{t:05.2f} s", fill="#A9F4E2")
    sheet.save(path, quality=90)
    return path


def check_file(path, duration, fps, audio, issues):
    from .audio import decode

    if path.endswith(".png"):
        with Image.open(path) as im:
            im.verify()
        return
    data = probe(path)
    require(abs(data["duration"] - duration) < 0.12 + 1 / fps, "Длительность экспорта отличается от проекта")
    require(not audio or data["audio"], "Аудиодорожка потеряна")
    if audio:
        if (
            data.get("drift", 0) > 0.1
            or abs(data.get("audio_duration", 0) - data.get("video_duration", 0)) > 0.12 + 1 / fps
        ):
            issues.add("Проверь синхронизацию звука и видео")
        if np.max(np.abs(decode(path, 12000, 0, duration, channels=1)), initial=0) < 0.0001:
            issues.add("Аудиодорожка без сигнала")
    rd = Reader(path, 320)
    try:
        rd.at(0)
        rd.at(max(0, duration - 1 / fps))
    finally:
        rd.close()


class Monitor:
    def __init__(self):
        self.issues = set()
        self.previous = None
        self.stationary = None
        self.seen = set()

    def warn(self, k, t):
        if k not in self.seen and len(self.seen) < 20:
            self.seen.add(k)
            self.issues.add(f"{t:.2f} с · {k}")

    def layer(self, o, img, bg, t):
        key = o["id"]
        alpha = img[:, :, 3]
        if alpha.max() < 4:
            if not o.get("allow_offscreen"):
                self.warn(key + " невидим или вне кадра", t)
        elif "text" in o:
            if any(a.max() > 50 for a in (alpha[0], alpha[-1], alpha[:, 0], alpha[:, -1])):
                self.warn(key + " касается края", t)
            idx = alpha > 180
            if (
                idx.any()
                and np.mean(
                    cv.absdiff(cv.cvtColor(img, cv.COLOR_RGBA2GRAY), cv.cvtColor(bg, cv.COLOR_RGBA2GRAY))[idx]
                )
                < 28
            ):
                self.warn(key + " низкий контраст текста", t)

    def frame(self, img, t, transparent):
        if img[:, :, 3].max() < 4:
            self.warn("пустой кадр", t)
        if transparent and img[:, :, 3].min() == 255:
            self.warn("нет прозрачных пикселей", t)
        gray = cv.cvtColor(cv.resize(img, (96, 54)), cv.COLOR_RGBA2GRAY)
        if gray.max() <= 5:
            self.warn("чёрный кадр", t)
        if self.previous is not None and cv.absdiff(gray, self.previous).mean() < 0.1:
            if self.stationary is None:
                self.stationary = t
            if t - self.stationary > 1.5:
                self.warn("длительная неподвижность", self.stationary)
        else:
            self.stationary = None
        self.previous = gray
