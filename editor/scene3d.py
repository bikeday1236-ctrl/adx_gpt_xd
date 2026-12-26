"""Language interface and built-in lighthouse for the 3D layer."""

import math
import re

from .world3d import validate

REQUEST = re.compile(r"(?<!\w)(?:3\s*[дd]|три\s*д|тр[её]хмерн\w*|тривимірн\w*)\b", re.I)

GUIDE = """world3d — один объект с полями sky, horizon, ground (цвета #RRGGBB), camera и objects.
Y вверх, пол Y=0, центр сюжета рядом с [0,1,0]. До 64 объектов. Пример объекта
{"id":"body","shape":"box","size":[2,1,1],"color":"#D44124","pos":[-1,0.5,0],"to":[1,0.5,0],"rot":[0,0,0],"spin":[0,90,0]}.
shape только box, sphere, cylinder или cone, у последних ось Y. size — полные габариты XYZ. pos — центр, to — конечная позиция. rot — начальные углы XYZ в градусах, spin — поворот за ролик. У деталей parent — id уже описанного объекта, тогда координаты и углы локальные, без наследования масштаба.
camera — от 1 до 8 точек одной кривой Безье. Пример [[-40,18,7,0,1,0,42],[40,10,5,0,1,0,42]]. Каждая точка содержит ровно 7 чисел [азимут,угол подъёма,радиус,цель X,цель Y,цель Z,угол обзора]. Углы в градусах, азимут 0 со стороны +Z, 360 для полного оборота от 0. Наклон от -89 до 89, радиус 0.25–300, обзор 15–100 по короткой стороне кадра. Движение уже сглажено."""
PROMPT = (
    """Спроектируй объёмную low-poly анимацию согласно запросу. Верни только JSON самого объекта world3d без обёртки и без кода. Не пиши SVG или Python. Сохрани тему и действие. Собери узнаваемые объекты из деталей, проработай окружение и палитру. Проверь опору, пропорции и видимость главного объекта на всей траектории. Задай движение деталей и плавный пролёт камеры с нужным ракурсом. Без неподвижных кадров. """
    + GUIDE
)


LONG_GUIDE = """
Для длинного ролика разбей действие на этапы, покажи развитие и завершение. Используй cameraKeys вместо camera, от 2 до 32 ключей [t,азимут,подъём,радиус,X,Y,Z,обзор]. Для главных подвижных объектов задай motion вместо pos/to/rot, 2–32 ключа [t,x,y,z,rx,ry,rz] в системе родителя. spin дополнительно вращает объект весь ролик. Во всех ключах t — доля всего ролика, строго возрастает от 0 до 1. Между ключами плавная интерполяция. Меняй постановку и движение по сюжету, не зацикливай один короткий фрагмент.
"""


BASE_PASS = """
Сейчас первый этап. Выдай самостоятельный компактный world3d до 16 объектов. Сразу верни JSON. Нужны узнаваемые силуэты главных героев и предметов, их взаимодействие, движение и камера. Назначь id объектам, на которые будут крепиться части. Мелкие детали будут добавлены отдельно."""
DETAIL_PASS = """Дополни уже готовую сцену. Верни только JSON {"objects":[...]} с НОВЫМИ деталями героя, предметов и окружения. До 24 новых объектов. Не повторяй существующие объекты и id. Крепи детали к существующим id через parent, используй локальные координаты. Не меняй движение и камеру."""


def add_details(base, extra):
    if (
        not isinstance(extra, dict)
        or not isinstance(extra.get("objects"), list)
        or not 1 <= len(extra["objects"]) <= 24
    ):
        raise ValueError("Проверь дополнительные объекты сцены.")
    scene = {**base, "objects": [*base["objects"], *extra["objects"]]}
    validate(scene)
    return scene


def plan(scene, kind, fmt, seconds):
    validate(scene)
    return dict(
        output=kind,
        format=fmt,
        duration=seconds,
        mode="NORMAL",
        fps=24 if seconds > 15 else 30,
        layers=[dict(id="world", world3d=scene)],
    )


DEMO = re.compile(
    r"(?:демо\s*3\s*[дd]|3\s*[дd]\s*демо)(?:\s+\d+(?:[.,]\d+)?\s*(?:с(?:ек\w*)?|s|мин(?:ут[аыу]?)?))?[.! ]*",
    re.I,
)


def demo(request):
    if not DEMO.fullmatch(request.strip()):
        return None
    objects = []

    def add(shape, pos, size, color, **params):
        objects.append(dict(shape=shape, pos=pos, size=size, color=color, **params))

    def tower(y, diameter, height, color, shape="cylinder", **kwargs):
        add(shape, [0, y, 0], [diameter, height, diameter], color, **kwargs)

    ivory, red, navy, gold = "#FFF4CC", "#D43829", "#19334F", "#FFBD3F"
    tower(0.05, 5.0, 0.34, "#876655")
    tower(0.23, 4.8, 0.14, "#9CAF53")
    tower(0.43, 1.48, 0.26, navy)
    for i in range(5):
        tower(0.79 + 0.46 * i, 1.18 - 0.06 * i, 0.46, red if i % 2 else ivory)
    tower(2.93, 1.44, 0.15, navy)
    tower(3.29, 0.79, 0.63, gold)
    tower(3.85, 1.34, 0.54, red, "cone")
    tower(4.14, 0.15, 0.22, navy, "sphere")
    add("box", [0, 0.89, 0.57], [0.38, 0.67, 0.11], navy)
    for i in range(8):
        a = math.pi * i / 4
        x, z = math.sin(a), math.cos(a)
        add("box", [x * 0.41, 3.31, z * 0.41], [0.048, 0.62, 0.048], navy)
        if i % 2 == 0:
            add("box", [x * 0.49, 2.61, z * 0.49], [0.18, 0.26, 0.11], navy, rot=[0, 45 * i, 0])
        add("sphere", [x * 2.37, 0.12, z * 2.37], [0.59, 0.48, 0.65], "#57516A")
    for x, z, h in [(-1.42, 0.7, 1), (-1.3, -0.7, 1.4), (1.27, -0.8, 0.94), (1.84, -0.2, 0.7)]:
        add("cylinder", [x, 0.5, z], [0.12, 0.5, 0.12], "#6E3833")
        add("cone", [x, 0.59 + h / 2, z], [0.69, h, 0.69], "#176456")
        add("cone", [x, 0.91 + h / 2, z], [0.52, h * 0.84, 0.52], "#399460")
    add("box", [-4.25, 0.14, -0.3], [1.0, 0.22, 0.4], red, id="boat", to=[-2.5, 0.14, 2.68], rot=[0, -60, 0])
    add("box", [0, 0.52, 0], [0.045, 1.04, 0.045], navy, parent="boat")
    add("cone", [0.06, 0.56, 0], [0.72, 0.88, 0.12], ivory, parent="boat")
    for i in range(16):
        a = 2.4 * i
        d = 3.1 + i % 5 * 1.29
        x, z = math.sin(a) * d, math.cos(a) * d
        add("box", [x, 0.018, z], [0.42 + i % 3 * 0.27, 0.014, 0.085], "#68C9D1", to=[x + 0.55, 0.018, z + 0.1])
    return dict(
        objects=objects,
        sky="#3E80C7",
        horizon="#FFCE97",
        ground="#267F9E",
        camera=[[-48, 16, 10.7, 0, 1.56, 0, 39], [-14, 6, 9, 0, 1.51, 0, 39], [46, 21, 10.4, 0, 1.68, 0, 39]],
    )
