"""Однопроходная генерация иллюстраций и коротких сцен без JSON от модели."""

import math
import re
import xml.etree.ElementTree as ET

from .legacy import validate_svg

CREATE = re.compile(
    r"^(?:(?:пожалуйста|можешь|бот|мне|пж)[ ,]+)*(?:[сз]дела(?:й|ть)|созда(?:й|ть)|[сз]генерируй|нарисуй|анимируй|зроби|намалюй|створи|make|draw|generate)\b",
    re.I,
)
MOVIE = re.compile(r"\b(?:видео|відео|ролик|анимац\w*|анімац\w*|мультик|анимируй|video|гиф|gif)\b", re.I)
STILL = re.compile(
    r"\b(?:фото|картинк\w*|изображени\w*|рисунок|иконк\w*|логотип\w*|постер\w*|нарисуй|намалюй|draw|image|photo)\b",
    re.I,
)
LENGTH = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(?:с(?:ек\w*)?|s(?:ec\w*)?)\b", re.I)


def intent(request):
    if not (
        CREATE.search(request.strip())
        or re.match(r"^(видео|фото|картинка|анимация|ролик)\s+[^?]+$", request.strip(), re.I)
    ) or re.search(
        r"\b(?:из|с|по) (?:этих|этого|этой|моих|моего|моей|фото|видео|файла)|прошл\w*|предыдущ\w*|замени|монтаж|эдит|коллаж|обрежь|субтитр\w*|как (?:сделать|создать)|скрипт|инструкци\w*|промп?т|код для",
        request,
        re.I,
    ):
        return None
    if MOVIE.search(request):
        length = LENGTH.search(request)
        if (
            length
            and not 1 <= float(length[1].replace(",", ".")) <= 15
            or re.search(r"\d\s*(мин|minute)", request, re.I)
        ):
            return None
        return "gif" if re.search(r"\b(гиф|gif)\b", request, re.I) else "video"
    return "png" if STILL.search(request) else None


def prompt(request, kind):
    fmt = (
        "vertical"
        if re.search("9[:хx]16|вертикал", request, re.I)
        else "horizontal"
        if re.search("16[:хx]9|горизонтал", request, re.I)
        else "square"
        if kind == "png" or re.search("1:1|квадрат", request, re.I)
        else "horizontal"
    )
    size = {"horizontal": "800 450", "vertical": "450 800", "square": "640 640"}[fmt]
    brief = f"""Нарисуй оригинальную детальную векторную иллюстрацию. Ответ только готовый <svg viewBox="0 0 {size}">...</svg>. До 1700 токенов. Яркий выразительный силуэт, аккуратная композиция, детали персонажа и окружения. Без внешних ссылок, image, use, CSS, filter, animate и скриптов."""
    if kind != "png":
        brief += """ Это слои анимации. Вначале неподвижный фон. Движущиеся части помести в отдельные прямые дочерние группы <g data-dx="180" data-dy="0">...</g>. dx и dy задают сдвиг в единицах viewBox от начальной нарисованной позы к последней. Обязательно задай движение главного объекта! До 6 движущихся групп. Оставь место для движения. Колёсам задай общий сдвиг с машиной и data-turn="720" data-cx="200" data-cy="300" вокруг их центра."""
    return fmt, brief


def unpack(answer, request, kind, fmt):
    found = re.search(r"<svg\b.*?</svg\s*>", answer, re.S | re.I)
    if not found or len(found[0]) > 60000:
        raise ValueError("Нет полного SVG")
    raw = re.sub(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[\da-fA-F]+;)", "&amp;", found[0])
    root = validate_svg(raw)
    if not len(root):
        raise ValueError("Пустой рисунок")
    if kind == "png":
        return dict(output=kind, mode="NORMAL", format=fmt, duration=1, layers=[dict(svg=raw)])
    length = LENGTH.search(request)
    duration = float(length[1].replace(",", ".")) if length else 4
    x, y, w, h = map(
        float,
        root.get(
            "viewBox", {"horizontal": "0 0 800 450", "vertical": "0 0 450 800", "square": "0 0 640 640"}[fmt]
        )
        .replace(",", " ")
        .split(),
    )
    if not 1 <= w <= 10000 or not 1 <= h <= 10000:
        raise ValueError("Размер сцены")

    def tag(node):
        return node.tag.split("}")[-1]

    defs = [v for v in root if tag(v) == "defs"]
    layers = []
    still = []

    def add(nodes, **fields):
        doc = ET.Element(root.tag, root.attrib)
        doc.extend(defs + nodes)
        layers.append(dict(svg=ET.tostring(doc, encoding="unicode"), **fields))

    for node in root:
        if tag(node) in ("defs", "title", "desc"):
            continue

        def num(k, default=0, node=node):
            value = float(node.get("data-" + k, default))
            return value if math.isfinite(value) else default

        dx, dy, turn = num("dx") / w, num("dy") / h, num("turn")
        if not (dx or dy or turn) or len(layers) >= 10:
            still.append(node)
            continue
        if still:
            add(still)
            still = []
        ax = (num("cx", x + w / 2) - x) / w
        ay = (num("cy", y + h / 2) - y) / h
        add(
            [node],
            ax=ax,
            ay=ay,
            x=ax,
            y=ay,
            keys=[dict(t=duration, x=ax + dx, y=ay + dy, rotate=turn, ease="linear")],
        )
    if still:
        add(still)
    if not layers:
        raise ValueError("Нет видимых элементов")
    plan = dict(output=kind, format=fmt, mode="FAST", fps=15, duration=duration, layers=layers)
    if not any("keys" in l for l in layers):
        plan["camera"] = dict(keys=[dict(t=duration, scale=1.13, x=0.47)])
    return plan
