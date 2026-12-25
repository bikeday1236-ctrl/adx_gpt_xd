"""Воспроизводимый проект без исходников, сети и вызовов модели."""

import json
import random
from pathlib import Path


def svg(body, view="0 0 1280 720"):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}">{body}</svg>'


def city(seed, far):
    r = random.Random(seed)
    out = []
    x = -30
    while x < 1570:
        w = r.randint(45, 128)
        h = r.randrange(64, 260 if far else 186)
        y = 462 - h
        out.append(
            f'<path d="M{x} 467V{y}h{w}V467" fill="{r.choice(["#392B68", "#463675"] if far else ["#191C43", "#211D4B"])}"/>'
        )
        if r.random() < 0.5:
            out.append(f'<path d="M{x + 20} {y}v-23" stroke="#31254f" stroke-width="4"/>')
        for a in range(9, w - 9, 15):
            for b in range(15, h - 5, 17):
                if r.random() > 0.76:
                    out.append(
                        f'<rect x="{x + a}" y="{y + b}" width="7" height="5" fill="{r.choice(["#FF9C80", "#6AB3CC", "#E583A5"])}" opacity="{r.uniform(0.28, 0.83):.2f}"/>'
                    )
        x += w + 2
    return svg("".join(out), "0 0 1560 720")


def plan():
    sky = svg("""<defs>
    <linearGradient id="night" x2="0" y2="1"><stop stop-color="#0A1034"/><stop offset=".48" stop-color="#483473"/><stop offset=".75" stop-color="#D36290"/></linearGradient>
    <radialGradient id="halo"><stop stop-color="#FFC6AC" stop-opacity=".74"/><stop offset="1" stop-color="#FF7499" stop-opacity="0"/></radialGradient>
    </defs><rect width="1280" height="720" fill="url(#night)"/><circle cx="951" cy="193" r="275" fill="url(#halo)"/>
    <circle cx="951" cy="193" r="93" fill="#FFDCB8"/><path fill="#F9989F" opacity=".35" d="M700 214H1170L850 224ZM750 239H1050L928 249Z"/>
    <path fill="#675087" d="M0 411L189 245L295 322L373 263L524 364L682 240L821 341L927 300L1077 373L1220 202L1280 266V500H0Z"/>""")
    road = svg("""<defs><linearGradient id="asphalt" x2="0" y2="1"><stop stop-color="#100E2E"/><stop offset=".56" stop-color="#533562"/><stop offset="1" stop-color="#111328"/></linearGradient>
    <linearGradient id="glint"><stop stop-color="#FF58B5" stop-opacity="0"/><stop offset=".4" stop-color="#F853A0"/><stop offset=".8" stop-color="#8BEFFF"/><stop offset="1" stop-color="#5CD9FF" stop-opacity="0"/></linearGradient></defs>
    <path d="M0 452H1280V720H0Z" fill="url(#asphalt)"/>
    <path d="M0 429H1280M0 448H1280" stroke="#10122E" stroke-width="8"/>
    <path d="M0 425H1280" stroke="#AE597E" stroke-width="3"/>
    <path d="M0 552H1280" stroke="url(#glint)" stroke-width="3"/>
    <path d="M0 597H1280M0 671H1280" stroke="#221D48" stroke-width="3"/>
    <ellipse cx="691" cy="586" rx="415" ry="14" fill="url(#glint)" opacity=".65"/>""")
    body = svg(
        """<defs><linearGradient id="paint" x2="0" y2="1"><stop stop-color="#FEF2B9"/><stop offset=".22" stop-color="#FFAD57"/><stop offset=".67" stop-color="#FA544D"/><stop offset="1" stop-color="#982459"/></linearGradient>
    <linearGradient id="window" x2="0" y2="1"><stop stop-color="#185287"/><stop offset="1" stop-color="#0C1939"/></linearGradient>
    <linearGradient id="beam"><stop stop-color="#C0FFFF" stop-opacity=".61"/><stop offset="1" stop-color="#9BEAFF" stop-opacity="0"/></linearGradient></defs>
    <path d="M516 95L720 77V159L514 122Z" fill="url(#beam)"/>
    <ellipse cx="274" cy="158" rx="266" ry="13" fill="#0A0C27"/>
    <path d="M14 135L21 72L94 67L169 18Q186 8 210 8H293Q322 9 346 25L408 68L497 82Q521 85 530 109L535 136L482 149H39Z" fill="url(#paint)" stroke="#10102E" stroke-width="6"/>
    <path d="M114 65L176 26Q191 17 212 17H237L226 65ZM245 65L252 17H292Q310 18 331 32L380 66Z" fill="url(#window)" stroke="#141634" stroke-width="5"/>
    <path d="M159 48L202 22H225L171 57ZM263 21H303L326 35L271 62H251Z" fill="#A3D4FB" opacity=".25"/>
    <path d="M24 80L446 79L484 87H22Z" fill="#FFE3A6"/><path d="M22 111H525V127H20Z" fill="#622051"/>
    <path d="M22 120H524" stroke="#E757B4" stroke-width="4"/>
    <path d="M248 75L242 132H366L387 77M264 86H288" fill="none" stroke="#92254F" stroke-width="3"/>
    <path d="M14 86H58L49 105H11Z" fill="#FF287C"/><path d="M15 90H54M15 97H47" stroke="#FFF0BF" stroke-width="4"/>
    <path d="M470 93H521L530 109H487Z" fill="#C9FFFF"/>
    <path d="M10 139H531" stroke="#10112A" stroke-width="9"/>
    <path d="M71 142a44 44 0 0 1 88 0M370 142a44 44 0 0 1 88 0" fill="#10112A"/>
    <path d="M15 72V55H89" stroke="#151630" stroke-width="8" fill="none"/>""",
        "0 0 720 180",
    )
    wheel = svg(
        """<circle cx="40" cy="40" r="39" fill="#090C24"/><circle cx="40" cy="40" r="28" stroke="#C1F9FF" stroke-width="4" fill="#37355B"/>
    <path d="M40 14V66M18 27L62 53M18 53L62 27" stroke="#A8C9F6" stroke-width="7"/><circle cx="40" cy="40" r="9" fill="#191A3B"/>""",
        "0 0 80 80",
    )
    lamp = svg(
        """<defs><radialGradient id="lamp"><stop stop-color="#C7FDFF" stop-opacity=".68"/><stop offset="1" stop-color="#56CCF7" stop-opacity="0"/></radialGradient></defs>
    <path d="M68 423V82Q68 49 103 49H208" fill="none" stroke="#121330" stroke-width="11"/><path d="M143 52H216" stroke="#B7FEFF" stroke-width="11"/><circle cx="180" cy="55" r="105" fill="url(#lamp)"/>""",
        "0 0 300 430",
    )
    layers = [
        dict(id="sky", svg=sky),
        dict(id="stars", particles="stars", count=92, radius=0.45, opacity=0.52),
        dict(id="far", svg=city(33, True), width=1560 / 1280, expr=dict(x=".58-.024*t")),
        dict(id="town", svg=city(97, False), width=1560 / 1280, expr=dict(x=".6-.033*t")),
        dict(id="road", svg=road),
    ]
    for i in range(2):
        layers.append(
            dict(
                id=f"lamp{i}",
                allow_offscreen=True,
                svg=lamp,
                width=0.222,
                y=0.358,
                expr=dict(x=f"1.18-1.48*fract(.38*t+{i}*.5)"),
            )
        )
    for j in range(3):
        layers.append(
            dict(
                id=f"mark{j}",
                allow_offscreen=True,
                solid="#D6B5E5",
                width=0.21,
                sy=0.042,
                y=0.89,
                opacity=0.62,
                expr=dict(x=f"1.2-1.5*fract(.66*t+{j}/3)"),
            )
        )
    car = [dict(id="body", svg=body, width=0.5625, x=0.576, y=0.667)]
    for j, x in enumerate([0.576 - 245 / 1280, 0.576 + 54 / 1280]):
        car.append(
            dict(id="wheel" + str(j), svg=wheel, x=x, y=0.735, width=80 / 1280, expr={"rotate": "520*t"})
        )
    layers.extend(
        [
            dict(
                id="car",
                scene="coupe",
                keys=[
                    dict(t=0, x=0.16),
                    dict(t=1.75, x=0.49, ease="out"),
                    dict(t=4.65, x=0.545),
                    dict(t=6, x=0.98, ease="in"),
                ],
                expr=dict(y=".501+.002*sin(t*15)"),
            ),
            dict(id="rain", particles="rain", opacity=0.26, radius=0.35, count=145, wind=-0.24),
            dict(
                id="name",
                text="ПОСЛЕ ДОЖДЯ",
                font="bold",
                size=0.058,
                spacing=0.04,
                stroke=0,
                color="#FFF3D1",
                x=0.346,
                y=0.172,
                fade_in=0.6,
                fade_out=0.48,
                end=4.7,
            ),
            dict(
                id="sub",
                text="Н О Ч Н О Й   М А Р Ш Р У Т    /    0 1",
                font="mono",
                size=0.016,
                stroke=0,
                color="#87E6F7",
                x=0.298,
                y=0.263,
                start=0.38,
                end=4.65,
                typewriter=1.2,
                fade_out=0.48,
            ),
        ]
    )
    titles = layers[-2:]
    layers[-2:] = [dict(id="titles", scene="credits", end=4.7, allow_offscreen=True)]
    lanes = layers[7:10]
    layers[7:10] = [dict(id="lanes", scene="lines")]
    audio = [
        dict(
            tone=note,
            volume=0.36,
            decay=2.6,
            start=i * 0.5,
            end=min(6, i * 0.5 + 1.5),
            audio_in=0.02,
            audio_out=0.25,
        )
        for i, note in enumerate([220, 330, 440, 494, 370, 330, 277, 220, 165, 247, 330, 440])
    ]
    return dict(
        version=2,
        id="night",
        duration=6,
        format="horizontal",
        mode="NORMAL",
        fps=24,
        layers=layers,
        scenes={
            "credits": dict(duration=6, layers=titles),
            "lines": dict(duration=6, layers=lanes),
            "coupe": dict(duration=6, layers=car),
        },
        camera={"expr": {"scale": "1.015+.02*sin(pi*p)+.006*beat"}},
        effects=[
            dict(name="bloom", radius=10, threshold=165, gain=0.56),
            dict(name="vignette", strength=0.42),
            dict(name="shader", code={"b": "b+0.024*noise(x+frame,y+seed)"}),
        ],
        audio=audio,
    )


if __name__ == "__main__":
    Path("examples/night.json").write_text(json.dumps(plan(), ensure_ascii=False, indent=2))
