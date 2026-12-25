"""Графика, текст, частицы и обмен субтитрами."""

import io
import math
import re

import cairosvg
import cv2 as cv
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .effects import color
from .legacy import clamp, seconds, title_bitmap, validate_svg
from .project import fresh, require


def vector(svg, edge, ss):
    root = validate_svg(svg)
    view = root.get("viewBox", "").replace(",", " ").split()
    a, b = (
        map(float, view[2:])
        if len(view) == 4
        else (float(root.get(k, "512").removesuffix("px")) for k in ("width", "height"))
    )
    require(0 < a <= 100000 and 0 < b <= 100000 and 0.05 <= a / b <= 20, "Проверь viewBox")
    w, h = [max(1, round(z * edge / max(a, b))) for z in (a, b)]
    ss = min(ss, 4096 // max(w, h))
    data = cairosvg.svg2png(bytestring=svg.encode(), output_width=w * ss, output_height=h * ss)
    with Image.open(io.BytesIO(data)) as im:
        return np.array(im.convert("RGBA").resize((w, h), Image.Resampling.LANCZOS))


def text_image(o, w, t, d):
    if not any(
        k in o
        for k in ("font", "align", "spacing", "leading", "typewriter", "karaoke", "gradient", "stroke", "arc")
    ):
        return np.array(title_bitmap(o, w))
    text = o["text"]
    progress = min(1, t / max(0.01, o.get("typewriter", d)))
    fonts = {"mono": "DejaVuSansMono-Bold.ttf", "serif": "DejaVuSerif-Bold.ttf", "regular": "DejaVuSans.ttf"}
    face = fonts.get(o.get("font"), "DejaVuSans-Bold.ttf")
    px = round(w * clamp(o.get("size"), 0.012, 0.3, 0.075))
    gap = clamp(o.get("spacing"), -0.1, 1, 0)
    for size in range(max(8, px), 5, -2):
        font = ImageFont.truetype(face, size)

        def width(s, font=font, size=size):
            return font.getlength(s) + max(len(s) - 1, 0) * gap * size

        lines = []
        for para in text.splitlines():
            line = ""
            for word in para.split():
                if width((line + " " + word).strip()) > 0.91 * w and line:
                    lines.append(line)
                    line = ""
                line = (line + " " + word).strip()
            lines.append(line)
        if len(lines) <= 8 and all(width(row) < 0.94 * w for row in lines):
            break
    else:
        raise ValueError("Раздели текст на более короткие подписи")
    step = round(size * clamp(o.get("leading"), 1, 3, 1.3))
    stroke = round(size * clamp(o.get("stroke"), 0, 0.2, 0.055))
    arc = clamp(o.get("arc"), -0.4, 0.4, 0)
    height = round(step * len(lines) + size + abs(arc) * w)
    require(height <= max(w * 2, 1024), "Слишком высокая надпись")
    image = Image.new("RGBA", (w, height))
    draw = ImageDraw.Draw(image)
    count = round(len(text) * progress) if "typewriter" in o else len(text) + 12
    pos = 0
    idx = -1
    words = text.split()
    karaoke = o.get("karaoke")
    active = (
        sum(v <= t for v in karaoke) - 1 if isinstance(karaoke, list) else int(len(words) * min(0.999, t / d))
    )
    for i, line in enumerate(lines):
        start = {"left": w * 0.035, "right": w * 0.965 - width(line)}.get(o.get("align"), (w - width(line)) / 2)
        y = round(size * 0.5 + step * (i + 0.5) + max(0, -arc * w))
        x = start
        for j, ch in enumerate(line):
            if ch != " " and (j == 0 or line[j - 1] == " "):
                idx += 1
            if pos < count:
                c = color(o.get("highlight"), "#67FFC7") if karaoke and idx == active else color(o.get("color"))
                draw.text(
                    (x, y + arc * w * (2 * x / w - 1) ** 2),
                    ch,
                    font=font,
                    anchor="lm",
                    fill=c,
                    stroke_width=stroke,
                    stroke_fill=color(o.get("stroke_color"), "#10131C"),
                )
            pos += 1
            x += font.getlength(ch) + gap * size
        pos += 1
    arr = np.array(image)
    if o.get("gradient"):
        a, b = map(color, o["gradient"])
        ramp = np.linspace(a, b, height)[:, None, :]
        arr[:, :, :3] = np.where(
            (arr[:, :, :3] == color(o.get("color"))).all(axis=2, keepdims=True), ramp, arr[:, :, :3]
        )
    return arr


def particles(o, w, h, t):
    mode = o["particles"]
    rng = np.random.default_rng(abs(int(o.get("seed", 7))))
    out = np.zeros((h, w, 4), np.uint8)
    for i in range(int(clamp(o.get("count"), 1, 1200, 120))):
        x, y, z, a = rng.random(4)
        v = (0.4 + 0.8 * z) * clamp(o.get("speed"), 0.01, 8, 1)
        r = max(1, round(w / 480 * (0.3 + z) * clamp(o.get("radius"), 0.1, 12, 1)))
        cx = round(w * ((x + t * clamp(o.get("wind"), -2, 2, 0.04)) % 1))
        cy = round(h * ((y + t * 0.25 * v) % 1))
        c = (
            *color(o.get("color"), "#FFAE40" if mode in ("fire", "sparks") else "#D8ECFF"),
            round(90 + 150 * z),
        )
        if mode == "rain":
            cy = round(h * ((y + t * v) % 1))
            cv.line(out, (cx, cy), (cx - r * 2, cy + round(h * 0.045 * z)), c, r, cv.LINE_AA)
        elif mode in ("sparks", "fire"):
            age = (t * v + y) % 1
            cx = round(w * (0.5 + (x - 0.5) * age * 0.6))
            cy = round(h * (0.98 - (0.7 + z) * age + (0.1 if mode == "fire" else 1.05) * age**2))
            cv.circle(out, (cx, cy), r, c[:3] + (round(c[3] * (1 - age)),), -1, cv.LINE_AA)
        elif mode == "bounce":
            age = (t * v + y) % 2
            cv.circle(out, (cx, round(h * (0.15 + 0.75 * (age - 1) ** 2))), r, c, -1, cv.LINE_AA)
        elif mode == "stars":
            cv.circle(
                out,
                (round(x * w), round(y * h)),
                r,
                c[:3] + (round(145 + 100 * math.sin(5 * t + a * 9)),),
                -1,
                cv.LINE_AA,
            )
        else:
            cv.circle(out, (cx + round(math.sin(t * 2 + a * 6) * 10), cy), r, c, -1, cv.LINE_AA)
    return out


def visualizer(o, w, h, bands):
    out = np.zeros((h, w, 4), "uint8")
    for i, amp in enumerate(np.interp(np.linspace(0, 5, 32), np.arange(6), bands)):
        x = int((i + 0.5) * w / 32)
        v = int(0.4 * amp * h)
        cv.line(
            out,
            (x, h // 2 - v),
            (x, h // 2 + v),
            (*color(o.get("color"), "#67FFC7"), 245),
            max(1, w // 52),
            cv.LINE_AA,
        )
    return out


def subtitles(text):
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        match = re.search(r"([\d:.,]+)\s+-->\s+([\d:.,]+)[^\n]*\n(.+)", block, re.S)
        if match:
            cues.append(match.groups())
        else:
            for line in block.splitlines():
                if line.startswith("Dialogue:"):
                    fields = line.split(",", 9)
                    cues.append((fields[1], fields[2], re.sub(r"\{.*?\}", "", fields[9]).replace("\\N", "\n")))
    require(0 < len(cues) <= 60, "Нужны 1–60 реплик SRT или ASS")
    return [
        dict(
            id=fresh("sub"),
            text=s.strip(),
            start=seconds(a),
            end=seconds(b),
            size=0.05,
            y=0.84,
            style="box",
            track=100,
            subtitle=True,
        )
        for a, b, s in cues
    ]


def export_subtitles(p, ass=False):
    def stamp(t):
        rate = 100 if ass else 1000
        s, rem = divmod(round(t * rate), rate)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02}:{s:02}.{rem:02}" if ass else f"{h:02}:{m:02}:{s:02},{rem:03}"

    body = (
        """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,44,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,0,0,0,0,100,100,0,0,1,2,0,2,24,24,38,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        if ass
        else ""
    )
    lines = sorted((l for l in p["layers"] if "text" in l), key=lambda l: l["start"])
    for i, o in enumerate(lines, 1):
        a, b = map(stamp, (o["start"], o["end"]))
        s = o["text"]
        if ass:
            body += f"Dialogue: 0,{a},{b},Default,,0,0,0,," + s.replace("\n", "\\N") + "\n"
        else:
            body += f"{i}\n{a} --> {b}\n{s}\n\n"
    return body
