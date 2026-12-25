"""Кривые, локальное время источника и иерархия преобразований."""

import math

import numpy as np

from .expressions import evaluate


def ease(p, name):
    if isinstance(name, list):
        x1, y1, x2, y2 = name

        def bez(t, a, b):
            return 3 * (1 - t) ** 2 * t * a + 3 * (1 - t) * t * t * b + t**3

        lo, hi = 0.0, 1.0
        for _ in range(16):
            mid = (lo + hi) / 2
            if bez(mid, x1, x2) < p:
                lo = mid
            else:
                hi = mid
        return bez((lo + hi) / 2, y1, y2)
    if name == "linear":
        return p
    if name == "hold":
        return 0
    if name == "in":
        return p * p
    if name == "out":
        return p * (2 - p)
    if name == "expo":
        return 2 ** (10 * (p - 1)) if p else 0
    if name == "overshoot":
        return 1 + (p - 1) ** 2 * (2.70158 * p - 1)
    if name in ("elastic", "spring"):
        return 1 - math.exp(-6 * p) * math.cos((20 if name == "elastic" else 10) * p)
    if name == "bounce":
        for stop, mid, base in [(1, 0, 0), (2, 1.5, 0.75), (2.5, 2.25, 0.9375), (3, 2.625, 0.984375)]:
            if p < stop / 2.75:
                return 7.5625 * (p - mid / 2.75) ** 2 + base
    return p * p * (3 - 2 * p)


def param(obj, k, env, default=0):
    v = float(obj.get(k, default))
    if k in obj.get("expr", {}):
        return float(evaluate(obj["expr"][k], env))
    t = env["t"]
    if obj.get("cycle"):
        t %= max(0.001, float(obj["cycle"]))
    last = 0.0
    for key in obj.get("keys", []):
        if k not in key:
            continue
        at = key["t"]
        if at > t:
            p = ease(max(0, (t - last) / (at - last)), key.get("ease", "smooth"))
            return v + (float(key[k]) - v) * p
        v = float(key[k])
        last = at
    return v


def clock(spec, t):
    """Интеграл кусочно-линейной скорости от начала исходного клипа."""
    speed = spec.get("speed", 1)
    last = 0
    result = 0
    for k in spec.get("ramp", []):
        at, v = k["t"], k["speed"]
        if t < at:
            return result + (t - last) * (speed + (v - speed) * (t - last) / (2 * (at - last)))
        result += (at - last) * (speed + v) * 0.5
        speed = v
        last = at
    return result + (t - last) * speed


def translate(x, y):
    return np.array([[1.0, 0, x], [0, 1.0, y], [0, 0, 1.0]])


def transform(spec, env, w, h, sw, sh, fx=None):
    fx = fx or {}

    def get(k, d=0):
        return max(-10000, min(10000, param(spec, k, env, d)))

    x, y = get("x", 0.5), get("y", 0.5)
    if spec.get("path"):
        path = spec["path"]
        n = (len(path) - 1) // 3
        p = (env["t"] / spec["cycle"] % 1 if spec.get("cycle") else env["p"]) * n
        i = min(n - 1, int(p))
        q = p - i
        x, y = np.array([float((1 - q) ** 3), 3 * (1 - q) ** 2 * q, 3 * (1 - q) * q * q, q**3]) @ np.array(
            path[3 * i : 3 * i + 4]
        )
    angle = math.radians(get("rotate") + fx.get("angle", 0))
    zoom = get("scale", 1) * fx.get("zoom", 1)
    alpha = get("opacity", 1) * fx.get("opacity", 1)
    t = env["t"]
    for k, dt in [("fade_in", t), ("fade_out", env["d"] - t)]:
        if spec.get(k):
            alpha *= min(1, dt / float(spec[k]))
    enter = min(1, t / max(0.001, spec.get("transition_seconds", 0.4)))
    if spec.get("transition") == "pop":
        zoom *= 1 - 0.6 * (1 - enter) ** 3
    if spec.get("transition") == "slide":
        x += (1 - enter) ** 2
    if spec.get("transition") == "fade":
        alpha *= enter
    fit = (max if spec.get("fit") == "cover" else min)(w / sw, h / sh)
    if "width" in spec:
        fit = get("width", 1) * w / sw
    z = fit * max(0.0001, min(16, zoom))
    c, s = math.cos(angle), math.sin(angle)
    a, b = math.radians(get("tilt_x")), math.radians(get("tilt_y"))
    r = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
    perspective = np.array(
        [
            [math.cos(b), math.sin(a) * math.sin(b), 0],
            [0, math.cos(a), 0],
            [-math.sin(b) / (2 * w), math.sin(a) * math.cos(b) / (2 * h), 1],
        ]
    )
    scale = np.array(
        [
            [z * get("sx", 1), z * math.tan(math.radians(max(-85, min(85, get("skew"))))), 0],
            [0, z * get("sy", 1), 0],
            [0, 0, 1.0],
        ]
    )
    matrix = (
        translate((x + fx.get("dx", 0)) * w - 0.5, (y + fx.get("dy", 0)) * h - 0.5)
        @ r
        @ perspective
        @ scale
        @ translate(0.5 - sw * get("ax", 0.5), 0.5 - sh * get("ay", 0.5))
    )
    return matrix, max(0, min(1, alpha))
