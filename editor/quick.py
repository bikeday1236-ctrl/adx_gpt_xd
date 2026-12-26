"""Разбор запросов и иерархическая анимация векторных сцен."""

import math
import re
import xml.etree.ElementTree as ET

from . import production, scene3d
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


MINUTES = re.compile(
    r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(?:мин(?:ут[аыу]?)?|хв(?:илин[аиу]?)?|min(?:utes?|s)?)(?![a-zа-я])", re.I
)


def intent(request):
    if scene3d.DEMO.fullmatch(request.strip()):
        return "video"
    # An edit of an existing attachment is not a request to generate a new clip.
    if production.separate_outputs(request) or production.source_request(request):
        return None
    match = MOVIE.search(request)
    new_movie = bool(
        match
        and production.POST.search(request[match.end() :])
        and not re.search(r"\b(?:[эе]дит|монтаж|из|с)\b", request[: match.start()], re.I)
    )
    if not (
        CREATE.search(request.strip())
        or re.match(
            r"^(?:(?:3\s*[дd]|тр[её]хмерн\w*)[ -]+)?(?:видео|фото|картинка|анимация|ролик)\s+[^?]+$",
            request.strip(),
            re.I,
        )
    ) or re.search(
        r"\b(?:из|с|по) (?:этих|этого|этой|моих|моего|моей|фото|видео|файла)|прошл\w*|предыдущ\w*|замени|коллаж|как (?:сделать|создать)|скрипт|инструкци\w*|промп?т|код для",
        request,
        re.I,
    ):
        return None
    if not new_movie and re.search(r"монтаж|\b(?:[эе]дит|edit)\b|обрежь|субтитр\w*", request, re.I):
        return None
    if match:
        if scene3d.REQUEST.search(request) and not re.search(r"\b(гиф|gif)\b", request, re.I):
            return "video"
        if not 1 <= duration(request) <= 15:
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
    brief = f"""Ты художник-аниматор. Выдай только законченный <svg viewBox="0 0 {size}">...</svg> до 4600 токенов.
Сохрани именно заданных героев, место, стиль, действие и ракурс. Перед рисованием продумай композицию и контакт рук, предметов и земли. Крупные читаемые силуэты, выразительные лица, детальные кривые, согласованный контур, свет, полутени, блики, глубина и гармоничная палитра. Не своди персонажей к кружкам и палкам. Не добавляй надписи без запроса. Градиенты внутри defs. Нельзя image, use, CSS, filter, animate, скрипты и внешние ссылки."""
    if kind != "png":
        brief += """
Это анимация. Сначала нарисуй фон на весь кадр, затем минимум два согласованных движения героя и деталей. Движущиеся элементы размечай на g. Единицы viewBox, время в секундах.
data-dx и data-dy задают полный сдвиг за ролик, data-turn поворот в градусах. data-bob задаёт амплитуду вертикального движения, data-swing амплитуду качания в градусах, data-period период. Для любого поворота укажи data-cx и data-cy в координатах сцены, не используй transform на подвижной группе и её предках.
Дочерние группы автоматически следуют за родителем. Объедини части тела, транспорт и пассажира общим родителем. Внутри него отдельно анимируй голову, конечности, вращение колёс и другие важные части. НЕ дублируй сдвиг родителя. Все части одного колеса должны быть внутри одной вращающейся группы, первая фигура в ней — окружность шины. Передние детали перекрывают задние. До 6 движущихся групп и 12 слоёв вместе с фоном. Не выводи героя из кадра без просьбы. Не заменяй действие движением камеры."""
    return fmt, brief


def duration(request):
    timestamp = re.search(r"(?<![\d:])(?!9:16\b)(0?[0-9]):([0-5]\d)(?![\d:])", request)
    if timestamp:
        return int(timestamp[1]) * 60 + int(timestamp[2])
    request = re.sub(r"\b(?:одну|одна)\s+минут[уа]\b", "1 мин", request, flags=re.I)
    minutes = MINUTES.search(request)
    if minutes:
        rest = request[minutes.end() :]
        seconds = LENGTH.match(re.sub(r"^[ .,]*(?:и\s+)?", "", rest, flags=re.I))
        return 60 * float(minutes[1].replace(",", ".")) + (
            float(seconds[1].replace(",", ".")) if seconds else 0
        )
    length = LENGTH.search(request)
    if length:
        return float(length[1].replace(",", "."))
    if re.search(r"\b(?:на |одну )?минут[уа]\b", request, re.I):
        return 60
    return 4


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
    seconds = duration(request)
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
    motion = ("dx", "dy", "turn", "bob", "swing")
    moving = {n for n in root.iter() if any(n.get("data-" + k) for k in motion)}
    if not moving:
        raise ValueError("Нет движения. Добавь data-dx, data-dy или data-swing для действия героя.")

    def push(**fields):
        if len(layers) >= 12:
            raise ValueError("Больше 12 слоёв. Объедини неподвижные детали.")
        ident = f"part{len(layers)}"
        layers.append(dict(id=ident, **fields))
        return ident

    def pose(node):
        def num(k, default=0):
            value = float(node.get("data-" + k, default))
            if not math.isfinite(value) or abs(value) > 100000:
                raise ValueError("Проверь числовые атрибуты движения")
            return value

        dx, dy, turn, bob, swing = (num(k) for k in motion)
        ax, ay = num("cx", x + w / 2), num("cy", y + h / 2)
        if turn or swing:
            # Concentric spinning parts must rotate around their own hub.
            first = node[0] if tag(node) == "g" and len(node) else node
            if turn and tag(first) == "circle" and "transform" not in first.attrib:
                ax, ay = float(first.get("cx", 0)), float(first.get("cy", 0))
            elif not all("data-" + k in node.attrib for k in ("cx", "cy")):
                raise ValueError("Укажи data-cx и data-cy центра вращения")
            if not all(math.isfinite(n) for n in (ax, ay)):
                raise ValueError("Проверь центр вращения")
        ax, ay = (ax - x) / w, (ay - y) / h
        if not any((dx, dy, turn, bob, swing)):
            raise ValueError("У группы нет движения")
        fields = dict(ax=ax, ay=ay, x=ax, y=ay)
        if dx or dy or turn:
            fields["keys"] = [dict(t=seconds, x=ax + dx / w, y=ay + dy / h, rotate=turn, ease="linear")]
        if bob or swing:
            wave = f"sin(2*pi*t/{max(0.12, num('period', 1))})"
            fields["expr"] = {}
            if bob:
                fields["expr"]["y"] = f"{ay}+{dy / h}*p+{bob / h}*{wave}"
            if swing:
                fields["expr"]["rotate"] = f"{turn}*p+{swing}*{wave}"
        return fields

    def split(container, wrappers, parent=None):
        pending = []

        def emit(nodes, **fields):
            doc = ET.Element(root.tag, root.attrib)
            doc.extend(defs)
            target = doc
            for wrapper in wrappers:
                target = ET.SubElement(target, wrapper.tag, wrapper.attrib)
            target.extend(nodes)
            push(svg=ET.tostring(doc, encoding="unicode"), **fields, **({"parent": parent} if parent else {}))

        for node in container:
            if tag(node) in ("defs", "title", "desc"):
                continue
            nested = any(sub in moving for sub in node.iter() if sub is not node)
            if node not in moving and not nested:
                pending.append(node)
                continue
            if pending:
                emit(pending)
                pending = []
            if any("transform" in g.attrib for g in (*wrappers, node)):
                raise ValueError("Убери transform у подвижной группы и её предков")
            fields = pose(node) if node in moving else {}
            if not nested:
                emit([node], **fields)
                continue
            if tag(node) != "g" or len(wrappers) >= 5:
                raise ValueError("Упрости вложенность групп движения")
            link = parent
            if fields:
                link = push(group=True, **fields, **({"parent": parent} if parent else {}))
            split(node, wrappers + [node], link)
        if pending:
            emit(pending)

    split(root, [])
    if not any("keys" in layer or "expr" in layer for layer in layers):
        raise ValueError("Не вижу движения объектов")
    return dict(output=kind, format=fmt, mode="NORMAL", fps=30, duration=seconds, layers=layers)
