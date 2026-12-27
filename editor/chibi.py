"""Parametric vector stickers. Model input is a palette, pose and optional bounded paths."""

import io
import re

from .legacy import validate_svg

INK = "#15131A"
WHITE = "#FFFFFF"
OPTIONS = {
    "species": ("cat", "fox", "wolf", "bunny", "dog", "bear", "catbunny"),
    "pose": ("stand", "wave", "sit", "paws", "hug", "portrait", "rest"),
    "face": ("soft", "happy", "wink", "sleep", "angry", "shy", "surprise"),
    "pattern": ("tabby", "plain", "spots", "mask", "blaze"),
    "tail": ("fluffy", "long", "puff", "none"),
    "outfit": ("none", "bell", "scarf", "bow", "hoodie"),
    "decor": ("none", "hearts", "stars", "paws"),
}
COLORS = dict(fur="#CDCDCE", light="#F0EFF0", shade="#AAA9AB", pink="#FFB6BD", eyes="#070609", accent="#49434E")
LIMITS = {"tilt": (-18, 18), "gaze": (-1, 1), "ear": (0.75, 1.25), "eye": (0.85, 1.12)}
DEFAULT = {
    **{k: v[0] for k, v in OPTIONS.items()},
    **COLORS,
    "tilt": 0,
    "gaze": 0,
    "ear": 1,
    "eye": 1,
    "sticker": True,
    "background": "transparent",
    "details": [],
}
HEX = re.compile(r"#[0-9a-fA-F]{6}")
# Absolute coordinates in the local drawing plane. No XML or free-form attributes.
COMMANDS = {"M": 2, "L": 2, "Q": 4, "C": 6, "Z": 0}


def _detail(item):
    if not isinstance(item, dict):
        raise ValueError("Неверная деталь")
    path = item.get("d")
    if not isinstance(path, str) or len(path) > 1350:
        raise ValueError("Нужен короткий контур d")
    tokens = re.findall(r"[MLQCZ]|-?\d{1,4}|\S", path)
    if not tokens or tokens[0] != "M" or len(tokens) > 220:
        raise ValueError("Начни контур с M")
    i = 0
    while i < len(tokens):
        cmd = tokens[i]
        if cmd not in COMMANDS:
            raise ValueError("Команды M L Q C Z с целыми координатами")
        stop = i + 1 + COMMANDS[cmd]
        if stop > len(tokens) or any(abs(int(n)) > 1100 for n in tokens[i + 1 : stop]):
            raise ValueError("Координаты вне диапазона")
        i = stop
    color = item.get("fill")
    if color != "none" and not HEX.fullmatch(str(color)):
        raise ValueError("Цвет детали #RRGGBB или none")
    layer = item.get("layer", "front")
    if layer not in ("back", "head", "front"):
        raise ValueError("Слой back, head или front")
    return dict(d=" ".join(tokens), fill=color, layer=layer, line=item.get("line") is not False)


def update(base, changes):
    if not isinstance(changes, dict) or not changes or set(changes) - DEFAULT.keys():
        raise ValueError("Нужны поля из описания персонажа")
    plan = {**base, **changes}
    for key, choices in OPTIONS.items():
        if plan[key] not in choices:
            raise ValueError("Проверь поле " + key)
    for key in (*COLORS, "background"):
        if key == "background" and plan[key] == "transparent":
            continue
        if not HEX.fullmatch(str(plan[key])):
            raise ValueError("Цвет #RRGGBB для " + key)
    for key, (lo, hi) in LIMITS.items():
        if type(plan[key]) not in (int, float) or not lo <= plan[key] <= hi:
            raise ValueError(f"{key} от {lo} до {hi}")
    if type(plan["sticker"]) is not bool or not isinstance(plan["details"], list) or len(plan["details"]) > 14:
        raise ValueError("sticker должен быть boolean, details до 14 элементов")
    plan["details"] = [_detail(d) for d in plan["details"]]
    return plan


def path(d, fill="none", width=2.7, stroke=INK):
    return f'<path d="{d}" fill="{fill}" stroke="{stroke if width else "none"}" stroke-width="{width}"/>'


def oval(x, y, rx, ry, color, width=0, angle=0):
    return f'<ellipse cx="{x}" cy="{y}" rx="{rx}" ry="{ry}" transform="rotate({angle} {x} {y})" fill="{color}" stroke="{INK if width else "none"}" stroke-width="{width}"/>'


def group(body, transform):
    return f'<g transform="{transform}">{body}</g>'


def mirror(body):
    return body + group(body, "scale(-1 1)")


def details(p, layer):
    return "".join(
        path(d["d"], d["fill"], 2.5 if d["line"] else 0) for d in p["details"] if d["layer"] == layer
    )


def ears(p):
    fur, shade, pink, light = (p[k] for k in ("fur", "shade", "pink", "light"))
    kind = p["species"]
    if kind == "bear":
        ear = oval(142, 109, 67, 66, fur, 3) + oval(144, 106, 44, 42, pink)
    elif kind == "dog":
        ear = path("M75 96 Q153 20 182 71 C240 158 233 263 195 263 Q163 259 136 190Z", shade, 3)
        ear += path("M114 79 Q185 24 190 161 Q174 130 165 136 L165 186Z", fur, 0)
    elif kind in ("catbunny", "bunny"):
        ear = path("M44 104 C45 5 70 -115 119 -112 C169 -106 150 27 117 124Z", fur, 3)
        ear += path("M65 98 C67 8 89 -84 116 -81 C142 -74 114 57 99 106Z", pink, 0)
        if kind == "catbunny":
            ear += path("M115 97 Q163 58 185 54 Q218 135 158 187 L108 167", fur)
            ear += path("M133 112 L176 70 Q192 131 168 153Z", pink, 0)
    else:
        tip = 187 if kind == "fox" else 165
        ear = path(
            f"M27 105 Q85 40 {tip} 0 Q213 69 195 166 L211 159 Q206 193 193 218 L204 214 Q194 249 160 271 L64 211Z",
            fur,
        )
        ear += path(
            f"M{tip} 3 Q208 73 193 169 L209 162 Q204 192 191 218 L202 217 Q191 248 159 268 L123 191Z", shade, 0
        )
        ear += path("M90 121 Q124 82 154 26 Q192 100 145 182Z", pink, 0)
        ear += path("M154 26 Q128 77 99 108 L125 92 L115 113 L133 129 L105 131", light, 2.6)
        if kind in ("fox", "wolf"):
            ear += path(
                f"M{tip} 0 Q{(tip + 213) / 2} 34 {tip * 0.36 + 213 * 0.48 + 195 * 0.16} 65 Q{tip - 6} 46 {tip * 0.49 + 85 * 0.42 + 27 * 0.09} 26 Q{tip * 0.7 + 85 * 0.3} 12 {tip} 0Z",
                INK,
                2,
            )
    return mirror(group(ear, f"translate(0 140) scale(1 {p['ear']}) translate(0 -140)"))


def face(p):
    fur, shade, light, pink = (p[k] for k in ("fur", "shade", "light", "pink"))
    mood = p["face"]
    head = ears(p)
    # Keep the joins at the ear roots open so the ears and cheeks read as one silhouette.
    half = "M0 77 Q120 71 151 177 Q160 206 162 252 L197 282 Q185 314 160 338 L171 372 Q140 383 101 378 Q61 395 0 395"
    head += mirror(path(half + " L-2 395 L-2 76Z", fur, 0))
    chin = "M-127 360 Q-84 395 0 395 Q84 395 127 360"
    head += mirror(path("M160 252 L197 282 Q185 314 160 338 L171 372 Q140 383 103 378"))
    head += path(
        "M-162 184 Q-139 128 -98 100 Q-80 86 -54 83 Q-24 48 31 51 L14 72 Q59 71 98 96 Q141 128 162 184", fur, 0
    )
    if p["species"] in ("bear", "bunny", "dog", "catbunny"):
        head += path(
            "M-162 251 Q-151 113 -51 79 M83 91 Q151 128 162 251 M-68 99 Q-32 48 31 51 L14 72 Q59 71 98 96 Q74 100 56 116"
        )
    else:
        head += path(
            "M-145 179 Q-127 142 -92 114 M-68 99 Q-32 48 31 51 L14 72 Q59 71 98 96 Q74 100 56 116 M97 116 Q127 140 145 179"
        )
    head += path(
        "M-95 379 Q-137 358 -107 302 Q-92 282 -58 267 Q-45 204 0 204 Q45 204 58 267 Q92 282 107 302 Q137 358 95 379 Q33 400 -33 393Z",
        light,
        0,
    )
    head += path("M-96 378 Q-57 357 96 378 Q43 394 0 394 Q-65 394 -96 378", light, 0)
    head += path(chin)
    if p["pattern"] == "mask":
        head += mirror(oval(64, 264, 77, 50, shade, 0, -12))
    elif p["pattern"] == "blaze":
        head += path("M-44 235 Q-10 151 0 102 Q10 151 44 235Z", light, 0)
    elif p["pattern"] == "tabby":
        head += mirror(
            path(
                "M28 129 C30 121 42 169 37 178 Q32 188 24 178 Q22 158 28 129 M114 310 C118 299 141 303 141 313 C140 323 109 321 114 310 M124 335 C125 325 150 328 149 336 C149 345 123 345 124 335",
                shade,
                0,
            )
        )
        head += path("M0 120 C6 120 16 181 1 184 C-15 185 -7 121 0 120", shade, 0)
    elif p["pattern"] == "spots":
        head += mirror(oval(127, 308, 9, 7, shade) + oval(146, 301, 5, 5, shade) + oval(141, 323, 7, 6, shade))
    head += mirror(oval(59, 199, 20, 14, light, 0, -19))
    for sign in (-1, 1):
        closed = mood in ("happy", "sleep") or (mood == "wink" and sign == 1)
        if closed:
            eye = path("M26 268 Q53 291 91 266" if mood == "sleep" else "M22 270 Q51 235 97 267", width=7)
        else:
            eye = path("M18 255 C25 216 91 208 111 257 Q113 299 58 303 Q24 301 18 255", WHITE, 0)
            eye += oval(55 + sign * p["gaze"] * 14, 264, 23 * p["eye"], 39, p["eyes"])
            eye += path("M19 254 C23 216 84 203 113 260 Q84 219 44 232 Q25 240 19 254", INK, 0)
            if mood == "angry":
                eye += path("M12 255 L110 226 L107 210 L17 217Z", fur, 0) + path("M15 255 L106 227", width=5)
        head += group(eye, f"scale({sign} 1)")
    if mood in ("shy", "happy", "wink"):
        head += mirror(oval(97, 309, 20, 6, pink, 0, -7))
    head += path("M-14 305 Q0 301 14 305 Q13 311 0 319 Q-13 311 -14 305", INK, 0)
    if mood in ("happy", "wink"):
        head += path("M-24 340 Q-11 350 0 340 Q12 350 24 340 Q20 375 0 375 Q-20 375 -24 340", "#813E51", 1.8)
        head += path("M-15 364 Q0 347 15 364 Q0 383 -15 364", pink, 0)
    elif mood == "surprise":
        head += oval(0, 346, 10, 13, "#813E51", 2)
    else:
        head += path("M-21 347 Q-13 357 0 345 Q13 357 21 347", width=1.65)
    head += details(p, "head")
    return group(head, f"rotate({p['tilt']} 0 375)")


def tail(p):
    fur, shade, light = (p[k] for k in ("fur", "shade", "light"))
    style = p["tail"]
    if style == "none":
        return ""
    if style == "puff":
        return oval(119, 627, 77, 80, light, 3)
    if style == "long":
        shape = "M58 636 C275 721 187 392 294 407 C356 419 307 466 290 495 C257 575 282 785 58 699Z"
        tip = "M236 465 C292 331 365 461 287 502 L257 476Z"
    else:
        shape = "M55 620 Q169 692 152 545 Q131 423 247 424 L239 407 Q366 428 335 582 L346 579 Q285 767 55 697Z"
        tip = "M140 519 Q142 420 248 424 L239 407 Q336 414 342 509 Q300 483 275 519 L266 497 Q237 519 218 553 Q182 519 140 519"
    body = path(shape, fur, 0)
    if p["pattern"] == "tabby":
        body += path(
            "M137 560 Q205 521 353 594 L329 646 Q219 560 133 600 M130 644 Q206 616 237 723 L192 741 Q195 649 129 675",
            shade,
            0,
        )
    body += path(tip, light, 0)
    return (
        f'<defs><clipPath id="tail">{path(shape, WHITE, 0)}</clipPath></defs><g clip-path="url(#tail)">{body}</g>'
        + path(shape)
    )


def paw(p):
    return (
        path(
            "M-55 3 Q-78 -32 -54 -43 Q-45 -48 -34 -38 Q-28 -68 -7 -57 Q7 -77 24 -48 Q45 -57 54 -30 Q78 -22 59 12 Q45 58 -2 56 Q-51 54 -55 3Z",
            p["light"],
        )
        + oval(-45, -23, 10, 13, p["pink"], 0, -24)
        + oval(-19, -39, 11, 14, p["pink"])
        + oval(10, -41, 11, 14, p["pink"])
        + oval(38, -27, 11, 14, p["pink"], 0, 28)
        + path("M-35 14 Q-8 -33 22 0 C57 27 15 40 0 32 C-29 46 -47 31 -35 14", p["pink"], 0)
    )


def body(p):
    fur, shade, light, accent = (p[k] for k in ("fur", "shade", "light", "accent"))
    sit = p["pose"] in ("sit", "hug")
    hoodie = p["outfit"] == "hoodie"
    tabby = p["pattern"] == "tabby"
    # Legs and torso form a continuous contour under the arms.
    top = "M-99 377 Q0 354 99 377 L119 432 L85 492"
    leg = "C100 596 136 746 136 803 Q136 847 95 847 L70 847 Q36 847 29 813 Q12 708 0 639"
    silhouette = (
        top + leg + " Q-12 708 -29 813 Q-36 847 -70 847 L-95 847 Q-136 847 -136 803 C-136 746 -100 596 -85 492Z"
    )
    if sit:
        silhouette = top + " Q127 595 128 655 Q0 709 -128 655 Q-127 595 -85 492Z"
    base = path(silhouette, fur, 0)
    if tabby:
        stripe = "M93 487 Q23 526 35 514 L79 478 M95 501 Q49 539 33 527 L92 499 M104 533 Q61 543 36 531 Q88 537 104 513 M108 554 Q50 553 40 540 Q91 550 108 535 M110 579 Q69 579 42 557 L121 573 M108 592 Q36 621 54 622 L124 609"
        if not sit:
            stripe += " M125 654 Q26 673 53 677 L134 671 M135 708 Q40 728 63 731 L148 721"
        base += mirror(path(stripe, shade, 0))
    base += path(
        "M-91 370 Q-74 420 -52 449 C-4 500 -101 555 -4 644 L-4 639 L18 645 L12 619 Q63 584 37 516 Q22 468 55 443 Q89 397 90 370Z",
        light,
        0,
    )
    if not sit:
        base += mirror(path("M19 761 Q60 741 149 752 L150 865 H16Z", light, 0))
    result = (
        f'<defs><clipPath id="body">{path(silhouette, WHITE, 0)}</clipPath></defs><g clip-path="url(#body)">{base}</g>'
        + path(silhouette)
    )
    if not sit:
        result += mirror(path("M75 845 Q80 830 74 815 M113 843 Q118 829 112 813"))
        if not hoodie:
            result += path("M-4 639 L-4 624 Q12 624 19 633 Q19 618 10 608 Q17 602 17 587 Q2 600 -15 599", light)
    if hoodie:
        result += path(
            "M-99 385 Q-160 366 -137 431 L-93 466 L-105 574 Q0 599 105 574 L93 466 L137 431 Q160 366 99 385Z",
            accent,
        )
        result += path("M-101 552 Q0 577 101 552 M-69 540 Q-49 519 -43 498 H43 Q49 519 69 540Z", width=2)
        result += mirror(path("M14 408 L21 470", width=5, stroke=light) + oval(21, 470, 4, 6, light))
    if sit:
        foot = path("M98 567 Q137 535 171 577 Q209 622 166 658 Q120 697 45 687 Q6 685 6 645 Q6 611 98 567", fur)
        foot += oval(54, 637, 49, 54, light, 2.7, -32) + group(
            paw(p), "translate(54 638) rotate(-32) scale(.72)"
        )
        result += mirror(foot)
    arm = "M84 374 Q127 363 147 423 L202 550 Q214 580 193 588 Q189 608 164 604 Q137 615 124 589 L69 462"
    sleeve = path(arm, accent if hoodie else fur, 0)
    if tabby and not hoodie:
        sleeve += path(
            "M128 420 L147 441 Q137 451 107 433 M170 463 L168 477 Q137 488 103 450 M180 503 L191 517 Q139 517 114 487",
            shade,
            0,
        )
    sleeve += path("M107 551 Q132 515 191 522 L218 620 L132 625Z", light, 0)
    arm_body = (
        f'<defs><clipPath id="arm">{path(arm, WHITE, 0)}</clipPath></defs><g clip-path="url(#arm)">{sleeve}</g>'
        + path(arm)
        + path("M164 604 Q159 592 153 578 M193 588 L184 568")
    )
    if p["pose"] == "wave":
        result += group(arm_body, "scale(-1 1)")
        result += path("M85 389 Q134 360 158 428 L205 347 L277 380 Q209 630 76 463", accent if hoodie else fur)
        result += group(paw(p), "translate(249 345) rotate(22)")
    elif p["pose"] in ("sit", "hug"):
        result += mirror(
            path("M101 379 Q143 389 122 451 L65 569 Q41 602 9 578 L51 420", accent if hoodie else fur)
        )
    elif p["pose"] not in ("paws", "portrait"):
        result += arm_body + group(arm_body, "scale(-1 1)")
    if p["pose"] not in ("paws", "portrait") and not hoodie:
        result += mirror(path("M90 381 Q133 397 140 392 L125 406 Q145 410 152 427 L132 425", fur))
    if p["pose"] in ("paws", "portrait"):
        result += mirror(path("M73 388 L120 403 L128 461 L78 478 L74 419", accent if hoodie else fur, 0))
    if p["outfit"] in ("bell", "scarf", "bow", "hoodie"):
        result += path("M-111 372 Q0 388 111 372 L105 409 Q0 447 -105 409Z", accent)
        if p["outfit"] == "bell":
            result += (
                oval(0, 431, 19, 19, "#DBD6DB", 2.5)
                + oval(-6, 425, 6, 5, WHITE)
                + oval(0, 438, 5, 5, INK)
                + path("M0 438 V450")
            )
        if p["outfit"] == "bow":
            result += mirror(
                path("M0 417 Q57 364 55 421 Q58 465 0 423", accent) + path("M10 419 L30 415")
            ) + oval(0, 417, 14, 15, p["pink"], 2)
        if p["outfit"] == "scarf":
            result += path("M26 418 Q62 421 72 407 L112 505 L56 525Z", accent) + path(
                "M58 506 L105 489", width=7, stroke=light
            )
    return result


HEART = "M0 26 C-72 -16 -18 -55 0 -20 C18 -55 72 -16 0 26Z"


def foreground(p):
    pose = p["pose"]
    result = ""
    if pose in ("paws", "portrait"):
        sleeve = path(
            "M58 500 Q81 417 125 387 L193 417 Q197 475 130 545 Q70 582 58 500",
            p["accent"] if p["outfit"] == "hoodie" else p["fur"],
        )
        result = mirror(sleeve + group(paw(p), "translate(169 383) scale(1.12) rotate(25)"))
    if pose in ("sit", "hug"):
        if pose == "hug":
            result += group(path(HEART, p["accent"], 1.1), "translate(0 522) scale(2.45)")
            result += oval(-50, 475, 16, 7, WHITE, 0, -26)
        x = 85 if pose == "hug" else 33
        y = 526 if pose == "hug" else 572
        result += mirror(
            group(
                path("M-30 4 C-42 -42 28 -49 33 -9 Q42 31 8 34 Q-27 38 -30 4Z", p["light"])
                + path("M-13 31 L-13 20 M7 34 L7 21"),
                f"translate({x} {y}) rotate({55 if pose == 'hug' else 10})",
            )
        )
    return result


def resting(p):
    fur, light, shade, accent = (p[k] for k in ("fur", "light", "shade", "accent"))
    dressed = p["outfit"] == "hoodie"
    rear = group(tail(p), "translate(195 304) rotate(-17) scale(.91) translate(-55 -660)")
    rear += path("M72 318 Q250 268 300 370 Q321 415 245 419 L16 416Z", fur)
    rear += path("M260 339 Q302 360 300 380 Q300 412 272 417 L242 417 Q253 367 260 339", light, 0)
    rear += path("M-50 244 Q139 110 218 254 Q243 301 221 350 Q173 424 7 415 L-50 397Z", fur)
    if p["pattern"] == "tabby":
        rear += path(
            "M92 187 Q120 211 113 252 L139 192 M145 194 Q181 217 152 269 L185 216 M185 221 Q198 251 176 282 L208 242",
            shade,
            0,
        )
    if dressed:
        rear += path("M-116 231 Q-5 161 113 188 Q191 285 112 400 Q36 422 -93 416Z", accent) + path(
            "M92 185 Q162 268 87 404"
        )
    elif p["outfit"] != "none":
        rear += path("M-144 206 Q-89 195 -40 203 Q38 281 -35 412 L-126 411Z", accent)
    front = path("M-38 301 Q64 275 105 346 Q137 429 -31 420 L-99 414Z", accent if dressed else fur)
    foot = path("M-177 398 C-165 350 -66 342 -64 395 Q-62 424 -129 422 Q-178 427 -177 398Z", light)
    foot += path("M-154 420 Q-160 406 -148 393 M-130 421 Q-136 408 -127 394")
    return rear + front + group(face(p) + mirror(foot), "translate(-175 0)")


def render(plan, size=1536):
    import cairosvg
    import cv2
    import numpy as np
    from PIL import Image

    p = update(DEFAULT, plan)
    art = details(p, "back")
    if p["pose"] == "rest":
        art += resting(p)
    else:
        if p["pose"] != "portrait":
            art += tail(p)
        art += body(p) + face(p) + foreground(p)
    art += details(p, "front")
    if p["decor"] != "none":
        symbol = {
            "hearts": path(HEART, p["pink"], 0),
            "paws": paw(p),
            "stars": path("M0 -46 Q6 -7 36 0 Q7 4 0 46 Q-7 5 -36 0 Q-8 -6 0 -46Z", p["pink"], 0),
        }[p["decor"]]
        marks = (
            ((-430, 130, 0.6), (-406, 70, 0.4), (100, 76, 0.48))
            if p["pose"] == "rest"
            else ((-276, 236, 0.7), (-246, 170, 0.39), (270, 150, 0.55))
        )
        for x, y, s in marks:
            art += group(symbol, f"translate({x} {y}) rotate({x // 14}) scale({s})")
    # Crop to actual ink extents, leaving equal breathing room for ears, tail and paws.
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-510 -230 1020 1190" stroke-linecap="round" stroke-linejoin="round">{art}</svg>'
    validate_svg(svg)
    data = cairosvg.svg2png(bytestring=svg.encode(), output_width=2040, output_height=2380)
    with Image.open(io.BytesIO(data)) as img:
        rgba = img.convert("RGBA")
    if p["pose"] == "portrait":
        rgba = rgba.crop((0, 0, rgba.width, 1590))
    box = rgba.getbbox()
    if (
        not box
        or min(box[0], box[1], rgba.width - box[2]) < 3
        or (rgba.height - box[3] < 3 and p["pose"] != "portrait")
    ):
        raise ValueError("Детали выходят за кадр")
    cropped = rgba.crop(box)
    factor = size * 0.86 / max(cropped.size)
    stamp = cropped.resize(tuple(round(v * factor) for v in cropped.size), Image.Resampling.LANCZOS)
    frame = Image.new("RGBA", (size, size))
    frame.paste(stamp, ((size - stamp.width) // 2, (size - stamp.height) // 2))
    base = Image.new("RGBA", frame.size, None if p["background"] == "transparent" else p["background"])
    if p["sticker"]:
        radius = round(size * 0.008)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1,) * 2)
        edge = cv2.dilate(np.asarray(frame.getchannel("A")), kernel)
        base.paste(WHITE, (0, 0, *base.size), Image.fromarray(edge))
    base.alpha_composite(frame)
    out = io.BytesIO()
    base.save(out, format="PNG")
    return out.getvalue()
