"""Последовательные RGBA-эффекты, маски, композитинг и парные переходы."""

import math

import cv2 as cv
import numpy as np

from .expressions import shader
from .legacy import FX_NAMES, color_fx, effects_at, effects_for, prepare_bitmap, rgb_hex
from .motion import param


def color(s, default="#FFFFFF"):
    return tuple(bytes.fromhex(rgb_hex(s, default)[1:]))


def soft(img, radius):
    if radius <= 0.1:
        return img
    h, w = img.shape[:2]
    q = max(1, int(radius / 4))
    low = cv.resize(img, (max(1, w // q), max(1, h // q)), interpolation=cv.INTER_AREA) if q > 1 else img
    low = cv.GaussianBlur(low, (0, 0), min(12, radius / q))
    return cv.resize(low, (w, h)) if q > 1 else low


def mask(src, m, env, photos):
    h, w = src.shape[:2]

    def val(k, d):
        return np.clip(param(m, k, env, d), -8, 8)

    x, y = round(w * val("x", 0.5)), round(h * val("y", 0.5))
    a, b = round(w * abs(val("width", 1)) / 2), round(h * abs(val("height", 1)) / 2)
    mat = np.zeros((h, w), "uint8")
    kind = m.get("type", "rect")
    if kind == "rect":
        cv.rectangle(mat, (x - a, y - b), (x + a, y + b), 255, -1)
    elif kind == "ellipse":
        cv.ellipse(mat, (x, y), (a, b), param(m, "rotate", env), 0, 360, 255, -1, cv.LINE_AA)
    elif kind == "polygon":
        pts = np.array(m["points"]) * [w, h] + [x - w / 2, y - h / 2]
        cv.fillPoly(mat, [pts.astype("int32")], 255, cv.LINE_AA)
    elif kind == "image":
        pic = photos(m["file"])
        mat = cv.resize(
            pic[:, :, 3] if pic[:, :, 3].min() < 255 else cv.cvtColor(pic, cv.COLOR_RGBA2GRAY), (w, h)
        )
    elif kind == "luma":
        l = cv.cvtColor(src, cv.COLOR_RGBA2GRAY).astype("f") / 255
        mat = (np.clip((l - val("threshold", 0.5)) / max(0.001, val("softness", 0.1)), 0, 1) * 255).astype(
            "uint8"
        )
    grow = int(np.clip(param(m, "grow", env), -40, 40))
    if grow:
        r = abs(grow) * 2 + 1
        mat = (cv.dilate if grow > 0 else cv.erode)(mat, cv.getStructuringElement(cv.MORPH_ELLIPSE, (r, r)))
    mat = soft(mat, min(50, param(m, "feather", env)))
    return 255 - mat if m.get("invert") else mat


def prepare(src, o, env, photos, history, key):
    out = prepare_bitmap(src, o, cv, np)
    for c in o.get("key_colors", [])[:5]:
        out = prepare_bitmap(
            out,
            {
                **{k: o[k] for k in ("softness", "despill", "tolerance") if k in o},
                "remove_bg": "chroma",
                "key_color": c,
            },
            cv,
            np,
        )
    if o.get("mask"):
        out = out.copy()
        out[:, :, 3] = cv.multiply(out[:, :, 3], mask(out, o["mask"], env, photos), scale=1 / 255)
    if o.get("stabilize_mask"):
        out = out.copy()
        alpha = out[:, :, 3]
        prev = history.get(key)
        if prev is not None and prev.shape == alpha.shape:
            out[:, :, 3] = np.where(
                cv.absdiff(alpha, prev) < 64, cv.addWeighted(alpha, 0.65, prev, 0.35, 0), alpha
            )
        history[key] = out[:, :, 3].copy()
    return out


def blend(bg, fg, opacity=1, mode="normal"):
    if opacity <= 0 or fg[:, :, 3].max() == 0:
        return bg
    if mode == "normal" and opacity >= 1 and fg[:, :, 3].min() == 255:
        return fg
    if mode == "normal":
        x, y, w, h = cv.boundingRect(fg[:, :, 3].copy())
        area = np.s_[y : y + h, x : x + w]
        under = bg[area]
        over = fg[area]
        if under[:, :, 3].min() == 255:
            out = bg.copy()
            alpha = over[:, :, 3:].astype("f") * (opacity / 255)
            out[area][:, :, :3] = under[:, :, :3] + (over[:, :, :3].astype("f") - under[:, :, :3]) * alpha + 0.5
            return out
        if w * h < bg.shape[0] * bg.shape[1] * 0.7:
            out = bg.copy()
            out[area] = blend(under, over, opacity, mode)
            return out
    a = fg[:, :, 3:].astype("f") * (opacity / 255)
    b = bg[:, :, 3:].astype("f") / 255
    alpha = a + b * (1 - a)
    f = fg[:, :, :3].astype("f") / 255
    g = bg[:, :, :3].astype("f") / 255
    if mode == "screen":
        mixed = f + g - f * g
    elif mode == "multiply":
        mixed = f * g
    elif mode == "add":
        mixed = np.minimum(1, f + g)
    elif mode == "darken":
        mixed = np.minimum(f, g)
    elif mode == "lighten":
        mixed = np.maximum(f, g)
    elif mode == "exclusion":
        mixed = f + g - 2 * f * g
    elif mode == "difference":
        mixed = np.abs(f - g)
    elif mode == "dodge":
        mixed = np.minimum(1, g / np.maximum(1 - f, 1e-6))
    elif mode == "burn":
        mixed = 1 - np.minimum(1, (1 - g) / np.maximum(f, 1e-6))
    elif mode in ("overlay", "hard_light"):
        mixed = np.where((f if mode == "hard_light" else g) < 0.5, 2 * g * f, 1 - 2 * (1 - g) * (1 - f))
    elif mode == "soft_light":
        d = np.where(g <= 0.25, ((16 * g - 12) * g + 4) * g, np.sqrt(g))
        mixed = np.where(f <= 0.5, g - (1 - 2 * f) * g * (1 - g), g + (2 * f - 1) * (d - g))
    else:
        mixed = f
    front = f + (mixed - f) * b
    rgb = (a * front + (1 - a) * b * g) / np.maximum(alpha, 1e-6)
    return np.clip(np.dstack((rgb, alpha)) * 255 + 0.5, 0, 255).astype("uint8")


def lerp(a, b, f):
    if np.isscalar(f):
        return cv.addWeighted(a, 1 - f, b, float(f), 0)
    return np.clip(a + (b.astype("f") - a) * f[:, :, None] + 0.5, 0, 255).astype("uint8")


def warp(img, m, w, h, reflect=False):
    border = cv.BORDER_REFLECT if reflect else cv.BORDER_CONSTANT
    if np.allclose(m, np.eye(3)) and img.shape[:2] == (h, w):
        return img
    if not reflect and img[:, :, 3].min() < 255:
        img = cv.cvtColor(img, cv.COLOR_RGBA2mRGBA)
        return cv.cvtColor(cv.warpPerspective(img, m, (w, h), borderMode=border), cv.COLOR_mRGBA2RGBA)
    return cv.warpPerspective(img, m, (w, h), borderMode=border)


def grid(h, w):
    y, x = np.indices((h, w), dtype="f")
    return x, y


def remap(img, x, y):
    return cv.remap(img, x.astype("f"), y.astype("f"), cv.INTER_LINEAR, borderMode=cv.BORDER_REFLECT)


def transition(a, b, kind, p, env, code=None):
    if p >= 1:
        return b
    if p <= 0:
        return a
    h, w = a.shape[:2]
    q = p * p * (3 - 2 * p)
    peak = math.sin(math.pi * p)
    if kind == "shader":
        return shader(a, code, {**env, "p": p}, second=b)
    if kind == "dissolve":
        return lerp(a, b, q)
    if kind == "blur":
        return soft(lerp(a, b, q), peak * 16)
    if kind == "whip":
        k = round(q * w)
        return np.concatenate((a[:, k:], b[:, :k]), axis=1)
    if kind in ("zoom", "spin"):

        def move(img, z):
            mat = cv.getRotationMatrix2D((w / 2, h / 2), z * 95 if kind == "spin" else 0, math.exp(z * 0.6))
            return cv.warpAffine(img, mat, (w, h), borderMode=cv.BORDER_REFLECT)

        return lerp(move(a, q), move(b, q - 1), q)
    x, y = grid(h, w)
    if kind == "liquid":
        return lerp(
            remap(a, x + peak * 30 * np.sin(0.04 * y + 6 * p), y),
            remap(b, x, y + peak * 20 * np.cos(0.05 * x - 8 * p)),
            q,
        )
    if kind == "glitch":
        return remap(lerp(a, b, q), x + peak * 45 * np.sin(4 * np.floor(y / 16) + 30 * p), y)
    field = x / w
    if kind == "luma":
        field = cv.cvtColor(a, cv.COLOR_RGBA2GRAY).astype("f") / 255
    elif kind == "circle":
        field = np.hypot(x / w - 0.5, y / h - 0.5) * 1.414
    elif kind == "burn":
        field = 0.8 * x / w + 0.2 * y / h + 0.05 * np.sin(y / 30 + x / 25)
    delta = (q * 1.16 - 0.08) - field
    out = lerp(a, b, np.clip(delta * 22 + 0.5, 0, 1))
    if kind == "burn":
        out[:, :, :3] = np.minimum(255, out[:, :, :3] + np.exp(-abs(delta[:, :, None]) * 23) * [260, 140, 48])
    return out


def effect(src, fx, env, prev, mat, other=None):
    kind = fx["name"]
    h, w = src.shape[:2]
    t = env["t"]

    def f(k, d=0, lo=-100, hi=100):
        return float(np.clip(param(fx, k, env, d), lo, hi))

    radius = f("radius", 9, 0.4, 55)
    rgb = src[:, :, :3].copy()
    gray = cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)
    if kind == "shader":
        return shader(src, fx["code"], env, prev, other)
    if kind == "displace":
        x, y = grid(h, w)
        displacement = (other if other is not None else src).astype("f") / 255 - 0.5
        return remap(src, x + radius * displacement[:, :, 0], y + radius * displacement[:, :, 1])
    if kind == "bloom":
        lights = np.maximum(rgb.astype("f") - f("threshold", 130, 0, 255), 0)
        rgb = np.minimum(255, rgb + soft(lights, radius) * f("gain", 1.8, 0, 6))
    elif kind == "directional":
        n = round(radius) * 2 + 1
        m = np.zeros((n, n), "f")
        a = math.radians(f("angle", 0, -360, 360))
        dx, dy = round(radius * math.cos(a)), round(radius * math.sin(a))
        cv.line(m, (n // 2 - dx, n // 2 - dy), (n // 2 + dx, n // 2 + dy), 1)
        return cv.filter2D(src, -1, m / m.sum())
    elif kind in ("radial", "rays"):
        center = (w * f("x", 0.5), h * f("y", 0.5))
        acc = np.zeros_like(rgb, dtype="f")
        inp = np.maximum(rgb.astype("f") - 130, 0) if kind == "rays" else rgb
        for i in range(8):
            acc += cv.warpAffine(inp, cv.getRotationMatrix2D(center, 0, 1 + radius * i / 500), (w, h)) / 8
        rgb = np.minimum(255, rgb + acc * 2) if kind == "rays" else acc
    elif kind in ("trails", "glitch_hold"):
        if prev is None or prev.shape != src.shape:
            return src
        if kind == "trails":
            return lerp(src, prev, f("decay", 0.65, 0, 0.98))
        diff = cv.absdiff(gray, cv.cvtColor(prev, cv.COLOR_RGBA2GRAY))
        return np.where(
            (diff > f("threshold", 24, 0, 255))[:, :, None], np.roll(prev, int(radius), axis=1), src
        )
    elif kind == "neon":
        edge = cv.Canny(gray, f("low", 45, 0, 255), f("high", 110, 0, 255))
        rgb = np.minimum(
            255,
            rgb * 0.65
            + ((edge.astype("f") + soft(edge, radius) * 3) / 255)[:, :, None]
            * color(fx.get("color"), "#57FFD4"),
        )
    elif kind == "crt":
        rgb = rgb * (0.78 + 0.2 * np.cos(np.arange(h) * math.pi + t * 7))[:, None, None]
        rgb[:, :, 0] = np.roll(rgb[:, :, 0], round(radius / 4), axis=1)
    elif kind == "mirror":
        out = src.copy()
        out[:, w // 2 :] = src[:, : (w + 1) // 2][:, ::-1]
        return out
    elif kind in ("fisheye", "kaleidoscope"):
        x, y = grid(h, w)
        x -= w / 2
        y -= h / 2
        if kind == "fisheye":
            z = 1 + f("amount", 0.5, -1, 2) * (x * x + y * y) / (w * w + h * h) * 4
            return remap(src, x * z + w / 2, y * z + h / 2)
        r = np.hypot(x, y)
        q = math.pi / f("sides", 6, 2, 20)
        a = abs((np.arctan2(y, x) + t * f("speed", 0.3)) % (2 * q) - q)
        return remap(src, r * np.cos(a) + w / 2, r * np.sin(a) + h / 2)
    elif kind == "mosaic":
        return cv.resize(
            cv.resize(src, (max(1, int(w / radius)), max(1, int(h / radius)))),
            (w, h),
            interpolation=cv.INTER_NEAREST,
        )
    elif kind == "posterize":
        n = round(f("levels", 6, 2, 64)) - 1
        rgb = np.rint(rgb.astype("f") * n / 255) * 255 / n
    elif kind == "sharpen":
        rgb = cv.addWeighted(rgb, 1.8, soft(rgb, radius), -0.8, 0)
    elif kind == "cartoon":
        edge = cv.adaptiveThreshold(
            cv.medianBlur(gray, 5), 255, cv.ADAPTIVE_THRESH_MEAN_C, cv.THRESH_BINARY, 9, 3
        )
        rgb = cv.bitwise_and(cv.bilateralFilter(rgb, 7, 95, 48), rgb, mask=edge)
    elif kind == "sketch":
        pencil = cv.divide(gray, soft(gray, radius), scale=240)
        rgb = cv.cvtColor(pencil, cv.COLOR_GRAY2RGB)
    elif kind == "halftone":
        x, y = grid(h, w)
        dots = (
            np.hypot(x % radius - radius / 2, y % radius - radius / 2)
            < radius * (1 - soft(gray, radius / 2).astype("f") / 255) * 0.7
        )
        rgb = np.where(dots[:, :, None], rgb * 0.3, [255, 249, 228])
    elif kind == "grade":
        low = f("black", 0, 0, 240)
        hi = f("white", 255, low + 1, 255)
        v = np.clip((np.arange(256) - low) / (hi - low) * 2 ** f("exposure", 0, -4, 4), 0, 1) ** (
            1 / f("gamma", 1, 0.1, 5)
        )
        curve = fx.get("curve")
        if curve:
            v = np.interp(v, *np.array(curve).T)
        rgb = cv.LUT(rgb, (np.clip(v, 0, 1) * 255 + 0.5).astype("uint8"))
        if fx.get("gradient"):
            left, right = fx["gradient"]
            a = np.array(color(left))
            b = np.array(color(right))
            rgb = a + (b - a) * cv.cvtColor(rgb, cv.COLOR_RGB2GRAY)[:, :, None] / 255
        else:
            rgb = color_fx(
                np.dstack((rgb, src[:, :, 3])),
                {"saturation": f("saturation", 1), "temp": f("temp"), "hue": f("hue", 0, -720, 720)},
                t,
                cv,
                np,
            )[:, :, :3]
    elif kind == "inpaint":
        rgb = cv.inpaint(rgb, mat, radius, cv.INPAINT_TELEA)
    elif kind == "outline":
        edge = cv.dilate(src[:, :, 3], np.ones((max(1, round(radius)),) * 2, "uint8"))
        under = np.empty_like(src)
        under[:, :, :3] = color(fx.get("color"), "#101018")
        under[:, :, 3] = edge
        return blend(under, src)
    elif kind == "grain":
        rng = np.random.default_rng(abs(int(env["seed"]) + env["frame"]))
        rgb = np.clip(rgb + rng.standard_normal((h, w, 1), dtype="f") * radius, 0, 255)
    elif kind in ("fog", "light_leak"):
        x, y = grid(h, w)
        if kind == "fog":
            rng = np.random.default_rng(abs(int(env["seed"])))
            field = cv.resize(rng.random((12, 18), dtype="f"), (w, h), interpolation=cv.INTER_CUBIC)
            field = np.roll(field, int(t * 24), axis=1) * 0.55
        else:
            field = np.exp(
                -((x / w - f("x", 0.1) - 0.25 * math.sin(2 * t)) ** 2 + (y / h - f("y", 0.7)) ** 2) * 6
            )
        rgb = np.minimum(
            255, rgb + field[:, :, None] * color(fx.get("color"), "#EBF3FF" if kind == "fog" else "#FF7723")
        )
    elif kind == "depth":
        _, y = grid(h, w)
        return lerp(src, soft(src, radius), np.clip((abs(y / h - f("y", 0.5)) - f("focus", 0.12)) * 4, 0, 1))
    elif kind == "sort":
        idx = np.argsort(gray, axis=1)
        rgb = np.take_along_axis(rgb, idx[:, :, None], axis=1)
    else:
        raise ValueError("Неизвестный эффект")
    return np.dstack((rgb, src[:, :, 3])).astype("uint8")


def chain(src, obj, env, history, key, photos):
    pose = {}
    needed = {fx[k] for fx in obj.get("effects", []) for k in ("input", "second") if k in fx}
    graph = {"source": src}
    for fx in obj.get("effects", []):
        a = fx.get("start", 0)
        b = fx.get("end", env["d"])
        if not a <= env["t"] < b:
            if fx["id"] in needed:
                graph[fx["id"]] = src
            continue
        if "input" in fx:
            src = graph[fx["input"]]
        t = env["t"] - a
        local = {**env, "t": t, "p": t / (b - a), "d": b - a}
        strength = float(np.clip(param(fx, "strength", local, 1), 0, 2))
        mat = mask(src, fx["mask"], local, photos) if fx.get("mask") else None
        token = (key, fx["id"])
        if fx["name"] in FX_NAMES:
            values = effects_at(effects_for({"effects": [{**fx, "strength": strength}]}, env["d"]), env["t"])
            result = color_fx(src, values, t, cv, np)
            for k in ("dx", "dy", "angle", "zoom", "opacity"):
                if k in values:
                    pose[k] = (
                        pose.get(k, 1) * values[k] if k in ("zoom", "opacity") else pose.get(k, 0) + values[k]
                    )
            amount = 1
        else:
            result = effect(src, fx, local, history.get(token), mat, graph.get(fx.get("second")))
            amount = strength
            if fx["name"] in ("trails", "glitch_hold") or "prev_" in str(fx.get("code", "")):
                history[token] = result
        if mat is not None:
            amount = mat.astype("f") / 255 * amount
        src = result if np.isscalar(amount) and amount == 1 else lerp(src, result, amount)
        if fx["id"] in needed:
            graph[fx["id"]] = src
    return src, pose
