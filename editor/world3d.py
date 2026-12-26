"""Low-poly CPU renderer. World units, Y up, camera angles in degrees."""

import math
import re
from functools import lru_cache

import cv2 as cv
import numpy as np

DEFAULT_CAMERA = [[-36, 19, 7, 0, 1, 0, 42], [44, 12, 5.6, 0, 1, 0, 42]]
LIGHT = np.array([-0.48, 0.80, 0.36])
NEAR = 0.08


MAX_MOVIE_SECONDS = 300


def standalone(plan):
    layers = plan.get("layers")
    return (
        plan.get("output", "video") == "video"
        and isinstance(layers, list)
        and len(layers) == 1
        and isinstance(layers[0], dict)
        and "world3d" in layers[0]
        and not plan.get("audio")
        and not plan.get("scenes")
        and not plan.get("effects")
        and not layers[0].get("effects")
    )


def validate(scene):
    def check(ok, reason):
        if not ok:
            raise ValueError("3D · " + reason)

    def vector(v, n=3):
        check(
            isinstance(v, list) and len(v) == n and all(type(x) in (int, float) and abs(x) <= 3600 for x in v),
            f"нужно {n} чисел",
        )

    def color(s):
        check(isinstance(s, str) and re.fullmatch("#[0-9a-fA-F]{6}", s), "цвет в формате #RRGGBB")

    check(isinstance(scene, dict), "нужен объект сцены")
    for k in ("sky", "horizon", "ground"):
        if k in scene and not (k == "ground" and scene[k] is None):
            color(scene[k])

    def timed(values, width):
        check(isinstance(values, list) and 2 <= len(values) <= 32, "нужно 2–32 ключа движения")
        prev = -1
        for row in values:
            vector(row, width)
            check(0 <= row[0] <= 1 and row[0] > prev, "время ключей должно расти от 0 до 1")
            prev = row[0]

    path = scene.get("camera", DEFAULT_CAMERA)
    check(isinstance(path, list) and 1 <= len(path) <= 8, "нужно 1–8 точек камеры")
    if "cameraKeys" in scene:
        timed(scene["cameraKeys"], 8)
        path = [r[1:] for r in scene["cameraKeys"]]
    for point in path:
        vector(point, 7)
        check(
            abs(point[1]) <= 89 and 0.25 <= point[2] <= 300 and 15 <= point[6] <= 100,
            "проверь наклон, радиус и угол обзора",
        )
    items = scene.get("objects")
    check(isinstance(items, list) and 1 <= len(items) <= 64, "нужно 1–64 объекта")
    ids = set()
    for obj in items:
        check(
            isinstance(obj, dict) and obj.get("shape") in ("box", "sphere", "cylinder", "cone"),
            "формы box, sphere, cylinder, cone",
        )
        if "parent" in obj:
            check(isinstance(obj["parent"], str) and obj["parent"] in ids, "родитель должен идти раньше детали")
        if "id" in obj:
            name = obj["id"]
            check(isinstance(name, str) and 0 < len(name) <= 48 and name not in ids, "нужен уникальный id")
            ids.add(name)
        if "motion" in obj:
            timed(obj["motion"], 7)
        for k in ("pos", "to", "rot", "spin", "size"):
            if k in obj:
                vector(obj[k])
        check(all(0.005 <= x <= 300 for x in obj.get("size", [])), "размеры от 0.005 до 300")
        color(obj.get("color", "#E99A55"))


def rgb(s):
    return np.array(list(bytes.fromhex(s[1:])), dtype="f")


def interpolate(keys, p):
    """Ease between timed poses using the full movie clock, including across render batches."""
    if p <= keys[0][0]:
        return np.array(keys[0][1:], dtype=float)
    for a, b in zip(keys, keys[1:]):
        if p <= b[0]:
            u = (p - a[0]) / (b[0] - a[0])
            u = u * u * (3 - 2 * u)
            return np.array(a[1:]) * (1 - u) + np.array(b[1:]) * u
    return np.array(keys[-1][1:], dtype=float)


def camera_at(scene, p):
    # de Casteljau with eased time: no jerks at control points, no yaw wrap at 360°.
    path = (
        np.array([interpolate(scene["cameraKeys"], p)])
        if "cameraKeys" in scene
        else np.array(scene.get("camera", DEFAULT_CAMERA), dtype=float)
    )
    u = p * p * (3 - 2 * p)
    while len(path) > 1:
        path = path[:-1] * (1 - u) + path[1:] * u
    yaw, pitch, radius, x, y, z, fov = path[0]
    a, b = math.radians(yaw), math.radians(pitch)
    back = np.array([math.sin(a) * math.cos(b), math.sin(b), math.cos(a) * math.cos(b)])
    right = np.array([math.cos(a), 0, -math.sin(a)])
    return np.array([x, y, z]) + radius * back, np.array([right, np.cross(right, back), -back]), fov


def rotate(angles):
    x, y, z = np.radians(angles)
    a, b, c = np.cos([x, y, z])
    i, j, k = np.sin([x, y, z])
    return (
        np.array([[c, -k, 0], [k, c, 0], [0, 0, 1]])
        @ np.array([[b, 0, j], [0, 1, 0], [-j, 0, b]])
        @ np.array([[1, 0, 0], [0, a, -i], [0, i, a]])
    )


@lru_cache(maxsize=4)
def geometry(shape):
    """Convex faces, triangles repeat their last vertex. Unit diameter."""
    if shape == "box":
        face = np.array([[-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]])
        return np.array([np.roll(face * s, k, axis=1) for s in (1, -1) for k in range(3)]) * 0.5
    n = 12 if shape == "sphere" else 16
    angles = np.arange(n) * 2 * math.pi / n

    def ring(y, r):
        return np.stack([np.cos(angles) * r, np.full(n, y), np.sin(angles) * r], axis=1)

    if shape == "sphere":
        rings = [ring(math.sin(a), math.cos(a)) for a in np.linspace(-math.pi / 2, math.pi / 2, 9)]
    else:
        rings = [ring(-1, 0), ring(-1, 1)]
        if shape == "cylinder":
            rings.append(ring(1, 1))
        rings.append(ring(1, 0))
    faces = []
    for bottom, top in zip(rings, rings[1:]):
        for i in range(n):
            face = [bottom[i - 1], bottom[i], top[i], top[i - 1]]
            if np.linalg.norm(face[0] - face[1]) < 1e-8:
                face = face[1:] + face[:1]
            faces.append(face)
    return np.array(faces) * 0.5


def clip_near(face):
    points = []
    for i, cur in enumerate(face):
        prev = face[i - 1]
        if (cur[2] >= NEAR) != (prev[2] >= NEAR):
            points.append(prev + (cur - prev) * ((NEAR - prev[2]) / (cur[2] - prev[2])))
        if cur[2] >= NEAR:
            points.append(cur)
    return np.array(points)


def frame(scene, width, height, p, *, on_empty=None):
    eye, basis, fov = camera_at(scene, p)
    focal = min(width, height) * 0.5 / math.tan(math.radians(fov) / 2)
    center = np.array([width / 2, height / 2])
    xs = (np.arange(width, dtype="f") - center[0].item()) / focal
    ys = (np.arange(height, dtype="f") - center[1].item()) / focal
    # A ray through a scanline has constant vertical component (no camera roll).
    dy = (ys * basis[1, 1] + basis[2, 1]).astype("f")
    horizon = rgb(scene.get("horizon", "#FFD6B0"))
    sky = rgb(scene.get("sky", "#395DA4"))
    rows = horizon + (sky - horizon) * np.clip(dy[:, None] * 2.6, 0, 1)
    depth = np.zeros((height, width), dtype="f")
    shadow = np.zeros((height, width), np.uint8)
    ground = scene.get("ground", "#57637E")
    if ground and eye[1] > NEAR:
        inv = np.maximum(-dy / eye[1], 0)
        depth[:] = inv[:, None]
        rows += (rgb(ground) - rows) * (1 - np.exp(-inv[:, None] * 28))
    image = np.empty((height, width, 4), np.uint8)
    image[:, :, :3] = rows[:, None, :]
    image[:, :, 3] = 255

    parents = {}
    batches = []
    for obj in scene["objects"]:
        start = np.array(obj.get("pos", [0, 0.5, 0]))
        pos = start + (np.array(obj.get("to", start)) - start) * p
        angles = np.array(obj.get("rot", [0, 0, 0]))
        if "motion" in obj:
            pose = interpolate(obj["motion"], p)
            pos, angles = pose[:3], pose[3:]
        r = rotate(angles + np.array(obj.get("spin", [0, 0, 0])) * p)
        if "parent" in obj:
            origin, parent = parents[obj["parent"]]
            pos, r = origin + parent @ pos, parent @ r
        if "id" in obj:
            parents[obj["id"]] = pos, r
        faces = (geometry(obj["shape"]) * obj.get("size", [1, 1, 1])) @ r.T + pos
        if ground and eye[1] > NEAR:
            flat = faces.reshape(-1, 3)
            flat = (flat - flat[:, 1:2] * (LIGHT / LIGHT[1]) - eye) @ basis.T
            if flat[:, 2].min() > NEAR:
                xy = flat[:, :2] * (focal / flat[:, 2:]) + center
                hull = cv.convexHull(np.clip(xy, -30000, 30000).astype("i"))
                cv.fillConvexPoly(shadow, hull, 85)
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
        normals[np.sum(normals * (faces[:, 0] - pos), axis=1) < 0] *= -1
        dist = np.sum(normals * (faces[:, 0] - eye), axis=1)
        keep = dist < -1e-6
        normals = normals[keep]
        view = (faces[keep] - eye) @ basis.T
        light = np.maximum(normals @ LIGHT, 0)[:, None]
        shade = rgb(obj.get("color", "#E99A55")) * (np.array([0.53, 0.56, 0.64]) + light * 0.64)
        shade += np.array([15, 19, 32]) * np.maximum(0, -normals[:, 1:2])
        batches.append((view, (normals @ basis.T) / dist[keep, None], np.clip(shade, 0, 255).astype("uint8")))

    if shadow.any():
        factor = 255 - cv.GaussianBlur(shadow, (0, 0), max(1, width / 480))
        image[:, :, :3] = cv.multiply(image[:, :, :3], cv.cvtColor(factor, cv.COLOR_GRAY2RGB), scale=1 / 255)
    drawn = False
    for faces, planes, colors in batches:
        if not len(faces):
            continue
        screen = faces[:, :, :2] * (focal / np.maximum(faces[:, :, 2:], NEAR)) + center
        for face, xy, plane, color in zip(faces, screen, planes, colors):
            if face[:, 2].min() < NEAR:
                face = clip_near(face)
                if len(face) < 3:
                    continue
                xy = face[:, :2] * (focal / face[:, 2:]) + center
            xy = np.rint(np.clip(xy, -30000, 30000)).astype("i")
            x, y, w, h = cv.boundingRect(xy)
            x0, y0, x1, y1 = max(0, x), max(0, y), min(width, x + w), min(height, y + h)
            if x1 <= x0 or y1 <= y0:
                continue
            mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
            cv.fillConvexPoly(mask, xy - np.int32([x0, y0]), 1)
            # Reciprocal depth is affine in screen space, including intersecting objects.
            a, b, c = plane.astype("f")
            z = a * xs[x0:x1] + (b * ys[y0:y1, None] + c)
            region = depth[y0:y1, x0:x1]
            visible = (mask != 0) & (z > region)
            drawn = drawn or visible.any()
            np.copyto(region, z, where=visible)
            image[y0:y1, x0:x1, :3][visible] = color
    if not drawn and on_empty:
        on_empty()
    return cv.GaussianBlur(image, (3, 3), 0.55)
