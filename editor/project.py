"""Версионированный JSON, проверка ссылок и атомарные операции по ID."""

import json
import re
from copy import deepcopy
from uuid import uuid4

from . import world3d
from .animation import bake
from .expressions import parse
from .legacy import FX_NAMES, effects_for, seconds, validate_svg

MODES = {
    "FAST": (854, 18, 26, 1),
    "NORMAL": (1280, 30, 20, 1),
    "PRO": (1920, 48, 17, 2),
    "ULTRA": (1920, 60, 15, 3),
}
EFFECTS = set(FX_NAMES) | set(
    "shader displace bloom directional radial trails glitch_hold neon crt fisheye mosaic mirror kaleidoscope posterize sharpen cartoon sketch halftone grade inpaint outline grain light_leak fog rays depth sort".split()
)
TRANSITIONS = set(
    "fade slide pop wipe dissolve zoom whip spin glitch luma circle burn blur liquid shader".split()
)
BLENDS = set(
    "normal add screen multiply overlay soft_light hard_light darken lighten difference exclusion dodge burn".split()
)
SOURCES = (
    "file",
    "text",
    "svg",
    "scene",
    "solid",
    "world3d",
    "group",
    "adjustment",
    "particles",
    "visualizer",
    "tone",
)
LIMIT = 350_000


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def fresh(prefix="l"):
    return prefix + "_" + uuid4().hex[:10]


def tree(p):
    yield p
    yield from p.get("scenes", {}).values()


def nodes(p):
    for root in tree(p):
        for name in ("layers", "audio", "effects"):
            for item in root.get(name, []):
                yield root[name], item
                for fx in item.get("effects", []):
                    yield item["effects"], fx


def find(p, uid):
    for collection, item in nodes(p):
        if item["id"] == uid:
            return collection, item
    raise ValueError("Нет объекта " + str(uid))


def check_keys(o):
    keys = o.get("keys", [])
    require(isinstance(keys, list) and len(keys) <= 240, "До 240 ключей")
    for k in keys:
        k["t"] = seconds(k.get("t"))
        for name, v in k.items():
            if name == "ease":
                require(
                    v
                    in (
                        "linear",
                        "in",
                        "out",
                        "smooth",
                        "in_out",
                        "hold",
                        "expo",
                        "spring",
                        "elastic",
                        "overshoot",
                        "bounce",
                    )
                    or isinstance(v, list)
                    and len(v) == 4
                    and all(type(x) in (float, int) and abs(x) <= 10 for x in v)
                    and 0 <= v[0] <= 1
                    and 0 <= v[2] <= 1,
                    "Проверь ease",
                )
            else:
                require(type(v) in (float, int) and abs(v) <= 1e6, "Ключи должны быть числовыми")
    keys.sort(key=lambda k: k["t"])
    for v in o.get("expr", {}).values():
        parse(v)
    if "path" in o:
        path = o["path"]
        require(
            4 <= len(path) <= 61
            and len(path) % 3 == 1
            and all(len(pt) == 2 and all(abs(x) <= 10 for x in pt) for pt in path),
            "Путь Безье требует 3n+1 точек",
        )
    if o.get("mask"):
        m = o["mask"]
        require(m.get("type", "rect") in ("rect", "ellipse", "polygon", "luma", "image"), "Проверь тип маски")
        if m.get("type") == "polygon":
            require(
                3 <= len(m["points"]) <= 100
                and all(len(pt) == 2 and all(abs(x) <= 10 for x in pt) for pt in m["points"]),
                "Проверь точки маски",
            )
        check_keys(m)


def check_shader(code):
    require(
        isinstance(code, dict) and code and set(code) <= set("rgba"), "Для shader укажи формулы каналов rgba"
    )
    for expr in code.values():
        parse(expr, True)


def normalize(plan, assets=(), draft=False):
    """assets — только локальные метаданные, пути и Telegram ID в план не попадают."""
    require(isinstance(plan, dict) and plan.get("version", 1) in (1, 2), "Неизвестная версия проекта")
    require(
        len(json.dumps(plan, ensure_ascii=False, allow_nan=False).encode()) <= LIMIT, "План слишком большой"
    )
    p = deepcopy(plan)
    p["version"] = 2
    p.setdefault("id", fresh("p"))
    p.setdefault(
        "mode",
        "ULTRA"
        if float(p.get("fps", 30)) > 48
        else "PRO"
        if p.get("quality") == "fullhd" or float(p.get("fps", 30)) > 30
        else "NORMAL",
    )
    require(p["mode"] in MODES and p.get("output", "video") in ("video", "gif", "png"), "Проверь mode и output")
    require(p.get("format", "vertical") in ("vertical", "horizontal", "square"), "Неизвестный формат")
    require(1 <= float(p.get("fps", 30)) <= 60, "FPS от 1 до 60")
    if p.get("camera"):
        check_keys(p["camera"])
    require(isinstance(p.get("scenes", {}), dict) and len(p.get("scenes", {})) <= 12, "До 12 сцен")
    movie_limit = world3d.MAX_MOVIE_SECONDS if world3d.standalone(p) else 90
    ids = set()

    def reg(o, prefix):
        ident = o.setdefault("id", fresh(prefix))
        require(
            isinstance(ident, str) and re.fullmatch(r"[\w-]{1,64}", ident) and ident not in ids,
            "ID должен быть уникальным",
        )
        ids.add(ident)
        check_keys(o)
        if o.get("mask", {}).get("type") == "image":
            f = o["mask"]["file"]
            require(
                type(f) == int and 1 <= f <= len(assets) and assets[f - 1]["kind"] == "photo",
                "Для маски нужно фото",
            )

    def fxlist(o, d):
        require(len(o.get("effects", [])) <= 16, "До 16 эффектов в цепочке")
        seen = {"source"}
        for fx in o.get("effects", []):
            reg(fx, "e")
            require(
                fx["id"] != "source" and all(fx[k] in seen for k in ("input", "second") if k in fx),
                "Можно ссылаться на source или предыдущий эффект той же цепочки",
            )
            seen.add(fx["id"])
            name = fx.setdefault("name", "custom")
            require(name in EFFECTS, "Неизвестный эффект " + str(name))
            a = seconds(fx.get("start"))
            b = seconds(fx.get("end"), d)
            require(0 <= a < b <= 90 and a < d, "Эффект вне клипа")
            fx["start"] = a
            if "end" in fx:
                fx["end"] = b
            if name == "shader":
                check_shader(fx.get("code"))
            elif name in FX_NAMES:
                effects_for({"effects": [fx]}, d)
            if name == "inpaint":
                require(fx.get("mask"), "Для inpaint нужна маска")

    for root in tree(p):
        length = seconds(root.get("duration"))
        layers = root.setdefault("layers", [])
        audio = root.setdefault("audio", [])
        require(isinstance(layers, list) and len(layers) <= 64 and (draft or layers), "Нужно от 1 до 64 слоёв")
        require(
            len(audio) <= 12 and (root is p or not audio),
            "Звук добавляй в основной проект, максимум 12 дорожек",
        )
        for o in layers + audio:
            reg(o, "l")
            types = [k for k in SOURCES if k in o]
            require(len(types) == 1, "У слоя должен быть один источник")
            kind = types[0]
            duration = 0
            if kind == "world3d":
                world3d.validate(o[kind])
            if kind == "group":
                require(o.get("group") is True, "Для группы укажи group=true")
            if kind == "adjustment":
                require(o.get("adjustment") is True, "Для корректирующего слоя укажи adjustment=true")
            if kind == "particles":
                require(
                    o["particles"] in ("snow", "rain", "fire", "sparks", "stars", "bounce"),
                    "Неизвестные частицы",
                )
            if kind == "file":
                f = o["file"]
                require(type(f) == int and 1 <= f <= len(assets), "Нет исходника №" + str(f))
                meta = assets[f - 1]
                kind = meta["kind"]
                duration = meta.get("duration", 0)
                o["asset"] = meta.get("id", f"file{f}")
            if o in audio:
                require(kind in ("sound", "video", "tone"), "Проверь звуковую дорожку")
            else:
                require(kind not in ("sound", "tone"), "Перемести звук в audio")
            for k in (
                "start",
                "offset",
                "phase",
                "fade_in",
                "fade_out",
                "audio_in",
                "audio_out",
                "transition_seconds",
                "freeze",
            ):
                if k in o:
                    o[k] = seconds(o[k])
            a = o.setdefault("start", 0)
            offset = o.get("offset", 0)
            require(not duration or offset < duration, "Смещение за пределами исходника")
            require(0.125 <= o.get("speed", 1) <= 8, "Скорость от 0.125 до 8")
            default = (
                a + (duration - offset) / o.get("speed", 1)
                if duration and not o.get("loop")
                else length or a + 3
            )
            if o.get("duration") is not None:
                default = a + seconds(o["duration"])
            end = seconds(o.get("end"), default)
            if length:
                end = min(end, length)
            require(a < end <= movie_limit, "Проверь границы слоя " + o["id"])
            o["end"] = end
            d = o.get("span", end - a + o.get("phase", 0))
            require(0 < d <= movie_limit + 0.00001 and d + 1e-6 >= end - a + o.get("phase", 0), "Проверь span")
            require(o.get("blend", "normal") in BLENDS, "Неизвестное смешивание")
            require(o.get("transition", "fade") in TRANSITIONS, "Неизвестный переход")
            if o.get("transition") == "shader":
                check_shader(o.get("transition_code"))
            if kind == "svg":
                validate_svg(o["svg"])
                require(len(o.get("svg_tracks", {})) <= 40, "До 40 анимированных частей SVG")
                for track in o.get("svg_tracks", {}).values():
                    check_keys(track)
            if kind == "text":
                require(isinstance(o["text"], str) and 0 < len(o["text"]) <= 420, "Длина текста 1–420")
            if kind == "scene":
                require(o["scene"] in p.get("scenes", {}), "Нет вложенной сцены")
            prev = -1
            require(len(o.get("ramp", [])) <= 60, "Слишком много участков скорости")
            for k in o.get("ramp", []):
                require(
                    prev < k["t"] <= 90 and k["t"] >= 0 and 0.125 <= k["speed"] <= 8, "Проверь кривую скорости"
                )
                prev = k["t"]
            fxlist(o, d)
        root["duration"] = length or max((i["end"] for i in layers + audio), default=3)
        require(0.03 <= root["duration"] <= movie_limit, f"Длительность от 0.03 до {movie_limit} секунд")
        fxlist(root, root["duration"])
        by_id = {i["id"]: i for i in layers}
        for layer in layers:
            cur = layer
            seen = set()
            while cur.get("parent"):
                key = cur["parent"]
                require(key in by_id and key not in seen and len(seen) < 10, "Ошибка родительских связей")
                seen.add(key)
                cur = by_id[key]
    visits = []

    def count(root, depth):
        require(depth <= 4 and len(visits) < 160, "Слишком много вложений или цикл сцен")
        for o in root["layers"]:
            visits.append(o)
            if "scene" in o:
                count(p["scenes"][o["scene"]], depth + 1)

    count(p, 0)
    used = len(visits)
    main = visits.copy()
    for scene in p.get("scenes", {}).values():
        visits.clear()
        count(scene, 0)
    visits = main
    require(used <= 160 and len(ids) <= 320, "Проект слишком сложный")
    for root in tree(p):
        for o in root["layers"]:
            active = [l for l in root["layers"] if l["start"] <= o["start"] < l["end"]]
            require(
                len(active) <= 12
                and sum("file" in l and assets[l["file"] - 1]["kind"] == "video" for l in active) <= 5,
                "Слишком много активных слоёв",
            )
    require(
        sum(
            l["end"] - l["start"]
            for l in visits
            if l.get("remove_bg") in ("auto", True) and "file" in l and assets[l["file"] - 1]["kind"] == "video"
        )
        <= 15,
        "Автомаска видео до 15 секунд",
    )
    require(len(json.dumps(p, ensure_ascii=False, allow_nan=False).encode()) <= LIMIT, "Уменьши размер плана")
    return p


def clone(o):
    new = deepcopy(o)
    new["id"] = fresh()
    remap = {}
    for fx in new.get("effects", []):
        for k in ("input", "second"):
            if k in fx:
                fx[k] = remap.get(fx[k], fx[k])
        remap[fx["id"]] = fresh("e")
        fx["id"] = remap[fx["id"]]
    return new


def trim(o, a, b):
    require(o["start"] <= a < b <= o["end"], "Обрезка должна быть внутри клипа")
    o.setdefault("span", o["end"] - o["start"] + o.get("phase", 0))
    o["phase"] = o.get("phase", 0) + a - o["start"]
    o["start"] = a
    o["end"] = b


def edit(original, actions, assets=(), draft=False):
    """При ошибке ни одна операция пакета не меняет исходный проект."""
    p = deepcopy(original)
    require(isinstance(actions, list) and 0 < len(actions) <= 64, "Нужно 1–64 операции")
    for action in actions:
        op = action["op"]
        data = deepcopy(action.get("data", {}))
        uid = action.get("id")
        root = p["scenes"][action["scene"]] if action.get("scene") else p
        if op == "settings":
            require(
                not {"layers", "scenes", "effects", "audio", "id", "version"}.intersection(data),
                "Настраивай только параметры проекта",
            )
            root.update(data)
        elif op == "scene":
            require(uid and uid not in p.setdefault("scenes", {}), "Укажи новый ID сцены")
            p["scenes"][uid] = data
        elif op in ("add", "audio", "effect"):
            parent = find(p, uid)[1] if uid and op == "effect" else root
            if op != "effect" and uid:
                data["id"] = uid
            parent.setdefault({"add": "layers", "audio": "audio", "effect": "effects"}[op], []).append(data)
        elif op in ("physics", "ik"):
            bake(root, p.get("format", "vertical"), op, data)
        elif op == "range":
            a, b = action["start"], action["end"]
            require(0 <= a < b <= root["duration"], "Неверный диапазон")
            ripple = action.get("ripple", False)
            for key in ("layers", "audio"):
                out = []
                for o in root[key]:
                    start, end = o["start"], o["end"]
                    if end <= a:
                        out.append(o)
                        continue
                    if start < a:
                        left = clone(o) if end > b else o
                        trim(left, start, a)
                        out.append(left)
                    if end > b:
                        if start < b:
                            trim(o, b, end)
                        if ripple:
                            o["start"] -= b - a
                            o["end"] -= b - a
                        out.append(o)
                root[key] = out
            if ripple:
                root["duration"] -= b - a
        else:
            group, o = find(p, uid)
            if op == "update":
                require("id" not in data, "ID неизменяем")
                for key, v in data.items():
                    if v is None:
                        o.pop(key, None)
                    else:
                        o[key] = v
            elif op == "delete":
                group.remove(o)
            elif op == "duplicate":
                other = clone(o)
                other.update(data)
                group.insert(group.index(o) + 1, other)
            elif op == "split":
                other = clone(o)
                if action.get("new_id"):
                    other["id"] = action["new_id"]
                trim(other, action["at"], o["end"])
                trim(o, o["start"], action["at"])
                group.insert(group.index(o) + 1, other)
            elif op == "trim":
                trim(o, action.get("start", o["start"]), action.get("end", o["end"]))
            elif op == "move":
                delta = action.get("start", o["start"]) - o["start"]
                o["start"] += delta
                o["end"] += delta
                if "track" in action:
                    o["track"] = action["track"]
            else:
                raise ValueError("Неизвестная операция " + str(op))
        p = normalize(p, assets, True)
    return normalize(p, assets, draft)
