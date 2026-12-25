"""Шаблоны раскрываются в обычные редактируемые операции."""

from .project import require

STYLES = {
    "cinematic": (
        "dissolve",
        1.09,
        "serif",
        "#FFEEC9",
        [
            ("grade", dict(gamma=0.96, temp=0.045, saturation=0.82)),
            ("grain", dict(radius=3)),
            ("vignette", dict(strength=0.48)),
        ],
    ),
    "gaming": (
        "whip",
        1.17,
        "mono",
        "#94FFE1",
        [
            ("sharpen", dict(radius=1.4, strength=0.5)),
            ("bloom", dict(threshold=185, gain=1.2)),
            ("custom", dict(code={"zoom": "1+.04*exp(-8*t)"})),
        ],
    ),
    "neon": (
        "liquid",
        1.12,
        "bold",
        "#7EFFF9",
        [("neon", dict(color="#42FFD2", strength=0.33)), ("bloom", dict(radius=13, threshold=166))],
    ),
    "retro": (
        "burn",
        1.07,
        "mono",
        "#FFD980",
        [
            ("grade", dict(temp=0.08, black=12, saturation=0.7)),
            ("crt", dict(radius=5, strength=0.5)),
            ("vhs", dict(strength=0.4)),
        ],
    ),
    "dream": (
        "blur",
        1.15,
        "serif",
        "#FFE7F7",
        [
            ("dream", dict(strength=0.82)),
            ("light_leak", dict(color="#FFB3D5", strength=0.4)),
            ("bloom", dict(gain=0.7)),
        ],
    ),
    "comic": (
        "circle",
        1.19,
        "bold",
        "#FFDE52",
        [("cartoon", {}), ("halftone", dict(strength=0.3, radius=6)), ("posterize", dict(levels=10))],
    ),
    "minimal": (
        "wipe",
        1.025,
        "regular",
        "#FFFFFF",
        [("grade", dict(gamma=1.04, saturation=0.88)), ("sharpen", dict(strength=0.24, radius=1))],
    ),
    "phonk": (
        "glitch",
        1.2,
        "bold",
        "#FF6985",
        [("grade", dict(black=20, saturation=1.28)), ("trails", dict(decay=0.32)), ("grain", dict(radius=7))],
    ),
}


def build(p, name, title=None):
    require(name in STYLES, "Неизвестный пресет")
    tr, z, font, c, effects = STYLES[name]
    actions = []
    for i, o in enumerate(l for l in p["layers"] if "file" in l):
        patch = {}
        if i:
            patch.update(transition=tr, transition_seconds=min(0.4, (o["end"] - o["start"]) * 0.4))
        if not o.get("keys") and not o.get("expr"):
            patch["keys"] = [
                dict(t=0, scale=o.get("scale", 1)),
                dict(t=o["end"] - o["start"], scale=z * o.get("scale", 1), ease="out"),
            ]
        if name == "phonk":
            patch["expr"] = {**o.get("expr", {}), "scale": "1+.09*beat+.025*bass"}
        actions.append(dict(op="update", id=o["id"], data=patch))
    for fx, fields in effects:
        actions.append(dict(op="effect", data=dict(name=fx, **fields)))
    if title:
        actions.append(
            dict(
                op="add",
                data=dict(
                    text=title,
                    font=font,
                    color=c,
                    track=80,
                    y=0.78,
                    size=0.076,
                    fade_in=0.18,
                    fade_out=0.2,
                    shadow=True,
                ),
            )
        )
    return actions
