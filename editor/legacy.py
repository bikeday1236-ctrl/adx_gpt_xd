"""Совместимость с timeline v1 и общие функции обработки медиа."""

import ast
import asyncio
import io
import logging
import math
import os
import re
import shutil
import subprocess
import time
from contextlib import ExitStack

log = logging.getLogger("adhgpt")


class ApiError(Exception):
    def __init__(self, text: str, status: int | None = None):
        super().__init__(text)
        self.status = status


media_lock = asyncio.Semaphore(1)  # ffmpeg по одному, чтобы хватило памяти


def ffmpeg_path() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        found = shutil.which("ffmpeg")
        if not found:
            raise ApiError("Не установлен ffmpeg: добавь imageio-ffmpeg в requirements.txt")
        return found


async def ffmpeg(*args: str, timeout: int = 60) -> bool:
    async with media_lock:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg_path(),
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-filter_threads",
            "2",
            "-filter_complex_threads",
            "2",
            *args,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, errors = await asyncio.wait_for(proc.communicate(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            if isinstance(exc, asyncio.CancelledError):
                raise
            log.warning("FFmpeg: тайм-аут %s с", timeout)
            return False
        if proc.returncode and "-vn" not in args and "null" not in args:
            log.debug("FFmpeg: %s", errors[-500:].decode(errors="replace"))
        return proc.returncode == 0


async def as_gif(path: str, folder: str) -> str:
    out = os.path.join(folder, "animation.gif")
    # Отдельная палитра на каждый кадр: не держим всю анимацию в памяти.
    for size, fps in ((640, 15), (420, 10)):
        graph = (
            f"fps={fps},scale={size}:{size}:force_original_aspect_ratio=decrease:flags=lanczos,"
            "split[a][b];[a]palettegen=stats_mode=single[p];[b][p]paletteuse=new=1:dither=bayer"
        )
        if await ffmpeg("-i", path, "-an", "-vf", graph, "-loop", "0", "-fs", "49000000", out, timeout=180):
            if 0 < os.path.getsize(out) < 48_000_000:
                return out
    raise ApiError("GIF слишком большой или не собрался. Попробуй сократить ролик или выбрать MP4.")


def validate_svg(svg):
    from defusedxml.ElementTree import fromstring

    root = fromstring(svg, forbid_dtd=True)
    if root.tag.split("}")[-1].lower() != "svg":
        raise ValueError("Корневой тег должен быть svg")
    for i, element in enumerate(root.iter()):
        tag = element.tag.split("}")[-1].lower()
        if i > 3500 or tag in ("image", "script", "foreignobject", "style", "filter", "use", "feimage"):
            raise ValueError("Слишком много элементов или запрещённый SVG-тег: " + tag)
        for k, v in element.attrib.items():
            if k.split("}")[-1].lower() in ("href", "src", "base") or re.search(r"url\s*\(\s*(?!#)", v, re.I):
                raise ValueError("Используй только локальные градиенты url(#id), без ссылок и use.")
    return root


def render_svg(svg: str, target=None, alpha=False) -> bytes:
    import cairosvg

    root = validate_svg(svg)
    vals = re.split(r"[\s,]+", root.get("viewBox", "").strip())
    if len(vals) == 4:
        w, h = map(float, vals[2:])
    else:
        w, h = (float(root.get(k, "1024").removesuffix("px")) for k in ("width", "height"))
    if not (0 < w <= 100000 and 0 < h <= 100000 and 0.2 <= w / h <= 5):
        raise ValueError("Проверь пропорции viewBox")
    if target and abs((w / h) / (target[0] / target[1]) - 1) > 0.01:
        raise ValueError(f"Нужны пропорции {target[0]}:{target[1]}. Адаптируй композицию и viewBox.")
    factor = 2048 / max(w, h)
    png = cairosvg.svg2png(
        bytestring=svg.encode(), output_width=round(w * factor), output_height=round(h * factor)
    )
    from PIL import Image

    with Image.open(io.BytesIO(png)) as img:
        if alpha and ("A" not in img.getbands() or img.getchannel("A").getextrema()[0] > 0):
            raise ValueError("Фон непрозрачный. Удали фоновую заливку и оставь прозрачные поля.")
        if all(lo == hi for lo, hi in img.getextrema()):
            raise ValueError("На рендере один цвет. Проверь порядок слоёв и координаты объектов.")
    return png


def clamp(value, low: float, high: float, default: float) -> float:
    try:
        x = float(value)
        return min(max(x, low), high) if math.isfinite(x) else default
    except (TypeError, ValueError, OverflowError):
        return default


SIZES = {"vertical": (720, 1280), "square": (960, 960), "horizontal": (1280, 720)}


def rgb_hex(value, default):
    return value if isinstance(value, str) and re.fullmatch("#[0-9a-fA-F]{6}", value) else default


def title_bitmap(item, w):
    from PIL import Image, ImageDraw, ImageFont

    text = str(item.get("text") or "")[:180].strip()
    if not text:
        raise ApiError("Надпись не должна быть пустой.")
    size = round(w * clamp(item.get("size"), 0.03, 0.20, 0.078))
    style = item.get("style", "outline")
    color = rgb_hex(item.get("color"), "#FFDF52" if style == "accent" else "#FFFFFF")
    for name in (
        os.getenv("BOT_FONT"),
        "DejaVuSans-Bold.ttf",
        "arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ):
        if name:
            try:
                ImageFont.truetype(name, 20)
                break
            except OSError:
                pass
    else:
        raise ApiError("Установи шрифт DejaVu Sans или укажи путь к TTF в BOT_FONT.")
    for px in range(max(10, size), 6, -2):
        font = ImageFont.truetype(name, px)
        lines = []
        for paragraph in text.splitlines():
            row = ""
            for word in paragraph.split():
                full = (row + " " + word).strip()
                if row and font.getlength(full) > 0.85 * w:
                    lines.append(row)
                    row = ""
                row = (row + " " + word).strip()
            lines.append(row)
        if len(lines) <= 4 and max(map(font.getlength, lines), default=0) <= 0.85 * w:
            break
    if any(font.getlength(line) > 0.9 * w for line in lines) or len(lines) > 5:
        raise ApiError("Слишком длинная надпись. Раздели её на короткие фразы.")
    stroke = 0 if style in ("box", "clean") else max(1, round(px * 0.065))
    height = round(px * (1.3 * len(lines) + 0.65))
    image = Image.new("RGBA", (w, height))
    draw = ImageDraw.Draw(image)
    if style == "box":
        half = max(map(font.getlength, lines)) / 2 + px * 0.45
        draw.rounded_rectangle(
            (w / 2 - half, 1, w / 2 + half, height - 1), radius=px * 0.28, fill=(9, 12, 22, 205)
        )
    for i, line in enumerate(lines):
        draw.text(
            (w / 2, px * (1.3 * i + 0.92)),
            line,
            fill=color,
            font=font,
            anchor="mm",
            stroke_width=stroke,
            stroke_fill="#11131B",
        )
    return image


def tempo(speed):
    return f"atempo=2,atempo={speed / 2}" if speed > 2 else f"atempo={speed}"


async def video_length(path, file):
    # Telegram может округлять длительность до секунд, у документа её вообще нет.
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_path(),
        "-nostdin",
        "-hide_banner",
        "-i",
        path,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, info = await asyncio.wait_for(proc.communicate(), 10)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        info = b""
    m = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", info)
    if m:
        return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    return getattr(file, "duration", 0) or 0


def file_at(files: list, number) -> tuple:
    try:
        index = int(number) - 1
    except (TypeError, ValueError, OverflowError):
        index = -1
    if not 0 <= index < len(files):
        raise ApiError(f"Нет файла №{number}, всего файлов: {len(files)}.")
    return files[index]


async def has_audio(path: str) -> bool:
    return await ffmpeg("-i", path, "-map", "0:a:0", "-t", "0.1", "-f", "null", "-")


FX_NAMES = (
    "shake",
    "impact",
    "flash",
    "glitch",
    "zoom",
    "vhs",
    "dream",
    "noir",
    "wave",
    "pulse",
    "spin",
    "blur",
    "vignette",
    "warm",
    "cool",
    "custom",
)
FX_VARS = (
    "dx",
    "dy",
    "zoom",
    "angle",
    "opacity",
    "brightness",
    "contrast",
    "saturation",
    "hue",
    "blur",
    "rgb",
    "wave",
    "noise",
    "glow",
    "vignette",
)
FX_FUNCS = {
    "sin": math.sin,
    "cos": math.cos,
    "abs": abs,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "min": lambda a, b: min(a, b),
    "max": lambda a, b: max(a, b),
    "clip": lambda v, a, b: min(max(v, a), b),
}
FX_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Mod: lambda a, b: a % b,
}


def formula(source):
    """Мини-язык скалярных выражений. Только арифметика и явно перечисленные функции."""
    if len(str(source)) > 220:
        raise ApiError("Формула эффекта длиннее 220 символов.")
    try:
        tree = ast.parse(str(source).strip(), mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 90:
            raise ValueError
    except (ValueError, SyntaxError, RecursionError):
        raise ApiError("Неверная или слишком сложная формула эффекта.")

    def read(node, values):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            x = float(node.value)
        elif isinstance(node, ast.Name) and node.id in values:
            x = values[node.id]
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            x = read(node.operand, values) * (-1 if isinstance(node.op, ast.USub) else 1)
        elif isinstance(node, ast.BinOp) and type(node.op) in FX_OPS:
            x = FX_OPS[type(node.op)](read(node.left, values), read(node.right, values))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and not node.keywords
            and node.func.id in FX_FUNCS
            and len(node.args) <= 3
        ):
            x = FX_FUNCS[node.func.id](*(read(v, values) for v in node.args))
        else:
            raise ApiError("В формуле разрешены только t,p,d,pi, арифметика и функции из /fx.")
        if not math.isfinite(x) or abs(x) > 1e7:
            raise ValueError
        return x

    def compute(t, d):
        try:
            return read(tree.body, {"t": t, "p": t / d, "d": d, "pi": math.pi})
        except (ValueError, ArithmeticError, TypeError):
            raise ApiError("Проверь деление, аргументы и диапазон формулы эффекта.")

    compute(0, 1)
    return compute


def seconds(value, default=0):
    if value is None:
        return default
    try:
        parts = str(value).strip().replace(",", ".").split(":")
        if len(parts) > 3:
            raise ValueError
        v = sum(float(s) * 60**i for i, s in enumerate(reversed(parts)))
        if math.isfinite(v) and 0 <= v <= 86400:
            return v
    except (ValueError, OverflowError):
        pass
    raise ApiError("Укажи время в секундах или в формате 01:23.5.")


def entries(obj, name, limit):
    data = obj.get(name, [])
    if not isinstance(data, list) or len(data) > limit or not all(isinstance(v, dict) for v in data):
        raise ApiError(f"Проверь {name}: нужен список до {limit} объектов.")
    return data


def effects_for(obj, span):
    clips = []
    for fx in entries(obj, "effects", 16):
        name = fx.get("name", "custom")
        start, end = seconds(fx.get("start")), seconds(fx.get("end"), span)
        if name not in FX_NAMES or end <= start or start >= span:
            raise ApiError(f"Проверь эффект {name} и время его действия.")
        code = fx.get("code", {})
        if not isinstance(code, dict) or any(k not in FX_VARS for k in code) or (name == "custom" and not code):
            raise ApiError("Неверные параметры авторского эффекта. Примеры в /fx.")
        clips.append(
            (name, start, end, clamp(fx.get("strength"), 0, 2, 1), {k: formula(v) for k, v in code.items()})
        )
    return clips


def effects_at(effects, t):
    result = {}
    for name, start, end, a, code in effects:
        if not start <= t < end:
            continue
        u, d = t - start, end - start
        p = u / d
        env = a * math.sin(math.pi * p)
        impact = a * math.exp(-6 * p)
        values = {
            "shake": {
                "dx": 0.016 * env * math.sin(47 * u),
                "dy": 0.011 * env * math.cos(61 * u),
                "zoom": 1 + 0.05 * env,
            },
            "impact": {"zoom": 1 + 0.24 * impact, "angle": 3 * impact * math.sin(39 * u), "rgb": 9 * impact},
            "flash": {"brightness": 0.8 * impact},
            "zoom": {"zoom": 1 + 0.2 * a * p},
            "glitch": {"rgb": env * 16 * math.sin(34 * u), "wave": env * 9, "noise": env * 12},
            "vhs": {"rgb": 3 * a, "noise": 10 * a, "wave": 2 * a, "contrast": 1 - 0.1 * a},
            "dream": {"glow": 0.5 * a, "saturation": 1 - 0.14 * a},
            "noir": {"saturation": 0, "contrast": 1 + 0.23 * a, "vignette": 0.42 * a},
            "wave": {"wave": env * 18},
            "pulse": {"zoom": 1 + 0.12 * env},
            "spin": {"angle": 360 * p * a},
            "blur": {"blur": env * 9},
            "vignette": {"vignette": 0.6 * a},
            "warm": {"temp": 0.1 * a},
            "cool": {"temp": -0.1 * a},
        }.get(name, {})
        values.update({k: fn(u, d) for k, fn in code.items()})
        for k, v in values.items():
            if k in ("saturation", "contrast", "opacity", "zoom"):
                result[k] = result.get(k, 1) * v
            else:
                result[k] = result.get(k, 0) + v
    return result


def vision_libs():
    try:
        import cv2
        import numpy as np
    except ImportError:
        raise ApiError("Для таймлайна установи numpy и opencv-python-headless.")
    cv2.setNumThreads(1)
    return cv2, np


_matte_session = None


def cut_background(im, layer, cv, np):
    global _matte_session
    mode = layer.get("remove_bg", "none")
    if mode in ("none", None, False):
        return im
    out = im.copy()
    soft = clamp(layer.get("softness"), 0, 1, 0.12)
    if mode in ("auto", True):
        try:
            from PIL import Image
            from rembg import new_session, remove

            if _matte_session is None:
                import onnxruntime as ort

                options = ort.SessionOptions()
                options.intra_op_num_threads = 2
                options.inter_op_num_threads = 1
                _matte_session = new_session(
                    os.getenv("STUDIO_MATTE") if os.getenv("STUDIO_MATTE") in ("u2net", "u2netp") else "u2netp",
                    sess_opts=options,
                    providers=["CPUExecutionProvider"],
                )
            mask = remove(Image.fromarray(im[:, :, :3]), session=_matte_session, only_mask=True)
            matte = np.asarray(mask.convert("L"), dtype=np.float32) / 255
        except Exception as e:
            log.warning("Ошибка модели удаления фона: %s", type(e).__name__)
            raise ApiError(
                'Не удалось запустить u2netp. Установи "rembg[cpu]" и дай загрузить модель при первом запуске.'
            )
    elif mode in ("chroma", "edge"):
        rgb = im[:, :, :3].astype(np.float32)
        if mode == "edge":
            border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
            key = np.median(border, axis=0)
        else:
            key = np.array(
                list(bytes.fromhex(rgb_hex(layer.get("key_color"), "#00FF00")[1:])), dtype=np.float32
            )
        delta = rgb - key
        if mode == "chroma" and key.max() - key.min() > 40:
            # Расстояние по цветности: сохраняет тёмную одежду рядом с зелёным экраном.
            delta -= delta.mean(axis=2, keepdims=True)
        dist = np.sqrt((delta * delta).sum(axis=2)) / 255
        tolerance = clamp(layer.get("tolerance"), 0, 1, 0.3 if mode == "chroma" else 0.12)
        matte = np.clip((dist - tolerance) / max(0.001, soft), 0, 1)
        if mode == "edge":
            _, labels = cv.connectedComponents((matte < 1).astype(np.uint8))
            edges = np.unique(np.concatenate((labels[0], labels[-1], labels[:, 0], labels[:, -1])))
            matte[~np.isin(labels, edges[edges > 0])] = 1
        spill = clamp(layer.get("despill"), 0, 1, 0.7)
        if mode == "chroma" and spill and key.max() - key.min() > 40:
            ch = int(key.argmax())
            other = np.maximum(rgb[:, :, (ch + 1) % 3], rgb[:, :, (ch + 2) % 3])
            excess = np.maximum(0, rgb[:, :, ch] - other)
            out[:, :, ch] = np.clip(rgb[:, :, ch] - excess * spill * np.clip(1.25 - matte, 0, 1), 0, 255)
    else:
        raise ApiError("remove_bg: auto, chroma, edge или none.")
    if soft:
        matte = cv.GaussianBlur(matte, (0, 0), max(0.35, soft * 4))
    out[:, :, 3] = np.clip(im[:, :, 3] * matte, 0, 255).astype(np.uint8)
    return out


def color_fx(img, fx, t, cv, np):
    if not fx:
        return img
    h, w = img.shape[:2]
    rgb = np.ascontiguousarray(img[:, :, :3])
    f = lambda key, lo, hi, default=0: clamp(fx.get(key), lo, hi, default)
    if "contrast" in fx or "brightness" in fx or "temp" in fx:
        k = f("contrast", 0, 4, 1)
        b = 128 * (1 - k) + 255 * f("brightness", -1, 1)
        warm = 255 * f("temp", -0.5, 0.5)
        # Одна LUT на канал, чтобы не терять градации при повышении контраста.
        base = np.arange(256, dtype=np.float32) * k + b
        table = np.stack([base + warm, base, base - warm], axis=1).clip(0, 255).astype(np.uint8)
        rgb = cv.LUT(np.ascontiguousarray(img[:, :, :3]), table.reshape(256, 1, 3))
    if "hue" in fx or "saturation" in fx:
        hsv = cv.cvtColor(rgb, cv.COLOR_RGB2HSV)
        hsv[:, :, 0] = (hsv[:, :, 0].astype(np.int16) + int(f("hue", -720, 720) / 2)) % 180
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * f("saturation", 0, 4, 1), 0, 255)
        rgb = cv.cvtColor(hsv, cv.COLOR_HSV2RGB)
    blur, glow = f("blur", 0, 25), f("glow", 0, 1)
    if blur > 0.2 or glow:
        small = cv.resize(rgb, (max(1, w // 3), max(1, h // 3)), interpolation=cv.INTER_AREA)
        softened = cv.resize(cv.GaussianBlur(small, (0, 0), max(0.35, blur / 3 if blur else 4)), (w, h))
        rgb = softened if blur > 0.2 else cv.addWeighted(rgb, 1 - 0.4 * glow, softened, 0.74 * glow, 0)
    shift = int(f("rgb", -60, 60))
    if shift:
        rgb = rgb.copy()
        rgb[:, :, 0] = np.roll(rgb[:, :, 0], shift, axis=1)
        rgb[:, :, 2] = np.roll(rgb[:, :, 2], -shift, axis=1)
    if "vignette" in fx or "noise" in fx:
        x, y = np.linspace(-1, 1, w, dtype=np.float32), np.linspace(-1, 1, h, dtype=np.float32)
        v = np.clip(1 - f("vignette", 0, 1) * (x * x + (y * y)[:, None]) * 0.65, 0, 1)
        if "noise" in fx:
            v = (
                v
                + np.random.default_rng(int(t * 1000)).standard_normal((h, w), dtype=np.float32)
                * f("noise", 0, 60)
                / 160
            )
        rgb = np.clip(rgb * v[:, :, None], 0, 255).astype(np.uint8)
    result = np.dstack((rgb, img[:, :, 3]))
    wave = f("wave", -100, 100)
    if abs(wave) > 0.05:
        y, x = np.indices((h, w), dtype=np.float32)
        x += wave * np.sin(0.09 * y + 13 * t)
        result = cv.remap(result, x, y, cv.INTER_LINEAR, borderMode=cv.BORDER_REFLECT)
    return result


def pose_keys(layer):
    state = {k: clamp(layer.get(k), -5, 5, 0.5) for k in ("x", "y")}
    state.update(
        scale=clamp(layer.get("scale"), 0.001, 10, 1),
        rotate=clamp(layer.get("rotate"), -3600, 3600, 0),
        opacity=clamp(layer.get("opacity"), 0, 1, 1),
    )
    keys = [dict(t=0, **state)]
    for key in sorted(entries(layer, "keys", 60), key=lambda k: seconds(k.get("t"))):
        at = seconds(key.get("t"))
        for k in state:
            state[k] = clamp(key.get(k), -3600, 3600, state[k])
        if at == keys[-1]["t"]:
            keys.pop()
        keys.append(dict(t=at, ease=str(key.get("ease", "smooth")), **state))
    return keys


def transform_pose(keys, t, fx):
    a = keys[0]
    for b in keys[1:]:
        if b["t"] > t:
            p = (t - a["t"]) / (b["t"] - a["t"])
            p = {"linear": p, "in": p * p, "out": p * (2 - p), "hold": 0}.get(b["ease"], p * p * (3 - 2 * p))
            a = {k: a[k] + (b[k] - a[k]) * p for k in ("x", "y", "scale", "rotate", "opacity")}
            break
        a = b
    return (
        clamp(a["x"] + fx.get("dx", 0), -5, 5, 0.5),
        clamp(a["y"] + fx.get("dy", 0), -5, 5, 0.5),
        clamp(a["scale"] * fx.get("zoom", 1), 0.001, 12, 1),
        a["rotate"] + fx.get("angle", 0),
        clamp(a["opacity"] * fx.get("opacity", 1), 0, 1, 1),
    )


def put_layer(canvas, source, spec, keys, fx, t, span, cv, np, camera=False):
    h, w = canvas.shape[:2]
    sh, sw = source.shape[:2]
    x, y, zoom, angle, alpha = transform_pose(keys, t, fx)
    fade_in, fade_out = seconds(spec.get("fade_in")), seconds(spec.get("fade_out"))
    if fade_in:
        alpha *= min(1, t / fade_in)
    if fade_out:
        alpha *= min(1, (span - t) / fade_out)
    enter = min(1, t / max(0.001, seconds(spec.get("transition_seconds"), 0.4)))
    transition = spec.get("transition")
    if transition == "fade":
        alpha *= enter
    elif transition == "slide":
        x += (1 - enter) ** 2
    elif transition == "pop":
        zoom *= 1 - 0.6 * (1 - enter) ** 3
    if alpha <= 0:
        return canvas
    if spec.get("width"):
        zoom *= w * clamp(spec["width"], 0.005, 4, 1) / sw
    else:
        zoom *= (max if spec.get("fit") == "cover" else min)(w / sw, h / sh)
    matrix = cv.getRotationMatrix2D(((sw - 1) / 2, (sh - 1) / 2), -angle, zoom)
    matrix[:, 2] += (x * w - sw / 2, y * h - sh / 2)
    if camera:
        moved = cv.warpAffine(source, matrix, (w, h), borderMode=cv.BORDER_REFLECT)
        if alpha < 1:
            moved[:, :, :3] = cv.convertScaleAbs(moved[:, :, :3], alpha=alpha)
        return moved
    bounds = cv.transform(np.array([[[0, 0], [sw, 0], [sw, sh], [0, sh]]], dtype=np.float32), matrix)[0]
    x0, y0 = np.maximum(0, np.floor(bounds.min(axis=0)).astype(int) - 1)
    x1, y1 = np.minimum([w, h], np.ceil(bounds.max(axis=0)).astype(int) + 1)
    if transition == "wipe":
        x1 = min(x1, int(w * enter))
    if x0 >= x1 or y0 >= y1:
        return canvas
    matrix[:, 2] -= (x0, y0)
    fg = cv.warpAffine(source, matrix, (int(x1 - x0), int(y1 - y0)))
    bg = canvas[y0:y1, x0:x1]
    if alpha == 1 and fg[:, :, 3].min() == 255 and spec.get("blend", "normal") == "normal":
        bg[:] = fg
        return canvas
    if spec.get("shadow"):
        edge = cv.GaussianBlur(fg[:, :, 3], (0, 0), 5)
        bg[:, :, :3] = (bg[:, :, :3] * (1 - 0.45 * alpha * edge[:, :, None] / 255)).astype(np.uint8)
    a = fg[:, :, 3:4].astype(np.float32) * (alpha / 255)
    under = bg[:, :, 3:4].astype(np.float32) / 255
    opacity = a + under * (1 - a)
    blend = spec.get("blend")
    front = fg[:, :, :3].astype(np.float32)
    if blend == "screen":
        front = 255 - (255 - front) * (1 - bg[:, :, :3] / 255)
    elif blend == "multiply":
        front *= bg[:, :, :3] / 255
    elif blend == "add":
        front = np.minimum(255, front + bg[:, :, :3])
    bg[:, :, :3] = np.clip(
        (front * a + bg[:, :, :3] * under * (1 - a)) / np.maximum(opacity, 1e-6) + 0.5, 0, 255
    )
    bg[:, :, 3] = np.clip(opacity[:, :, 0] * 255 + 0.5, 0, 255)
    return canvas


def prepare_bitmap(img, layer, cv, np):
    box = layer.get("crop")
    if box:
        if not isinstance(box, list) or len(box) != 4:
            raise ApiError("crop задаётся как [лево,верх,ширина,высота] в долях 0..1.")
        x, y, w, h = [clamp(v, 0, 1, 0) for v in box]
        sh, sw = img.shape[:2]
        img = img[int(y * sh) : int((y + h) * sh), int(x * sw) : int((x + w) * sw)]
        if min(img.shape[:2]) < 2:
            raise ApiError("Обрезка оставила пустой кадр.")
    if layer.get("mirror"):
        img = cv.flip(img, 1)
    img = cut_background(img, layer, cv, np)
    if layer.get("shape") in ("circle", "round"):
        img = img.copy()
        h, w = img.shape[:2]
        mask = np.zeros((h, w), np.uint8)
        if layer["shape"] == "circle":
            cv.circle(mask, (w // 2, h // 2), min(w, h) // 2, 255, -1, cv.LINE_AA)
        else:
            r = max(1, min(h, w) // 8)
            cv.rectangle(mask, (0, r), (w - 1, h - 1 - r), 255, -1)
            cv.rectangle(mask, (r, 0), (w - 1 - r, h - 1), 255, -1)
            for cx in (r, w - 1 - r):
                for cy in (r, h - 1 - r):
                    cv.circle(mask, (cx, cy), r, 255, -1, cv.LINE_AA)
        img[:, :, 3] = np.minimum(img[:, :, 3], mask)
    return img


def close_process(proc):
    if proc.poll() is None:
        proc.kill()
    proc.wait()
    for stream in (proc.stdout, proc.stdin):
        if stream:
            stream.close()


def open_video(row, fps, size, stack):
    spec = row["spec"]
    speed, offset = row["speed"], row["offset"]
    chain = (
        f"setpts=(PTS-STARTPTS)/{speed},fps={fps}:round=up,"
        f"scale={size}:{size}:force_original_aspect_ratio=decrease:flags=bicubic"
    )
    if spec.get("reverse"):
        chain += ",reverse"
    args = [
        ffmpeg_path(),
        "-v",
        "error",
        "-nostdin",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-protocol_whitelist",
        "file,pipe",
        "-ss",
        str(offset),
        "-t",
        str(row["input_len"]),
        "-i",
        row["path"],
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        chain,
        "-c:v",
        "pam",
        "-pix_fmt",
        "rgba",
        "-f",
        "image2pipe",
        "-",
    ]
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=2**20)
    stack.callback(close_process, proc)
    return proc


def read_frame(proc, np):
    if not proc.stdout.readline(20):
        return None
    props = {}
    for _ in range(8):
        line = proc.stdout.readline(100).strip()
        if line == b"ENDHDR":
            break
        if b" " in line:
            k, v = line.split(b" ", 1)
            props[k] = v
    w, h = int(props.get(b"WIDTH", 0)), int(props.get(b"HEIGHT", 0))
    if not 0 < w * h <= 2048**2 or props.get(b"DEPTH") != b"4":
        raise ApiError("Неверный кадр от декодера.")
    pixels = proc.stdout.read(w * h * 4)
    if len(pixels) != w * h * 4:
        raise ApiError("Видео оборвалось на середине кадра.")
    return np.frombuffer(pixels, np.uint8).reshape(h, w, 4)


def layer_source(row, fps, size, stack, cv, np):
    from PIL import Image, ImageOps

    kind, spec = row["kind"], row["spec"]
    if kind == "video":
        if "decoder" not in row:
            row["decoder"] = open_video(row, fps, min(size, 960) if spec.get("reverse") else size, stack)
        if not row.get("done"):
            frame = read_frame(row["decoder"], np)
            if frame is None:
                row["done"] = True
            else:
                row["frame"] = prepare_bitmap(frame, spec, cv, np)
        if "frame" not in row:
            raise ApiError("Не удалось извлечь кадр. Проверь offset и формат видео.")
        return row["frame"]
    if "frame" not in row:
        if kind == "text":
            img = title_bitmap(spec, size)
        else:
            try:
                with Image.open(row["path"]) as src:
                    if src.width * src.height > 32_000_000:
                        raise ApiError("Слишком большое исходное фото. Максимум 32 Мп.")
                    src.draft("RGB", (size, size))
                    img = ImageOps.exif_transpose(src).convert("RGBA")
                    img.thumbnail((size, size), Image.Resampling.LANCZOS)
            except (OSError, Image.DecompressionBombError) as exc:
                raise ApiError("Не смог открыть фото. Нужен PNG, WebP или JPEG.") from exc
        row["frame"] = prepare_bitmap(np.array(img), spec, cv, np)
    return row["frame"]


async def prepare_timeline(plan, files):
    layers = entries(plan, "layers", 24)
    if plan.get("output", "video") not in ("video", "gif", "png"):
        raise ApiError("Выбери output: video, gif или png.")
    if not layers:
        raise ApiError("Добавь на таймлайн хотя бы одно фото, видео или текст.")
    rows, tracks, lengths, audio = [], [], {}, {}
    total = seconds(plan.get("duration"))
    still = plan.get("output") == "png"
    silent = still or plan.get("mute") or plan.get("output") == "gif"
    for number, spec in enumerate(layers + entries(plan, "audio", 10)):
        is_audio = number >= len(layers)
        if spec.get("text") and not is_audio:
            kind, path, file = "text", None, None
        else:
            kind, path, file = file_at(files, spec.get("file"))
        if (is_audio and kind == "photo") or (not is_audio and kind == "sound"):
            raise ApiError("Размести звук в audio, а фото и видео в layers.")
        start, offset = seconds(spec.get("start")), seconds(spec.get("offset"))
        speed = clamp(spec.get("speed"), 0.25, 4, 1)
        source_time = None
        if kind in ("video", "sound"):
            if path not in lengths:
                lengths[path] = await video_length(path, file)
            if lengths[path]:
                source_time = lengths[path] - offset
                if source_time < 0.01:
                    raise ApiError(f"В файле №{spec['file']} нет кадра на отметке {offset:g} с.")
        default_end = start + source_time / speed if source_time else (total or start + 3)
        if is_audio and spec.get("loop") and total:
            default_end = total
        end = seconds(
            spec.get("end"),
            start + seconds(spec["duration"]) if spec.get("duration") is not None else default_end,
        )
        if total:
            end = min(end, total)
        if end <= start or end > 90:
            raise ApiError("Границы дорожки должны попадать в проект от 0 до 90 с, конец позже начала.")
        span = end - start
        raw_len = min(span * speed, source_time) if source_time else span * speed
        if not is_audio and kind == "video" and spec.get("loop"):
            raise ApiError("Для повтора видео положи его на таймлайн несколько раз.")
        if spec.get("reverse") and raw_len > 6:
            raise ApiError("Реверс на таймлайне ограничен 6 секундами исходника на слой.")
        row = dict(
            spec=spec,
            kind=kind,
            path=path,
            start=start,
            end=end,
            speed=speed,
            offset=offset,
            input_len=raw_len,
            fx=effects_for(spec, span),
            keys=pose_keys(spec),
        )
        if not is_audio:
            rows.append(row)
        if not silent and kind in ("video", "sound") and not spec.get("mute") and spec.get("volume") != 0:
            if path not in audio:
                audio[path] = await has_audio(path)
            if audio[path]:
                tracks.append(row)
            elif is_audio:
                raise ApiError(f"В файле №{spec['file']} нет аудиодорожки.")
    total = total or max(r["end"] for r in rows + tracks)
    if not 0.03 <= total <= 90:
        raise ApiError("Длительность проекта должна быть от 0.03 до 90 с.")
    for row in rows:
        active = [r for r in rows if r["start"] <= row["start"] < r["end"]]
        if len(active) > 10 or sum(r["kind"] == "video" for r in active) > 5:
            raise ApiError("Одновременно можно показывать 10 слоёв, из них до 5 видео.")
    if (
        not still
        and sum(
            r["end"] - r["start"] for r in rows if r["kind"] == "video" and r["spec"].get("remove_bg") == "auto"
        )
        > 15
    ):
        raise ApiError("Автоматическое удаление фона видео — до 15 с суммарно. Хромакей доступен до 90 с.")
    return rows, tracks, total


def timeline_frames(plan, rows, total, out, preview):
    cv, np = vision_libs()
    still = plan.get("output") == "png"
    dims = SIZES.get(str(plan.get("format")), SIZES["vertical"])
    edge = 640 if preview else (1920 if still or plan.get("quality") == "fullhd" else 1280)
    w, h = [2 * round(v * edge / max(dims) / 2) for v in dims]
    fps = 15 if preview else int(clamp(plan.get("fps"), 12, 60, 30))
    frames = 1 if still else max(1, round(total * fps))
    if frames * w * h > 3_000_000_000:
        raise ApiError("Для такой длительности выбери HD или снизь частоту кадров.")
    master = effects_for(plan, total)
    camera = pose_keys({})
    color = tuple(bytes.fromhex(rgb_hex(plan.get("background"), "#101018")[1:]))
    alpha = 0 if still and plan.get("transparent", True) else 255
    blank = np.empty((h, w, 4), np.uint8)
    blank[:] = (*color, alpha)
    start_at = seconds(plan.get("at")) if still else 0
    if start_at >= total:
        raise ApiError("Выбранный кадр находится за пределами проекта.")
    deadline = time.monotonic() + 480
    with ExitStack() as stack:
        if not still:
            args = [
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
                f"{w}x{h}",
                "-r",
                str(fps),
                "-i",
                "pipe:0",
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "3",
                "-preset",
                "veryfast",
                "-crf",
                "24" if preview else "17",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                out,
            ]
            encoder = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            stack.callback(close_process, encoder)
        for frame in range(frames):
            if time.monotonic() > deadline:
                raise ApiError("Рендер занял больше 8 минут. Сократи проект или выбери HD.")
            t = frame / fps + start_at
            canvas = blank.copy()
            for row in rows:
                if t >= row["end"]:
                    row.pop("frame", None)
                    if "decoder" in row:
                        close_process(row.pop("decoder"))
                    continue
                if t + 1e-8 < row["start"]:
                    continue
                local = max(0, t - row["start"])
                if still and row["kind"] == "video":
                    skip = min(local * row["speed"], max(0, row["input_len"] - 0.08))
                    if row["spec"].get("reverse"):
                        skip = max(0, row["input_len"] - skip - 0.08)
                    row["offset"] += skip
                    row["input_len"] = min(0.4, row["input_len"] - skip)
                    row["spec"] = {**row["spec"], "reverse": False}
                src = layer_source(row, fps, edge, stack, cv, np)
                fx = effects_at(row["fx"], local)
                src = color_fx(src, fx, local, cv, np)
                put_layer(canvas, src, row["spec"], row["keys"], fx, local, row["end"] - row["start"], cv, np)
            fx = effects_at(master, t)
            if fx:
                canvas = color_fx(canvas, fx, t, cv, np)
                if any(k in fx for k in ("dx", "dy", "angle", "zoom", "opacity")):
                    canvas = put_layer(canvas, canvas, {}, camera, fx, t, total, cv, np, True)
            if still:
                from PIL import Image

                Image.fromarray(canvas).save(out)
            else:
                encoder.stdin.write(canvas.tobytes())
        if not still:
            encoder.stdin.close()
            if encoder.wait(timeout=45):
                raise ApiError("FFmpeg не смог записать ролик.")


async def mix_tracks(video, tracks, total, folder):
    args, graph, labels = ["-i", video], [], []
    for i, row in enumerate(tracks, 1):
        spec, speed = row["spec"], row["speed"]
        span = row["end"] - row["start"]
        if spec.get("loop"):
            args += ["-stream_loop", "-1"]
        args += [
            "-ss",
            str(row["offset"]),
            "-t",
            str(span * speed if spec.get("loop") else row["input_len"]),
            "-i",
            row["path"],
        ]
        chain = ["aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo", "asetpts=PTS-STARTPTS"]
        if spec.get("reverse"):
            chain.append("areverse")
        chain.append(f"atempo=0.5,atempo={speed * 2}" if speed < 0.5 else tempo(speed))
        chain += [f"atrim=duration={span}", f"volume={clamp(spec.get('volume'), 0, 3, 1)}"]
        fi, fo = min(span, seconds(spec.get("audio_in"))), min(span, seconds(spec.get("audio_out")))
        if fi:
            chain.append(f"afade=in:st=0:d={fi}")
        if fo:
            chain.append(f"afade=out:st={span - fo}:d={fo}")
        chain.append(f"adelay={round(row['start'] * 1000)}:all=1")
        graph.append(f"[{i}:a:0]" + ",".join(chain) + f"[a{i}]")
        labels.append(f"[a{i}]")
    graph.append(
        "".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0,"
        f"alimiter=limit=0.97:latency=1,apad,atrim=duration={total}[outa]"
    )
    out = os.path.join(folder, "timeline.mp4")
    if not await ffmpeg(
        *args,
        "-filter_complex",
        ";".join(graph),
        "-map",
        "0:v:0",
        "-map",
        "[outa]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        "-t",
        str(total),
        out,
        timeout=180,
    ):
        raise ApiError("Не удалось свести аудиодорожки. Проверь звуковые файлы.")
    return out


async def timeline(plan, files, folder, preview=False):
    if not isinstance(plan, dict):
        raise ApiError("Ожидается объект с параметрами проекта.")
    rows, tracks, total = await prepare_timeline(plan, files)
    out = os.path.join(folder, "still.png" if plan.get("output") == "png" else "picture.mp4")
    async with media_lock:
        try:
            await asyncio.to_thread(timeline_frames, plan, rows, total, out, preview)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ApiError("Не удалось обработать дорожку. Проверь FFmpeg и доступное место.") from exc
    if plan.get("output") == "gif" and not preview:
        return await as_gif(out, folder)
    return await mix_tracks(out, tracks, total, folder) if tracks else out
