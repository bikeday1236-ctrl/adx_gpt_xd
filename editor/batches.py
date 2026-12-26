"""Render a single silent world on its full timeline in isolated, frame-aligned ranges."""

import asyncio
import tempfile
from pathlib import Path

from .legacy import ApiError, ffmpeg, seconds
from .media import probe
from .project import MODES, normalize
from .world3d import standalone

CHUNK = 12


def needed(plan, options):
    return standalone(plan) and options.get("times") is None and seconds(plan.get("duration")) > 15


async def movie(job, files, folder, plan, meta, options):
    plan = normalize(plan, meta)
    start = float(options.get("start", 0))
    end = min(plan["duration"], float(options.get("end") or plan["duration"]))
    if not 0 <= start < end:
        raise ApiError("Выбери диапазон внутри проекта")
    fps = min(int(plan.get("fps", 30)), MODES[plan["mode"]][1], 15 if options.get("preview") else 60)
    count = max(1, round((end - start) * fps))
    segment = fps * CHUNK
    warnings = set()
    target = Path(folder) / "video.mp4"
    with tempfile.TemporaryDirectory(dir=folder) as work:
        parts = []
        for offset in range(0, count, segment):
            stop = min(count, offset + segment)
            opts = dict(options, start=start + offset / fps, end=min(end, start + stop / fps))
            result = await job._run(
                "render", files, work, plan=plan, meta=meta, options=opts, window=(offset, stop, count)
            )
            if result["frames"] != stop - offset or result["fps"] != fps:
                raise ApiError("Количество кадров фрагмента отличается от плана.")
            warnings.update(result["warnings"])
            part = Path(work) / f"part{len(parts)}.mp4"
            Path(result["path"]).replace(part)
            parts.append(part)
        job.status = "Собираю фрагменты в MP4"
        manifest = Path(work) / "parts.txt"
        manifest.write_text("".join(f"file '{part.name}'\n" for part in parts), encoding="ascii")
        inputs = ["-f", "concat", "-safe", "1", "-i", str(manifest), "-an"]
        if not await ffmpeg(*inputs, "-c:v", "copy", "-movflags", "+faststart", str(target), timeout=120):
            raise ApiError("Не удалось объединить части 3D-видео.")
        if target.stat().st_size > 48_000_000:
            job.status = "Сжимаю видео для Telegram"
            rate = str(int(332_000_000 / (count / fps)))
            if not await ffmpeg(
                *inputs,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-threads",
                "2",
                "-b:v",
                rate,
                "-maxrate",
                rate,
                "-bufsize",
                rate,
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(target),
                timeout=480,
            ):
                raise ApiError("Не удалось сжать длинное видео.")
        if not 0 < target.stat().st_size <= 49_000_000:
            raise ApiError("Готовое видео больше 49 МБ.")
        info = await asyncio.to_thread(probe, str(target))
        if abs(info["duration"] - count / fps) > 0.12 + 1 / fps:
            raise ApiError("После склейки длительность видео отличается от проекта.")
        return dict(result, path=str(target), frames=count, warnings=sorted(warnings)[:20])
