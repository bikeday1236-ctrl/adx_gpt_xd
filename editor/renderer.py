"""Потоковый CPU-рендер. Кадры не накапливаются в памяти."""

import os
import subprocess
from collections import OrderedDict
from contextlib import closing

import cv2 as cv
import numpy as np
from PIL import Image

from . import world3d
from .animation import animated_svg
from .audio import mix
from .cache import DraftCache
from .effects import blend, chain, color, lerp, mask, prepare, soft, transition, warp
from .expressions import context
from .graphics import particles, text_image, vector, visualizer
from .legacy import SIZES, close_process, ffmpeg_path
from .media import Reader, ff, inspect, photo
from .motion import clock, param, transform
from .project import MODES, normalize, require
from .quality import Monitor, check_file, contact


class Engine:
    def __init__(self, p, files, meta, preview=False):
        self.plan = p
        self.files = files
        self.meta = meta
        self.check = Monitor()
        edge, maxfps, self.crf, self.ss = MODES[p["mode"]]
        still = p.get("output") == "png"
        if still and p["mode"] != "FAST":
            edge = 1920
        if world3d.standalone(p) and p["duration"] > 60 and p["mode"] == "NORMAL":
            edge = 960
        if preview:
            edge = 480 if p["mode"] == "FAST" or len(p["layers"]) > 12 else 640
            maxfps = 15
            self.crf = 25
            self.ss = 1
        self.edge = edge
        self.fps = min(maxfps, int(p.get("fps", 30)))
        dims = SIZES[p.get("format", "vertical")]
        self.w, self.h = [round(v * edge / max(dims) / 2) * 2 for v in dims]
        self.rate = 24000 if preview or p["mode"] == "FAST" else 48000
        self.bus, self.signals, self.analysis = mix(p, files, meta, self.rate)
        self.history = {}
        self.cache = OrderedDict()
        self.readers = OrderedDict()
        self.preview = preview
        self.t = 0
        self.alpha = still and p.get("transparent", True)

    def cached(self, key, create):
        if key in self.cache:
            self.cache.move_to_end(key)
        else:
            self.cache[key] = create()
            while len(self.cache) > 1 and sum(a.nbytes for a in self.cache.values()) > 96 * 1024**2:
                self.cache.popitem(last=False)
        return self.cache[key]

    def photo(self, f):
        return self.cached(("photo", f), lambda: photo(self.files[f - 1][1], self.edge))

    def close(self):
        for rd in self.readers.values():
            rd.close()
        self.cache.clear()
        self.history.clear()
        self.readers.clear()

    def env(self, t, d):
        return context(t, d, self.fps, self.w, self.h, tuple(self.signal[:3]), self.plan.get("seed", 1))

    def source(self, o, env, key):
        t = env["t"]
        w, h = self.w, self.h
        if "world3d" in o:

            def empty():
                if self.sample:
                    self.check.warn(o["id"] + " пустой кадр 3D", self.t)

            return world3d.frame(o["world3d"], w, h, env["p"], on_empty=empty)
        if "scene" in o:
            child = self.plan["scenes"][o["scene"]]
            u = clock(o, t) + o.get("offset", 0)
            if o.get("loop"):
                u %= child["duration"]
            return self.scene(child, min(child["duration"] - 1e-6, u), key)
        if o.get("svg_tracks"):
            return vector(animated_svg(o, env), self.edge, self.ss)
        if "particles" in o:
            return particles(o, w, h, t)
        if "visualizer" in o:
            return visualizer(o, w, h, self.signal[3:])
        if "file" in o and self.meta[o["file"] - 1]["kind"] == "video":
            if key not in self.readers:
                if len(self.readers) >= 5:
                    self.readers.popitem(last=False)[1].close()
                self.readers[key] = Reader(self.files[o["file"] - 1][1], self.edge)
            self.readers.move_to_end(key)
            return self.readers[key].clip(o, env, o.get("interpolate", self.ss > 1))

        def make():
            if "solid" in o:
                arr = np.empty((h, w, 4), "uint8")
                arr[:] = (*color(o["solid"]), 255)
                return arr
            if "svg" in o:
                return vector(o["svg"], self.edge, self.ss)
            if "text" in o:
                return text_image(o, w, t, env["d"])
            return self.photo(o["file"])

        if "typewriter" in o or "karaoke" in o:
            return make()
        return self.cached(("raw", o["id"]), make)

    def scene(self, root, t, prefix):
        w, h = self.w, self.h
        d = root["duration"]
        transparent = self.alpha if root is self.plan else root.get("transparent", True)
        canvas = np.empty((h, w, 4), "uint8")
        canvas[:] = (*color(root.get("background"), "#101018"), 0 if transparent else 255)
        active = {o["id"]: o for o in root["layers"] if o["start"] <= t + 1e-8 and t < o["end"] - 1e-8}

        def local(o):
            return self.env(max(0, t - o["start"]) + o.get("phase", 0), o.get("span", o["end"] - o["start"]))

        def parents(o):
            matrix = np.eye(3)
            opacity = 1
            while o.get("parent"):
                o = active.get(o["parent"])
                if not o:
                    return matrix, 0
                m, a = transform(o, local(o), w, h, w, h)
                matrix = m @ matrix
                opacity *= a
            return matrix, opacity

        def track(o):
            return param(o, "track", local(o), 0)

        for o in sorted(active.values(), key=track):
            if "group" in o:
                continue
            key = prefix + "/" + o["id"]
            env = local(o)
            parent, opacity = parents(o)
            if not opacity:
                continue
            if o.get("adjustment"):
                result, pose = chain(canvas, o, env, self.history, key, self.photo)
                m, a = transform(o, env, w, h, w, h, pose)
                amount = opacity * a
                if o.get("mask"):
                    amount = amount * mask(canvas, o["mask"], env, self.photo).astype("f") / 255
                canvas = lerp(canvas, warp(result, parent @ m, w, h, True), amount)
                continue
            src = self.source(o, env, key)
            # A plain 3D frame is already opaque and canvas-sized.
            if "world3d" in o and set(o) <= {"world3d", "id", "start", "end", "span", "phase"}:
                canvas = src
                continue

            def prepared(src=src, o=o, env=env, key=key):
                return prepare(src, o, env, self.photo, self.history, key)

            fixed = (
                "svg" in o
                or "solid" in o
                or "text" in o
                and not ("typewriter" in o or "karaoke" in o)
                or "file" in o
                and self.meta[o["file"] - 1]["kind"] == "photo"
            )
            src = (
                self.cached(("matte", o["id"]), prepared)
                if fixed and not o.get("mask") and not o.get("svg_tracks")
                else prepared()
            )
            src, pose = chain(src, o, env, self.history, key, self.photo)
            sh, sw = src.shape[:2]
            m, a = transform(o, env, w, h, sw, sh, pose)
            if a <= 0:
                continue
            fg = warp(src, parent @ m, w, h)
            if self.sample and not (o.get("typewriter") and env["t"] < 0.1):
                self.check.layer(o, fg, canvas, self.t)
            base = canvas
            if o.get("shadow"):
                shadow = np.zeros_like(fg)
                shadow[:, :, 3] = cv.warpAffine(
                    soft(fg[:, :, 3], w * 0.009), np.float32([[1, 0, w * 0.009], [0, 1, h * 0.015]]), (w, h)
                )
                base = blend(base, shadow, 0.48 * a * opacity)
            composite = blend(base, fg, a * opacity, o.get("blend", "normal"))
            enter = o.get("transition_seconds", 0.4)
            kind = o.get("transition")
            if kind and kind not in ("fade", "pop", "slide") and env["t"] < enter:
                composite = transition(
                    canvas, composite, kind, env["t"] / enter, {**env, "d": enter}, o.get("transition_code")
                )
            canvas = composite
        env = self.env(t, d)
        canvas, pose = chain(canvas, root, env, self.history, prefix, self.photo)
        if root.get("camera") or pose:
            m, a = transform(root.get("camera", {}), env, w, h, w, h, pose)
            canvas = warp(canvas, m, w, h, True)
            if a < 1:
                canvas = canvas.copy()
                canvas[:, :, :3] = canvas[:, :, :3] * a
        return canvas

    def frame(self, t, check=True):
        self.sample = check
        self.t = t
        self.signal = self.signals[min(int(t * 50), len(self.signals) - 1)]
        result = self.scene(self.plan, t, "root")
        if check:
            self.check.frame(result, t, self.alpha)
        while sum(v.nbytes for v in self.history.values()) > 96 * 1024**2:
            self.history.pop(next(iter(self.history)))
        return result


def encoder_args(engine, out):
    return [
        ffmpeg_path(),
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{engine.w}x{engine.h}",
        "-r",
        str(engine.fps),
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        str(engine.crf),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        out,
    ]


def render(plan, files, folder, preview=False, start=0, end=None, times=None, progress=None, meta=None):
    cv.setNumThreads(1)
    meta = inspect(files) if meta is None else meta
    p = normalize(plan, meta)
    still = p.get("output") == "png"
    start = float(p.get("at", start)) if still and not times else float(start)
    end = p["duration"] if end is None else min(p["duration"], float(end))
    require(0 <= start < end, "Выбери диапазон внутри проекта")
    if times is not None:
        require(
            1 <= len(times) <= 9 and all(0 <= t < p["duration"] for t in times),
            "Нужно 1–9 времён внутри проекта",
        )
    with closing(Engine(p, files, meta, preview or times is not None)) as eng:
        fps = eng.fps
        n = 1 if still else max(1, round((end - start) * fps))
        issues = eng.check.issues
        target = os.path.join(folder, "frame.png" if still else "video.mp4")
        cache = DraftCache(folder, p, files, eng) if preview or times is not None else None
        if times is not None:
            frames = [(t, cache.frame(t, True)) for t in sorted(times)]
            target = contact(frames, os.path.join(folder, "sheet.jpg"))
        elif still:
            Image.fromarray(eng.frame(start)).save(target)
            check_file(target, 0, fps, False, issues)
        else:
            require(n * eng.w * eng.h <= 3_000_000_000, "Снизь FPS, качество или длительность")
            raw = os.path.join(folder, "raw.mp4")
            proc = subprocess.Popen(encoder_args(eng, raw), stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                for i in range(n):
                    check = i % max(1, fps // (8 if eng.ss > 1 else 3)) == 0 or i == n - 1
                    frame = cache.frame(start + i / fps, check) if cache else eng.frame(start + i / fps, check)
                    proc.stdin.write(np.ascontiguousarray(frame).data)
                    if progress and i % max(1, n // 50) == 0:
                        progress(round((i + 1) * 94 / n))
                proc.stdin.close()
                require(proc.wait(timeout=40) == 0, "Ошибка кодирования")
            finally:
                close_process(proc)
            if eng.bus is not None:
                samples = eng.bus[round(start * eng.rate) : round(end * eng.rate)]
                pcm = os.path.join(folder, "sound.pcm")
                samples.astype("<f4").tofile(pcm)
                ff(
                    "-i",
                    raw,
                    "-f",
                    "f32le",
                    "-ar",
                    eng.rate,
                    "-ac",
                    2,
                    "-i",
                    pcm,
                    "-map",
                    "0:v",
                    "-map",
                    "1:a",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-movflags",
                    "+faststart",
                    "-af",
                    "apad",
                    "-t",
                    n / fps,
                    target,
                )
            else:
                os.replace(raw, target)
            if os.stat(target).st_size > 48_000_000:
                smaller = os.path.join(folder, "compact.mp4")
                ff(
                    "-i",
                    target,
                    "-vf",
                    "scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2",
                    "-c:v",
                    "libx264",
                    "-threads",
                    "2",
                    "-b:v",
                    int(340000000 / (n / fps)),
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                    smaller,
                    timeout=160,
                )
                target = smaller
            check_file(target, n / fps, fps, eng.bus is not None, issues)
            if p.get("output") == "gif" and not preview:
                gif = os.path.join(folder, "animation.gif")
                for edge in (640, 400):
                    vf = f"fps=15,scale={edge}:{edge}:force_original_aspect_ratio=decrease,split[a][b];[a]palettegen=stats_mode=single[pal];[b][pal]paletteuse=new=1"
                    ff("-i", target, "-vf", vf, "-loop", 0, "-fs", "49000000", gif, timeout=120)
                    if os.stat(gif).st_size < 48_000_000:
                        break
                require(os.stat(gif).st_size < 48_000_000, "Сократи GIF")
                target = gif
        require(0 < os.stat(target).st_size <= 49_000_000, "Слишком большой файл")
        return dict(
            path=target,
            still_frames=bool(
                times
                and len(times) > 1
                and all(cv.absdiff(frames[0][1], frame).mean() < 0.10 for _, frame in frames[1:])
            ),
            cache_hits=cache.hits if cache else 0,
            warnings=sorted(issues),
            audio=eng.analysis,
            frames=len(times) if times else n,
            fps=fps,
            size=[eng.w, eng.h],
        )
