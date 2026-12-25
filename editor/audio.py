"""Ограниченный по длительности PCM-микс и огибающие для анимации."""

import numpy as np

from .media import INPUT, ff
from .motion import clock
from .project import require


def decode(path, rate, start, duration, filters="anull", channels=2):
    raw = ff(
        *INPUT,
        "-ss",
        start,
        "-i",
        path,
        "-t",
        duration,
        "-map",
        "0:a:0",
        "-af",
        filters,
        "-ar",
        rate,
        "-ac",
        channels,
        "-f",
        "f32le",
        "pipe:1",
    )
    return np.frombuffer(raw, dtype="<f4").reshape(-1, channels)


def features(samples, rate):
    mono = samples.mean(axis=1)
    step = rate // 50
    rows = []
    win = np.hanning(step * 2)
    freq = np.fft.rfftfreq(len(win), 1 / rate)
    prev = 0
    for i in range(0, len(mono), step):
        chunk = mono[i : i + 2 * step]
        if len(chunk) < 2 * step:
            chunk = np.pad(chunk, (0, 2 * step - len(chunk)))
        s = abs(np.fft.rfft(chunk * win))
        # Отсекаем шум округления стационарного тона до нормализации.
        flux = np.maximum(0, s - prev).sum()
        if flux < 0.025 * s.sum() or len(mono) - i < len(win):
            flux = 0
        rows.append(
            [
                flux,
                s[freq <= 170].sum(),
                np.sqrt(np.mean(chunk**2)),
                *[
                    s[(freq >= a) & (freq < b)].mean()
                    for a, b in [(20, 100), (100, 250), (250, 500), (500, 1200), (1200, 2500), (2500, 3900)]
                ],
            ]
        )
        prev = s
    arr = np.array(rows or [[0] * 9], dtype="f")
    maxima = np.percentile(arr, 98, axis=0)
    maxima[1:] = np.maximum(maxima[1:], arr[:, 2].max() * np.array([step * 0.04, 0, *([step * 0.002] * 6)]))
    arr = np.clip(arr / np.maximum(1e-6, maxima), 0, 1)
    flux = arr[:, 0].copy()
    arr[:, 0] = 0
    beats = []
    for i, v in enumerate(flux):
        region = flux[max(0, i - 10) : i + 11]
        if (
            v > 0.18
            and v > np.median(region) * 1.5 + 0.05
            and v == max(flux[max(0, i - 3) : i + 4])
            and (not beats or i - beats[-1] >= 10)
        ):
            beats.append(i)
            n = min(10, len(arr) - i)
            arr[i : i + n, 0] = np.exp(-np.arange(n) / 3)
    bpm = round(3000 / float(np.median(np.diff(beats))), 1) if len(beats) >= 3 else None
    return arr, dict(
        beats=[i / 50 for i in beats], bpm=bpm, bands=np.round(arr[:, 3:].mean(axis=0), 3).tolist()
    )


def analyze(path, duration):
    raw = decode(path, 12000, 0, min(90, duration), channels=1)
    require(len(raw) > 0, "Нет звука")
    return features(raw, 12000)[1]


def filters(o, rate):
    def f(k, default, lo, hi):
        return float(np.clip(float(o.get(k, default)), lo, hi))

    pitch = 2 ** (f("pitch", 0, -12, 12) / 12)
    speed = 1 if o.get("ramp") else o.get("speed", 1)
    chain = [f"aresample={rate}"]
    if pitch != 1:
        chain.extend([f"asetrate={round(rate * pitch)}", f"aresample={rate}"])
    ratio = speed / pitch
    while ratio < 0.5:
        chain.append("atempo=0.5")
        ratio *= 2
    while ratio > 2:
        chain.append("atempo=2")
        ratio /= 2
    if ratio != 1:
        chain.append(f"atempo={ratio}")
    if o.get("denoise"):
        chain.append("afftdn=nf=-28")
    for k, center in [("low", 100), ("mid", 1200), ("high", 6500)]:
        if k in o:
            chain.append(f"equalizer=f={center}:t=q:w=1:g={f(k, 0, -18, 18)}")
    if o.get("compress"):
        chain.append("acompressor=threshold=0.1:ratio=3:attack=5:release=90")
    if o.get("echo"):
        chain.append("aecho=0.8:0.65:230:0.4")
    if o.get("reverb"):
        chain.append("aecho=0.8:0.65:31|47|71|107:0.35|0.28|0.22|0.16")
    return ",".join(chain)


def track(o, files, meta, rate):
    n = round((o["end"] - o["start"]) * rate)
    start = o.get("phase", 0)
    span = o.get("span", n / rate)
    times = np.arange(n, dtype=np.float64) / rate + start
    if "tone" in o:
        hz = np.clip(float(o["tone"]), 20, 10000)
        v = np.sin(2 * np.pi * (hz * times + 0.5 * float(o.get("sweep", 0)) * times**2)).astype("f") * 0.38
        if o.get("instrument") == "motor":
            # Harmonics of the engine firing rate with a soft pitch dip on each gear change.
            phase = 2 * np.pi * hz * times - 7 * np.sin(4 * times) + 0.1 * np.sin(39 * times)
            v = (
                0.21 * np.sin(phase)
                + 0.11 * np.sin(2 * phase)
                + 0.06 * np.sin(3 * phase)
                + 0.04 * np.cos(4.5 * phase)
            ) * (0.84 + 0.16 * np.sin(4 * times))
            # Interpolate deterministic noise at two sample rates for tyre and wind sounds.
            rng = np.random.default_rng(7)
            for rate_hz, level in [(460, 0.072), (4200, 0.023)]:
                pos = (times - start) * rate_hz
                knots = np.arange(int(pos[-1]) + 2) if n else np.arange(1)
                v += level * np.interp(pos, knots, rng.normal(size=len(knots)))
            v = v.astype("f")
        v *= np.exp(-float(np.clip(o.get("decay", 0), 0, 100)) * times)
        data = np.repeat(v[:, None], 2, axis=1)
    else:
        i = o["file"] - 1
        require(meta[i]["audio"], "Нет звука в файле №" + str(i + 1))
        offset = o.get("offset", 0)
        speed = 1 if o.get("ramp") else o.get("speed", 1)
        length = min(meta[i]["duration"] - offset, clock(o, span))
        # Выход -t применяется после фильтров. Ограничиваем чтение до полезного участка.
        af = f"atrim=duration={length},asetpts=PTS-STARTPTS," + filters(o, rate)
        raw = decode(files[i][1], rate, offset, min(91, length / speed + 0.5), af)
        require(len(raw) > 0, "Пустая аудиодорожка")
        if o.get("reverse"):
            raw = raw[::-1]
        if o.get("ramp"):
            knots = np.linspace(0, span, max(2, round(span * 200)))
            indices = np.interp(times, knots, [clock(o, t) * rate for t in knots])
            if o.get("loop"):
                indices %= min(len(raw), length * rate)
            data = np.column_stack(
                [np.interp(indices, np.arange(len(raw)), ch, right=0) for ch in raw.T]
            ).astype("f")
        else:
            idx = np.arange(n) + round(start * rate)
            if o.get("loop"):
                idx %= len(raw)
            data = raw[np.minimum(idx, len(raw) - 1)].copy()
            data[idx >= len(raw)] = 0
    if o.get("normalize"):
        data *= 0.92 / max(0.001, np.abs(data).max(initial=0))
    points = [(0, o.get("volume", 1))] + [(k["t"], k["volume"]) for k in o.get("keys", []) if "volume" in k]
    gain = np.clip(np.interp(times, *zip(*points)), 0, 3)
    for key, t in [("audio_in", times), ("audio_out", span - times)]:
        if o.get(key):
            gain *= np.clip(t / o[key], 0, 1)
    data *= gain[:, None]
    return data


def mix(p, files, meta, rate):
    silent = p.get("mute") or p.get("output") == "gif"
    rows = [o for o in p["layers"] if "file" in o and meta[o["file"] - 1]["audio"] and "freeze" not in o] + p[
        "audio"
    ]
    rows = [o for o in rows if not o.get("mute") and (o.get("volume", 1) or o.get("keys"))]
    if not rows or silent:
        return None, np.zeros((1, 9)), {}
    n = round(p["duration"] * rate)
    bus = np.zeros((n, 2), "f")
    voice = np.zeros(n, "f")
    for o in sorted(rows, key=lambda x: not x.get("voice", False)):
        pcm = track(o, files, meta, rate)
        start = round(o["start"] * rate)
        pcm = pcm[: n - start]
        sl = slice(start, start + len(pcm))
        if o.get("voice"):
            step = rate // 50
            peaks = np.maximum.reduceat(abs(pcm).max(axis=1), np.arange(0, len(pcm), step)) if len(pcm) else []
            v = 0
            env = []
            for x in peaks:
                v = max(v * 0.90, min(1, x * 8))
                env.append(v)
            if env:
                voice[sl] = np.maximum(
                    voice[sl], np.interp(np.arange(len(pcm)) / step, np.arange(len(env)), env)
                )
        elif o.get("duck"):
            pcm *= 1 - voice[sl, None] * float(np.clip(o["duck"], 0, 1))
        bus[sl] += pcm
    bus *= min(1, 0.97 / max(0.001, float(abs(bus).max())))
    arr, info = features(bus, rate)
    return bus, arr, info
