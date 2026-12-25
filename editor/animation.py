"""Вычисление обычных ключевых кадров для 2D-суставов и механики дисков."""

import math
import re
import xml.etree.ElementTree as ET

import numpy as np

from .legacy import SIZES, validate_svg
from .motion import param


def bake(root, fmt, op, spec):
    lookup = {item["id"]: item for item in root["layers"]}
    w, h = SIZES[fmt]
    aspect = h / w
    duration = float(spec.get("duration", root["duration"]))
    if not 0.03 <= duration <= 90:
        raise ValueError("Длительность симуляции от 0.03 до 90 секунд")
    count = min(239, max(1, math.ceil(duration * 24)))
    dt = duration / count

    def targets(ids):
        if not 1 <= len(ids) <= 10 or len(set(ids)) != len(ids):
            raise ValueError("Укажи 1–10 разных ID")
        layers = [lookup[k] for k in ids]
        for o in layers:
            o["keys"] = []
            for key in ("x", "y", "rotate"):
                o.get("expr", {}).pop(key, None)
            o.pop("path", None)
        return layers

    def key(o, i, pos, angle):
        o["keys"].append(
            dict(
                t=round(i * dt, 5),
                x=round(float(pos[0]), 6),
                y=round(float(pos[1] / aspect), 6),
                rotate=round(float(angle), 4),
                ease="linear",
            )
        )

    def point(a):
        a = np.array(a, dtype=float)
        if a.shape != (2,) or not np.isfinite(a).all() or abs(a).max() > 10:
            raise ValueError("Нужна точка [x,y]")
        return a * [1, aspect]

    if op == "ik":
        upper, lower = targets(spec["ids"])
        start = point(spec["origin"])
        a, b = spec["lengths"]
        if not 0.001 <= min(a, b) <= max(a, b) <= 2:
            raise ValueError("Проверь длины звеньев")
        for obj, length in [(upper, a), (lower, b)]:
            obj.update(width=length, ax=0, ay=0.5)
        previous = [None, None]
        for i in range(count + 1):
            env = {"t": i * dt}
            dest = point([param(spec["target"], axis, env, 0.5) for axis in ("x", "y")])
            dx, dy = dest - start
            length = float(np.clip(np.hypot(dx, dy), abs(a - b) + 1e-8, a + b))
            phi = math.atan2(dy, dx)
            bend = math.acos(np.clip((length * length - a * a - b * b) / (2 * a * b), -1, 1)) * (
                -1 if spec.get("flip") else 1
            )
            theta = phi - math.atan2(b * math.sin(bend), a + b * math.cos(bend))
            elbow = start + a * np.array([math.cos(theta), math.sin(theta)])
            for j, (o, at, angle) in enumerate([(upper, start, theta), (lower, elbow, theta + bend)]):
                angle = math.degrees(angle)
                if previous[j] is not None:
                    angle += round((previous[j] - angle) / 360) * 360
                key(o, i, at, angle)
                previous[j] = angle
        return
    bodies = spec["bodies"]
    layers = targets([b["id"] for b in bodies])
    gravity = point(spec.get("gravity", [0, 1.3]))
    elastic = float(np.clip(spec.get("bounce", 0.75), 0, 1))
    r = np.array([b.get("radius", 0.05) for b in bodies], dtype=float)
    if not np.all((r > 0.001) & (r < min(1, aspect) / 2)):
        raise ValueError("Проверь радиус тела")
    masses = r * r
    pos = np.array([point([o.get("x", 0.5), o.get("y", 0.5)]) for o in layers])
    vel = np.array([point(b.get("velocity", [0, 0])) for b in bodies])
    for j, o in enumerate(layers):
        o["width"] = float(2 * r[j])
    steps = max(1, math.ceil(dt * 90))
    delta = dt / steps
    for i in range(count + 1):
        for j, o in enumerate(layers):
            key(o, i, pos[j], bodies[j].get("spin", 0) * i * dt)
        for _ in range(steps):
            vel += gravity * delta
            for j, body in enumerate(bodies):
                if "spring" in body:
                    anchor = point(body["spring"])
                    vel[j] += (
                        (anchor - pos[j]) * float(np.clip(body.get("stiffness", 18), 0, 120)) - vel[j] * 1.4
                    ) * delta
            pos += vel * delta
            for j in range(len(layers)):
                for k in range(j):
                    dist = pos[j] - pos[k]
                    length = math.hypot(*dist)
                    gap = r[j] + r[k] - length
                    if gap <= 0:
                        continue
                    normal = dist / length if length > 1e-8 else np.array([1.0, 0.0])
                    ratio = masses[k] / (masses[k] + masses[j])
                    pos[j] += gap * normal * ratio
                    pos[k] -= gap * normal * (1 - ratio)
                    impulse = -(1 + elastic) * min(0, float((vel[j] - vel[k]) @ normal))
                    vel[j] += impulse * normal * ratio
                    vel[k] -= impulse * normal * (1 - ratio)
                for axis, extent in enumerate((1, aspect)):
                    if pos[j, axis] < r[j]:
                        pos[j, axis] = r[j]
                        vel[j, axis] = abs(vel[j, axis]) * elastic
                    if pos[j, axis] > extent - r[j]:
                        pos[j, axis] = extent - r[j]
                        vel[j, axis] = -abs(vel[j, axis]) * elastic


NUMBER = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


def animated_svg(o, env):
    root = validate_svg(o["svg"])
    elements = {n.get("id"): n for n in root.iter() if n.get("id")}
    for ident, track in o["svg_tracks"].items():
        if ident not in elements:
            raise ValueError("Нет элемента SVG " + ident)
        el = elements[ident]
        properties = set().union(*(k.keys() for k in track.get("keys", [])), track.get("expr", {}).keys())
        for prop in properties - {"t", "ease", "morph"}:
            if prop not in (
                "x",
                "y",
                "cx",
                "cy",
                "r",
                "rx",
                "ry",
                "opacity",
                "stroke-width",
                "width",
                "height",
            ):
                raise ValueError("Неподдерживаемый атрибут SVG")
            el.set(prop, str(param(track, prop, env, float(el.get(prop, 0)))))
        if "to" in track:
            a = el.get("d", "")
            b = track["to"]
            if not a or NUMBER.sub("#", a) != NUMBER.sub("#", b) or re.search("[Aa]", a):
                raise ValueError("Для морфинга нужны совместимые пути без дуг A")
            progress = param(track, "morph", env, env["p"])
            dest = iter(map(float, NUMBER.findall(b)))

            def change(match, progress=progress, dest=dest):
                v = float(match[0])
                return f"{v + progress * (next(dest) - v):.5f}"

            el.set("d", NUMBER.sub(change, a))
    return ET.tostring(root, encoding="unicode")
