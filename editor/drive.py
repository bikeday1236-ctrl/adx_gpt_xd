"""Editable side-tracking shot. All artwork and wheel pivots share a 1280×720 stage."""

import re


def svg(art, width=1280):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} 720" '
        'stroke-linecap="round" stroke-linejoin="round">' + art + "</svg>"
    )


SKY = """<defs>
<linearGradient id="sky" x2="0" y2="1"><stop stop-color="#6285db"/><stop offset=".29" stop-color="#f59aa1"/><stop offset=".5" stop-color="#ffcf85"/></linearGradient>
<radialGradient id="shine"><stop stop-color="#fff791"/><stop offset="1" stop-color="#ffac68" stop-opacity="0"/></radialGradient>
<linearGradient id="sea" x2="0" y2="1"><stop stop-color="#7599c6"/><stop offset=".32" stop-color="#5e93b9"/><stop offset="1" stop-color="#323563"/></linearGradient>
</defs>
<rect width="1280" height="720" fill="url(#sky)"/>
<circle cx="993" cy="234" r="330" fill="url(#shine)"/><circle cx="993" cy="234" r="95" fill="#fff7c0"/>
<path fill="#ffceab" d="M0 89Q62 52 117 103Q166 96 201 126L324 141H0ZM1280 42Q1237 34 1195 78Q1156 72 1133 92L1012 106H1280ZM718 159L769 149Q789 131 811 144L904 157Z"/>
<path fill="#ffd2a2" d="M709 231L904 222L956 231ZM1229 213L1050 208L1024 215ZM0 170H103L272 187H0Z"/>
<path fill="#b27ba1" d="M0 196L74 180L134 199L195 235L271 247L371 221L574 282L707 259L767 273L839 303L916 311H0ZM1280 219L1203 230L1102 289L1046 310H1280Z"/>
<path fill="#7e6398" d="M0 208L101 234L201 298L370 283L472 305L537 316H0ZM1280 270L1236 261L1179 283L1127 316H1280Z"/>
<path fill="url(#sea)" d="M0 312H1280V493H0Z"/>
<path fill="#ffb796" d="M858 312H1119L1042 317L1100 322L1020 324L1163 331L849 326L940 321Z M878 343L1114 338L1019 346L1094 350L889 352L962 348Z M876 371L1070 367L1013 376Z"/>
<path fill="#fff4c1" d="M901 312H1083L1005 318L1051 320L934 322L980 317Z M941 327H1049L967 332Z M940 339H1017L995 344Z M967 353H1021L1004 356Z"/>
<path d="M740 86q12 -6 21 4q6 -13 22 -12M795 57q8 -4 14 4q6 -9 15 -7M820 91q7 -3 12 3q5 -8 14 -6" stroke="#5b4978" stroke-width="4" fill="none"/>
<path fill="#373458" d="M0 459H1280V720H0Z"/>"""


def coast():
    out = ['<path d="M0 370L104 334L149 288L256 262L367 283L428 349L514 370Z" fill="#62588e"/>']
    for x, y in [
        (165, 271),
        (214, 242),
        (268, 249),
        (314, 267),
        (120, 309),
        (191, 302),
        (255, 293),
        (325, 310),
        (364, 319),
    ]:
        out.append(f"""<g transform="translate({x} {y})">
        <path d="M0 0H41V38H0Z" fill="#f69c8f"/><path d="M25 0H41V38H25Z" fill="#ffe3ad"/>
        <path d="M-4 1L6 -10H32L45 1Z" fill="#b35274"/>
        <path d="M6 9h6v9H6ZM17 9h5v9h-5Z" fill="#684778"/></g>""")
    out.append("""<path d="M0 368L103 309L161 340L251 320L376 341L477 368H0Z" fill="#494879"/>
    <path d="M105 290L112 234L121 290ZM327 302L333 253L340 302ZM391 342L396 283L405 342Z" fill="#3a416d"/>""")
    for x, y in [(733, 345), (1195, 376)]:
        out.append(f"""<g transform="translate({x} {y})"><path d="M-35 0H28L17 8H-23Z" fill="#4b3f72"/>
        <path d="M-3 -56V-4H-27Z" fill="#ffecbf"/><path d="M2 -45V-4H21Z" fill="#ff9e80"/></g>""")
    return "".join(out)


def verge():
    out = []
    for x, scale in [(180, 1), (254, 0.74), (1045, 0.63)]:
        out.append(f"""<g transform="translate({x} 452) scale({scale})" fill="#333058">
        <path d="M-12 0Q-15 -182 54 -369Q-1 -130 12 0Z"/>
        <g transform="translate(54 -360)">""")
        for angle in [-56, -18, 27, 63, 137, 192, 222]:
            out.append(
                f"""<path transform="rotate({angle})" d="M0 0Q64 -70 147 11L103 -3L95 -16L95 -3L80 -5L66 -20L72 -6Q38 -10 0 6Z"/>"""
            )
        out.append("</g></g>")
    for i in range(0, 1280, 160):
        out.append(
            f'<path d="M{i} 404h14v67h-14Z" fill="#302d51"/><path d="M{i} 412h13v7h-13Z" fill="#ffa075"/>'
        )
    return (
        "".join(out)
        + """<path d="M0 398H1280V410H0ZM0 443H1280V470H0Z" fill="#25294e"/>
    <path d="M0 398H1280M0 443H1280" stroke="#ffab82" stroke-width="4"/>"""
    )


ROAD = """<path d="M0 483H1280M0 706H1280" stroke="#816087" stroke-width="4"/>
<path d="M0 499H1280" stroke="#f9a58c" stroke-width="6"/>
<path d="M12 651H345L320 667H0ZM652 651H985L960 667H640Z" fill="#ffd099"/>
<path d="M58 537H314M489 582H540M720 620H1240M938 553H1156M138 691H568" stroke="#51416a" stroke-width="4"/>"""


def scroll(name, art, speed):
    return dict(
        id=name,
        width=2,
        svg=svg(art + '<g transform="translate(1280 0)">' + art + "</g>", 2560),
        expr={"x": f"1-fract(t*{speed}/1280)"},
    )


CABIN = """<g stroke="#221e40" stroke-width="9">
<path fill="#78405b" d="M356 410L386 325Q389 299 411 300H462Q492 302 501 343L540 402Z"/>
<path fill="#382b50" d="M401 394L426 333Q429 321 455 321L493 331L550 410Z"/>
<path fill="#1a8b92" d="M466 412Q439 331 518 283L601 270L647 322L666 401Z"/>
<path fill="#5be2cb" d="M540 274Q467 257 452 310Q441 331 490 348L570 313Z"/>
<path fill="#221e40" d="M705 322L756 366L722 390Z"/>
<path d="M749 379L675 270" stroke-width="17"/>
<path d="M737 361L681 279" stroke="#916473" stroke-width="4"/>
<path fill="#ff8b43" d="M579 357L662 340L681 310Q688 293 702 299L719 321Q731 337 715 358L670 395H560Z"/>
<path fill="#3dc6af" d="M516 383Q498 326 545 327L644 341L630 390Z"/>
</g>
<path fill="#18808d" d="M521 374L606 360L622 345L637 348L626 387H521Z"/>
<path d="M644 344L632 385M629 341L617 381" stroke="#ffe5ac" stroke-width="7"/>
<path d="M682 318L695 324M679 330L689 334" stroke="#9c3b39" stroke-width="4"/>
<path d="M468 310Q465 284 494 284M516 350Q530 332 553 339" stroke="#c0ffe7" stroke-width="6" fill="none"/>"""

SCARF = """<path d="M515 287C449 247 413 302 344 252L355 277L316 284C409 343 435 274 510 317Z" fill="#ffbb36" stroke="#271e43" stroke-width="7"/>
<path d="M356 290Q398 307 451 282L390 291Z" fill="#e66533"/>
<path d="M367 270L377 295M384 276L390 298" stroke="#fff3c7" stroke-width="7"/>"""

HEAD = """<g stroke="#251e40" stroke-width="8">
<path d="M491 202Q437 149 457 70Q511 86 533 134Q560 123 595 132L650 70Q670 116 642 172Q665 194 655 222L685 240Q677 290 601 302L576 319L564 302Q509 303 471 272L487 269L451 240L480 241L462 215Z" fill="#ff9246"/>
<path d="M485 168Q467 129 471 101Q502 120 510 147M612 137L644 99Q646 129 633 151" fill="#a53d51" stroke-width="4"/>
<path d="M529 142L499 110L547 119L525 92Q582 90 610 138" fill="#ff9246"/>
</g>
<path d="M504 119L553 127L541 101Q569 102 592 122L548 111L563 137Z" fill="#ffce68"/>
<path d="M485 186L501 162L497 196L525 174L508 218L518 253L474 225L488 224Z" fill="#ed5533"/>
<path d="M494 247Q528 225 565 253Q593 258 613 231Q630 209 657 232L681 241Q671 284 599 298L577 312L566 297Q513 296 482 274L503 271L467 245Z" fill="#fff2ce"/>
<path d="M499 272L543 275L534 258Q558 279 590 284L577 291Q539 296 499 272Z" fill="#ffc48c"/>
<path d="M641 230Q647 218 679 224Q699 228 679 249Q669 260 661 251Z" fill="#241d3c"/>
<path d="M655 230L671 229" stroke="#917297" stroke-width="5"/>
<path d="M608 256Q631 268 650 252Q641 285 618 274Z" fill="#36203b" stroke="#382038" stroke-width="4"/>
<path d="M617 269Q629 264 636 270Q625 279 617 269Z" fill="#fa747e"/>
<path d="M535 182Q548 167 566 172M616 169Q627 163 635 170" stroke="#53253d" stroke-width="7" fill="none"/>
<path d="M523 234L516 242M535 236L529 242M548 237L543 243" stroke="#ce4640" stroke-width="4"/>
<path d="M504 284Q554 310 598 299L589 319Q560 337 505 314Z" fill="#ffb42a" stroke="#271e43" stroke-width="7"/>
<path d="M521 300L530 316" stroke="#fff2b2" stroke-width="6"/>"""

EYES = """<g fill="#fff6da" stroke="#281d3b" stroke-width="6">
<ellipse cx="560" cy="212" rx="23" ry="25"/><ellipse cx="631" cy="202" rx="15" ry="21"/></g>
<g fill="#281d3b"><ellipse cx="568" cy="212" rx="16" ry="24"/><ellipse cx="637" cy="203" rx="11" ry="20"/></g>
<path d="M555 218Q567 229 580 215Q576 244 555 218ZM629 209Q640 216 645 207Q643 227 629 209Z" fill="#26cccb"/>
<g fill="#fff"><circle cx="562" cy="201" r="7"/><circle cx="634" cy="194" r="5"/><circle cx="574" cy="213" r="3"/></g>"""

BODY = """<defs>
<linearGradient id="enamel" x2="0" y2="1">
<stop stop-color="#ffcc72"/><stop offset=".19" stop-color="#ff5e42"/><stop offset=".62" stop-color="#eb2340"/><stop offset="1" stop-color="#8f184a"/>
</linearGradient>
<linearGradient id="glass" x2="1" y2="1"><stop stop-color="#fcffee"/><stop offset=".6" stop-color="#50ced9"/><stop offset="1" stop-color="#2b508a"/></linearGradient>
</defs>
<g stroke="#211e40" stroke-width="9">
<path d="M696 390L740 286Q753 276 769 293L837 389Z" fill="url(#glass)"/>
<path d="M751 289L815 384" stroke="#ffe8b2" stroke-width="6"/>
<path d="M230 545H1050V419H230Z" fill="#16142f"/>
<path d="M153 409L180 391Q256 361 393 368L460 380H813L877 369Q982 355 1076 416Q1119 442 1123 481L1116 534L1035 550C1035 392 824 394 819 548H463C460 390 249 396 246 546L167 527L149 484Z" fill="url(#enamel)"/>
<path d="M460 546H816L808 561H469Z" fill="#ff7341"/>
<path d="M149 424H217L203 456H145Z" fill="#9d1744"/>
<path d="M1034 412Q1091 399 1115 465L1075 463Z" fill="#fff7c7"/>
<path d="M1082 500H1132V528H1074ZM136 490H200L208 521H146Z" fill="#aaa8c0"/>
</g>
<path d="M156 434H200M1089 507H1127M146 498H192" stroke="#ffefc9" stroke-width="7"/>
<path d="M203 396L355 379L473 396L800 393Q936 350 1027 401Q935 385 799 409L461 410Z" fill="#ffdf95"/>
<path d="M251 448Q336 354 436 428Q336 372 251 448ZM829 455Q893 369 1009 427Q889 386 829 455Z" fill="#ff9270"/>
<path d="M478 394L504 517Q509 530 538 530H737L779 398" stroke="#961347" stroke-width="4" fill="none"/>
<path d="M459 497L772 476L804 469L789 507L468 519Z" fill="#9c1444"/>
<path d="M464 495L786 476M468 504L783 487" stroke="#ffc166" stroke-width="4"/>
<path d="M777 492L798 471M777 508L801 485M779 522L805 502" stroke="#371e44" stroke-width="7"/>
<path d="M507 422H554" stroke="#861744" stroke-width="13"/><path d="M507 419H550" stroke="#fff3bc" stroke-width="6"/>
<path d="M751 384L739 356" stroke="#231d3e" stroke-width="11"/>
<path d="M749 366H706Q688 361 695 337Q724 322 746 338Z" fill="#ef3042" stroke="#211e40" stroke-width="7"/>
<path d="M704 342L731 340" stroke="#ffcc8e" stroke-width="5"/>
<path d="M658 414L632 453H657L642 488L698 436H672L692 414Z" fill="#ffe193" stroke="#a51d46" stroke-width="3"/>"""


def wheels(x):
    spokes = "".join(
        f'<path transform="rotate({i * 72})" d="M-9 -6L-15 -53L8 -56L7 -6Z" fill="#ffe6b1"/>' for i in range(5)
    )
    return svg(f"""<g transform="translate({x} 537)">
    <circle r="94" fill="#17132f"/><circle r="84" fill="none" stroke="#342942" stroke-width="6"/>
    <circle r="64" fill="#fff0c3"/><circle r="57" fill="#3b2c4d" stroke="#d67c60" stroke-width="5"/>
    {spokes}<circle r="24" fill="#261f42"/><circle r="15" fill="#ff6b46"/><circle r="8" fill="#ffc56e"/>
    </g>""")


def plan(duration, kind="video", cat=False, blue=False, sound=True, catrabbit=False):
    head = HEAD
    if catrabbit:
        head = head.replace("Q437 149 457 70Q511 86 533 134", "C417 104 369 46 421 48Q464 43 533 134")
        head = head.replace("L650 70Q670 116 642 172", "C615 52 633 37 663 49Q694 67 642 172")
        head = head.replace(
            "Q467 129 471 101Q502 120 510 147M612 137L644 99Q646 129 633 151",
            "Q400 67 424 70Q445 70 510 147M612 137Q647 53 660 75Q673 91 633 151",
        )
        head = head.replace("#a53d51", "#f19bad")
    if cat or catrabbit:
        head = head.replace("#ff9246", "#9e98bf").replace("#ffce68", "#dfd4ee").replace("#ed5533", "#665582")
        head += '<path d="M520 251L435 244M525 260L446 275M660 264L704 253M652 271L693 280" stroke="#352343" stroke-width="4"/>'
    body = BODY
    if blue:
        for a, b in zip(
            ["ffcc72", "ff5e42", "eb2340", "8f184a", "ff7341", "ff9270", "9c1444", "961347", "ef3042"],
            ["dcfff7", "4be7ec", "247acf", "36316f", "449ad8", "98e7ff", "382a71", "193d82", "3ab1e4"],
        ):
            body = body.replace("#" + a, "#" + b)
    drift = "-66+118*smoothstep(0,.34,p)-98*smoothstep(.36,.74,p)+132*smoothstep(.76,1,p)"
    speed = 860
    layers = [
        dict(id="bay", svg=svg(SKY)),
        scroll("coast", coast(), 82),
        scroll("palms", verge(), 512),
        scroll("road", ROAD, speed),
        dict(id="car", group=True, expr=dict(x=f".5+({drift})/1280")),
        dict(id="chassis", group=True, parent="car", expr=dict(y=".5+.003*sin(15*t)+.0014*sin(25*t)")),
        dict(
            id="scarf",
            parent="chassis",
            svg=svg(SCARF),
            ax=0.39,
            x=0.39,
            ay=0.41,
            y=0.41,
            expr=dict(rotate="5*sin(t*13)+3*sin(t*22)"),
        ),
        dict(id="driver", parent="chassis", svg=svg(CABIN)),
        dict(
            id="head",
            parent="chassis",
            svg=svg(head),
            ax=0.435,
            x=0.435,
            ay=0.42,
            y=0.42,
            expr=dict(rotate="2*sin(5*t)-6*sin(pi*p)+1.6*sin(11*t)", y=".42+.005*sin(t*8)"),
        ),
        dict(
            id="eyes",
            parent="head",
            svg=svg(EYES),
            ay=0.29,
            y=0.29,
            expr=dict(sy="1-.94*max(0,1-abs(fract((t+.77)/2.11)-.5)*25)"),
        ),
        dict(id="body", parent="chassis", svg=svg(body)),
    ]
    # Keep the ground shadow level with the axles even on suspension travel.
    wheels_and_shadow = [
        dict(id="shadow", svg=svg('<ellipse cx="632" cy="619" rx="507" ry="19" fill="#17122f" opacity=".8"/>'))
    ]
    for x in (355, 927):
        wheels_and_shadow.append(
            dict(
                id=f"wheel{x}",
                svg=wheels(x),
                ax=x / 1280,
                ay=537 / 720,
                x=x / 1280,
                y=537 / 720,
                expr=dict(rotate=f"({speed}*t+({drift})+66)*180/(94*pi)"),
            )
        )
    layers.append(dict(id="axles", scene="running", parent="car"))
    return dict(
        mode="NORMAL",
        fps=30,
        duration=duration,
        format="horizontal",
        output=kind,
        layers=layers,
        scenes=dict(running=dict(duration=duration, layers=wheels_and_shadow)),
        audio=[dict(tone=81, instrument="motor", volume=0.50, audio_in=0.16, audio_out=0.24)] if sound else [],
        camera=dict(expr=dict(scale="1.01+.13*sin(pi*p)*sin(pi*p)", y=".5+.005*sin(5*t)")),
    )


def match(request, duration, kind, fmt):
    """Reserve this shot for simple matching briefs. Let the artist handle other details."""
    if kind not in ("video", "gif") or fmt != "horizontal":
        return None
    prompt = request.lower().replace("ё", "е")
    if not (
        re.search(
            r"\b(фурри|фури|лис|лиса|лисичка|лисенок|кот|котик|кошка|котенок|котокроль|furry|fox|cat)\b", prompt
        )
        and re.search(r"\b(едет|катается|мчится|гонит|за рулем|ведет|водит|drives|driving)\b", prompt)
        and re.search(r"\b(машин[аеуы]|автомобил[яье]|авто|кабриолет[ае]?|car)\b", prompt)
    ):
        return None
    rest = re.sub(
        r"\b(?:без звука|со звуком|на закате|вдоль моря|у моря|за рулем|вид сбоку|16:9|2[дd]|кодом)\b",
        "",
        prompt,
    )
    rest = re.sub(r"\d+(?:[.,]\d+)?\s*(?:секунд[уы]?|сек|с|seconds?|s)\b", "", rest)
    if re.search(r"[^а-яa-z\s.,!\-]", rest):
        return None
    allowed = """сделай зделай создай сгенерируй нарисуй анимируй видео ролик анимацию гиф мультик мне пожалуйста где как
    фурри фури лис лиса лисичка лисенок кот котик кошка котенок котокроль едет катается мчится гонит ведет водит на по в
    машине машина машины машину автомобиле автомобиль автомобиля авто кабриолете кабриолет кабриолета дороге
    красной красном красную красный синей синем синюю синий горизонтальное мультяшное мультяшный мультяшная
    make a video of furry fox cat drives driving car red blue gif""".split()
    if any(word not in allowed for word in re.findall(r"[а-яa-z]+", rest)):
        return None
    return plan(
        duration,
        kind,
        cat=bool(re.search(r"\b(кот|кош|cat)", prompt)),
        catrabbit="котокроль" in prompt,
        blue=bool(re.search(r"\b(син|blue)", prompt)),
        sound="без звука" not in prompt,
    )
