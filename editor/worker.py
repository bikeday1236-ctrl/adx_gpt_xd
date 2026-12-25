"""Изолированный по ресурсам процесс. В командной строке нет аргументов модели."""

import json
import os
import sys


def run(job):
    if sys.platform.startswith("linux"):
        import resource

        limit = 3072 * 1024**2
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        resource.setrlimit(resource.RLIMIT_CPU, (480, 490))
        resource.setrlimit(resource.RLIMIT_FSIZE, (512 * 1024**2, 512 * 1024**2))
    from .audio import analyze
    from .media import Reader, inspect, motion, photo
    from .project import require
    from .quality import contact
    from .renderer import render

    files = job["files"]
    folder = job["folder"]
    op = job["op"]
    if op == "inspect":
        return inspect(files)
    if op == "render":

        def tick(v):
            print(json.dumps({"progress": v}), flush=True)

        return render(job["plan"], files, folder, meta=job["meta"], progress=tick, **job["options"])
    idx = int(job["file"]) - 1
    require(0 <= idx < len(files), "Проверь номер исходника")
    kind, path, _ = files[idx]
    meta = job["meta"][idx]
    d = meta["duration"]
    if op == "analyze":
        data = {}
        if kind == "video":
            data.update(motion(path, d, job.get("box")))
        if meta["audio"] and not job.get("box"):
            data.update(analyze(path, d))
        return data
    if op == "frames":
        if kind == "photo":
            frames = [(0, photo(path, 480))]
        else:
            require(kind == "video", "Нужен визуальный источник")
            times = job.get("times") or [d * (i + 0.5) / 6 for i in range(6)]
            require(1 <= len(times) <= 9 and all(0 <= t < d for t in times), "Проверь секунды кадров")
            rd = Reader(path, 480)
            try:
                frames = [(t, rd.at(t)) for t in times]
            finally:
                rd.close()
        return {"path": contact(frames, os.path.join(folder, "source.jpg"))}
    raise ValueError("Нет такой задачи")


if __name__ == "__main__":
    try:
        result = run(json.load(sys.stdin))
        print(json.dumps({"result": result}, ensure_ascii=False, allow_nan=False))
    except Exception as exc:
        from .legacy import ApiError

        reason = (
            str(exc)[:280]
            if isinstance(exc, (ApiError, ValueError))
            else "Проверь параметры и ресурсы. Ошибка " + type(exc).__name__
        )
        print(json.dumps({"error": reason}, ensure_ascii=False))
