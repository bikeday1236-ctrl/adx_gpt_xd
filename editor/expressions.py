"""Ограниченные числовые выражения. Вычисление дерева без eval/exec."""

import ast
import math
import operator
from functools import lru_cache

import cv2 as cv
import numpy as np

SCALARS = set("t dt p d frame fps width height beat bass volume seed pi".split())
PIXELS = set("x y u v r g b a R G B A".split())
OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Lt: operator.lt,
    ast.Gt: operator.gt,
    ast.LtE: operator.le,
    ast.GtE: operator.ge,
}


def smooth(a, b, x):
    v = np.clip((x - a) / (b - a), 0, 1)
    return v * v * (3 - 2 * v)


FUNCS = {
    "sin": (1, np.sin),
    "cos": (1, np.cos),
    "abs": (1, np.abs),
    "sqrt": (1, np.sqrt),
    "exp": (1, np.exp),
    "floor": (1, np.floor),
    "fract": (1, lambda x: x - np.floor(x)),
    "atan2": (2, np.arctan2),
    "min": (2, np.minimum),
    "max": (2, np.maximum),
    "clamp": (3, np.clip),
    "clip": (3, np.clip),
    "mix": (3, lambda a, b, p: a + (b - a) * p),
    "smoothstep": (3, smooth),
    "remap": (5, lambda x, a, b, c, d: c + (x - a) * (d - c) / (b - a)),
    "noise": (2, lambda x, y: np.mod(np.sin(x * 12.9898 + y * 78.233) * 43758.5453, 1)),
    "step": (2, lambda a, b: np.greater_equal(b, a) * 1.0),
}
SAMPLES = {k + i for i in "rgba" for k in ("src_", "prev_", "next_")}


@lru_cache(maxsize=384)
def parse(source, pixel=False):
    if not isinstance(source, str) or not 1 <= len(source) <= 360:
        raise ValueError("Формула должна содержать от 1 до 360 символов")
    try:
        tree = ast.parse(source.strip(), mode="eval").body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Синтаксис формулы") from exc
    if sum(1 for _ in ast.walk(tree)) > 100:
        raise ValueError("Слишком много операций")

    def check(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float) and abs(n.value) <= 1e6:
            return
        if isinstance(n, ast.Name) and (n.id in SCALARS or pixel and n.id in PIXELS):
            return
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            check(n.left)
            check(n.right)
            return
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in OPS:
            check(n.left)
            check(n.comparators[0])
            return
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            return check(n.operand)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            name = n.func.id
            count = 2 if pixel and name in SAMPLES else FUNCS.get(name, (-1,))[0]
            if len(n.args) == count:
                for a in n.args:
                    check(a)
                return
        raise ValueError("Недопустимая операция или аргументы формулы")

    check(tree)
    return tree


def evaluate(source, values, sample=None):
    def read(n):
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.Name):
            return values[n.id]
        if isinstance(n, ast.BinOp):
            return OPS[type(n.op)](read(n.left), read(n.right))
        if isinstance(n, ast.Compare):
            return OPS[type(n.ops[0])](read(n.left), read(n.comparators[0])) * 1.0
        if isinstance(n, ast.UnaryOp):
            return read(n.operand) * (-1 if isinstance(n.op, ast.USub) else 1)
        args = [read(a) for a in n.args]
        if n.func.id in SAMPLES:
            return sample(n.func.id, *args)
        return FUNCS[n.func.id][1](*args)

    try:
        with np.errstate(divide="raise", over="raise", invalid="raise", under="ignore"):
            result = read(parse(source, sample is not None))
        if not np.isfinite(result).all():
            raise ValueError("Число за пределами диапазона")
        return result
    except (ArithmeticError, TypeError, KeyError) as e:
        raise ValueError("Ошибка вычисления формулы " + source[:64]) from e


def context(t, d, fps, w, h, signal=(0, 0, 0), seed=1):
    return dict(
        t=t,
        d=d,
        p=min(1, max(0, t / max(d, 1e-6))),
        dt=1 / fps,
        frame=round(t * fps),
        fps=fps,
        width=w,
        height=h,
        pi=math.pi,
        seed=float(seed),
        beat=signal[0],
        bass=signal[1],
        volume=signal[2],
    )


def shader(src, code, env, previous=None, second=None):
    """Независимые каналы. Полосы ограничивают размер временных массивов."""
    h, w = src.shape[:2]
    out = src.copy()
    previous = src if previous is None or previous.shape != src.shape else previous
    second = src if second is None else second
    images = {"src": src, "prev": previous, "next": second}
    x = np.arange(w, dtype="f")[None, :]
    for first in range(0, h, 96):
        sl = slice(first, min(first + 96, h))
        y = np.arange(sl.start, sl.stop, dtype="f")[:, None]
        vals = dict(env, width=w, height=h, x=x, y=y, u=x / max(1, w - 1), v=y / max(1, h - 1))
        for letters, image in [("rgba", src), ("RGBA", second)]:
            for i, k in enumerate(letters):
                vals[k] = image[sl, :, i].astype("f") / 255

        def sample(name, u, v, y=y):
            key, c = name.split("_")

            def grid(a, n):
                return np.broadcast_to(np.clip(a, 0, 1) * (n - 1), (len(y), w)).astype("f")

            return (
                cv.remap(images[key][:, :, "rgba".index(c)], grid(u, w), grid(v, h), cv.INTER_LINEAR).astype(
                    "f"
                )
                / 255
            )

        for channel, expr in code.items():
            value = evaluate(expr, vals, sample)
            out[sl, :, "rgba".index(channel)] = np.clip(value * 255 + 0.5, 0, 255)
    return out
