"""Инспекция локальных материалов и чтение видео ограниченными буферами."""

import json
import math
import re
import subprocess

import cv2 as cv
import numpy as np
from PIL import Image, ImageOps

from .legacy import ffmpeg_path
from .motion import clock
from .project import require

INPUT = [
    "-protocol_whitelist",
    "file,pipe",
    "-format_whitelist",
    "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,ogg,mp3,wav,flac,aac,mpegts,mpeg,gif,asf,amr,flv,ac3,opus",
]


def ff(*args, timeout=50):
    r = subprocess.run(
        [
            ffmpeg_path(),
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            *map(str, args),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if r.returncode:
        raise ValueError("FFmpeg не смог прочитать или записать медиа")
    return r.stdout


def probe(path):
    try:
        data = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                *INPUT,
                "-show_entries",
                "stream=codec_type,width,height,duration,start_time,avg_frame_rate:format=duration",
                "-of",
                "json",
                path,
            ],
            timeout=12,
            stderr=subprocess.DEVNULL,
        )
        info = json.loads(data)
        streams = {s["codec_type"]: s for s in reversed(info["streams"])}
        video = streams.get("video", {})
        audio = streams.get("audio", {})
        return dict(
            duration=float(info["format"].get("duration") or 0),
            audio=bool(audio),
            width=video.get("width", 0),
            height=video.get("height", 0),
            audio_duration=float(audio.get("duration", 0)),
            video_duration=float(video.get("duration", 0)),
            drift=abs(float(audio.get("start_time", 0)) - float(video.get("start_time", 0))),
        )
    except FileNotFoundError:
        r = subprocess.run([ffmpeg_path(), "-hide_banner", *INPUT, "-i", path], capture_output=True, timeout=12)
        s = r.stderr.decode(errors="replace")
        t = re.search(r"Duration: (\d+):(\d+):([\d.]+)", s)
        size = re.search(r"Video: [^\n]*?\b(\d{2,5})x(\d{2,5})\b", s)
        return dict(
            duration=int(t[1]) * 3600 + int(t[2]) * 60 + float(t[3]) if t else 0,
            audio="Audio: " in s,
            width=int(size[1]) if size else 0,
            height=int(size[2]) if size else 0,
        )
    except (subprocess.SubprocessError, KeyError) as exc:
        raise ValueError("Повреждённый или неподдерживаемый файл") from exc


def inspect(files):
    result = []
    for i, (kind, path, obj) in enumerate(files, 1):
        if kind == "photo":
            with Image.open(path) as im:
                require(im.width * im.height <= 32_000_000, "Фото больше 32 Мп")
                meta = dict(width=im.width, height=im.height, duration=0, audio=False)
        else:
            meta = probe(path)
            require(0 < meta["duration"] <= 86400, "Не удалось определить длительность")
            if kind == "video":
                require(0 < meta["width"] * meta["height"] <= 12_000_000, "Проверь разрешение видео")
        result.append(dict(kind=kind, file=i, id="file" + str(i), **meta))
    return result


def photo(path, edge):
    with Image.open(path) as im:
        require(im.width * im.height <= 32_000_000, "Фото больше 32 Мп")
        im.draft("RGB", (edge, edge))
        im = ImageOps.exif_transpose(im).convert("RGBA")
        im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        return np.array(im)


class Reader:
    """Максимум два соседних кадра на один декодер."""

    def __init__(self, path, edge):
        self.cap = cv.VideoCapture(path, cv.CAP_FFMPEG, [cv.CAP_PROP_N_THREADS, 1])
        require(self.cap.isOpened(), "Не удалось открыть видео")
        self.edge = edge
        self.fps = self.cap.get(cv.CAP_PROP_FPS) or 30
        self.n = max(1, int(self.cap.get(cv.CAP_PROP_FRAME_COUNT)))
        self.pos = 0
        self.cache = {}

    def read(self, index):
        index = max(0, min(index, self.n - 1))
        if index in self.cache:
            return self.cache[index]
        if index < self.pos or index - self.pos > 12:
            self.cap.set(cv.CAP_PROP_POS_FRAMES, index)
            self.pos = index
        while self.pos < index:
            self.cap.grab()
            self.pos += 1
        ok, bgr = self.cap.read()
        require(ok, "Не удалось декодировать кадр " + str(index))
        self.pos += 1
        scale = self.edge / max(bgr.shape[:2])
        if scale < 1:
            bgr = cv.resize(bgr, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
        if len(self.cache) >= 2:
            self.cache.pop(next(iter(self.cache)))
        self.cache[index] = cv.cvtColor(bgr, cv.COLOR_BGR2RGBA)
        return self.cache[index]

    def at(self, t, interp=False):
        ix = t * self.fps
        lo = math.floor(ix + 1e-6)
        img = self.read(lo)
        if interp and ix - lo > 0.001:
            img = cv.addWeighted(img, 1 - (ix - lo), self.read(lo + 1), ix - lo, 0)
        return img

    def clip(self, o, env, interp):
        offset = o.get("offset", 0)
        length = min(max(0, self.n / self.fps - offset), clock(o, env["d"]))
        pos = clock(o, env["t"])
        if o.get("loop") and length:
            pos %= length
        if o.get("reverse"):
            pos = max(0, length - pos - 1 / self.fps)
        return self.at(o.get("freeze", offset + pos), interp)

    def close(self):
        self.cap.release()


def motion(path, duration, box=None, limit=90):
    """Поиск склеек и перемещения области по оптическому потоку с RANSAC."""
    rd = Reader(path, 384)
    last = None
    pts = None
    tiles = []
    cuts = []
    keys = []
    trace = []
    scale = 1
    try:
        end = min(limit, duration)
        step = max(1, round(rd.fps * max(0.1, end / 230)))
        for i in range(0, min(rd.n, math.ceil(end * rd.fps)), step):
            img = rd.read(i)
            h, w = img.shape[:2]
            t = round(i / rd.fps, 4)
            gray = cv.cvtColor(img, cv.COLOR_RGBA2GRAY)
            tiny = cv.resize(img[:, :, :3], (48, 32), interpolation=cv.INTER_AREA)
            if tiles:
                diff = cv.absdiff(tiny, tiles[0]).mean() / 255
                if diff > 0.23 and (not cuts or t - cuts[-1] > 0.24):
                    cuts.append(t)
                trace.append(round(float(diff), 3))
            tiles = [tiny]
            if box is not None:
                if last is None:
                    a, b, c, d = box
                    require(
                        0 <= a < a + c <= 1.00001 and 0 <= b < b + d <= 1.00001, "Нужен box [x,y,w,h] в долях"
                    )
                    center = np.array([(a + c / 2) * w, (b + d / 2) * h])
                    area = np.zeros_like(gray)
                    cv.rectangle(area, (int(a * w), int(b * h)), (int((a + c) * w), int((b + d) * h)), 255, -1)
                    pts = cv.goodFeaturesToTrack(gray, 100, 0.01, 3, mask=area)
                    require(pts is not None and len(pts) >= 3, "В области мало контрастных деталей")
                else:
                    new, status, _ = cv.calcOpticalFlowPyrLK(last, gray, pts, None)
                    valid = status.ravel() > 0
                    if valid.sum() < 3:
                        break
                    mat, inliers = cv.estimateAffinePartial2D(pts[valid], new[valid], method=cv.RANSAC)
                    if mat is None:
                        break
                    center = mat[:, :2] @ center + mat[:, 2]
                    scale *= np.hypot(*mat[0, :2])
                    pts = new[valid][inliers.ravel() > 0]
                    if len(pts) < 3:
                        break
                keys.append(
                    dict(
                        t=t,
                        x=round(float(center[0] / w), 5),
                        y=round(float(center[1] / h), 5),
                        scale=round(float(scale), 5),
                        ease="linear",
                    )
                )
            last = gray
        return dict(cuts=cuts, motion=trace, interval=round(step / rd.fps, 4), keys=keys, analyzed=end)
    finally:
        rd.close()
