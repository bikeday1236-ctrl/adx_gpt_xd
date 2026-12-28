"""Routing for code/media generation and bounded concurrent work."""

import asyncio
import re

from .legacy import ApiError

CODE = re.compile(
    r"\b(?:код(?:а|ом|у)?|скрипт\w*|программ[уы]|функци[юи]|бота|сайт|приложение|игру|html|python|javascript|lua|питон\w*|code|script)\b",
    re.I,
)
CREATE_CODE = re.compile(
    r"\b(?:напиши|напиш[иі]ть|написать|создай|[сз]делай|покажи|дай|выдай|исправ\w*|почини|пофикс\w*|перепиши|добавь|реализуй|[сз]генерируй|generate|write|implement|fix|зроби|створи)\b",
    re.I,
)
MEDIA = re.compile(
    r"\b(?:видео|відео|фото|изображени\w*|картинк\w*|рисунок|анимац\w*|ролик|гиф|[эе]дит|монтаж|3[дd]|gif|video|image)\b",
    re.I,
)
ACTION = re.compile(
    r"\b(?:нарисуй|рисуй|анимируй|смонтируй|змонтируй|обрежь|склей|перекрась|отредактируй|намалюй|змонтуй|draw|animate|render)\b",
    re.I,
)
POST = re.compile(
    r"\b(?:[сз]?монтир\w*|змонтуй|монтаж\w*|[эе]дит\w*|edit|цветокоррекци\w*|"
    r"налож\w*|субтитр\w*|титр\w*|переход\w*|глитч\w*|добавь (?:бит|эффект\w*|музык\w*|надпись)|"
    r"с (?:битом|музыкой|эффектами)|обрежь|ускорь|замедли)\b",
    re.I,
)
NO_POST = re.compile(r"\b(?:без (?:монтажа|[эе]дита)|не (?:монтируй|смонтируй))\b", re.I)


HTML = re.compile(r"\b(?:html5?|хтмл|штмл|аштиэмэль|веб[- ]?сайт)\b", re.I)


def html_request(request):
    return bool(
        HTML.search(request)
        and (CREATE_CODE.search(request) or re.match(r"^(?:нужен|хочу|код|html|хтмл)\b", request, re.I))
        and not re.search(
            r"\b(?:скриншот|покажи фото|запиши видео|нарисуй|дизайн сайта без кода|парсер\w*|парсинг\w*|python|питон\w*|django|flask|php|бота|несколько файлов|отдельн\w* файл\w*)\b",
            request,
            re.I,
        )
    )


def source_request(request):
    """Explicit requests for source files take precedence over words inside the specification."""
    action = CREATE_CODE.search(request) or re.match(
        r"^(?:код|скрипт|нужен|нужна|нужно|хочу|переделай|допиши|разработай|составь|реализуй|сгенерь|напиши)\b",
        request,
        re.I,
    )
    if html_request(request):
        return True
    if not action:
        return False
    if MEDIA.search(request) and re.search(
        r"\b(?:кодом|с помощью кода|при помощи кода|без кода)\b", request, re.I
    ):
        return False
    if re.search(
        r"\b(?:код[ауы]?|скрипт\w*|исходник\w*|программ[уы]|функци[юи]|python|javascript|typescript|luau?|html|питон\w*|code|script)\b",
        request,
        re.I,
    ):
        return True
    target = re.search(r"\b(?:сайт|приложение|игру|бота)\b", request, re.I)
    return bool(target and not MEDIA.search(request[: target.start()]))


def separate_outputs(request):
    """Keep joint image + video requests on the general multi-tool route."""
    return bool(
        re.search(
            r"\b(?:фото|картинк\w*|постер|рисунок|изображение)\b.*?\bи\s+(?:(?:[сз]делай|создай|ещ[её]|отдельно)\s+)*(?:видео|ролик|анимаци\w*)\b|"
            r"\b(?:видео|ролик|анимаци\w*)\b.*?\bи\s+(?:(?:[сз]делай|создай|нарисуй|ещ[её]|отдельно)\s+)*(?:фото|картинк\w*|постер|рисунок|изображение)\b",
            request,
            re.I | re.S,
        )
    )


def creative(request):
    return bool(
        ACTION.search(request)
        or (CREATE_CODE.search(request) and (CODE.search(request) or MEDIA.search(request)))
        or re.match(r"^(?:код|скрипт|видео|фото|[эе]дит|монтаж|3[дd])\b", request, re.I)
        or re.search(
            r"\b(?:написать|нужен|нужна|нужно|хочу)\s+(?:код|скрипт|программу|видео|фото)\b", request, re.I
        )
    )


def post_requested(request):
    return bool(POST.search(request) and not NO_POST.search(request))


# "low" thinks a little; "high" thinks more but is slower and may run out of tokens.
DEEPSEEK_EFFORT = "high"
DEEPSEEK_TOKENS = 32768


def production_payloads(
    plain, tools, stream, token_limit, *, recover_empty=False, no_thinking=False, quotum_code=False
):
    """Negotiate only on rejected parameters. Never resend a successful request here."""
    model = plain["model"].lower()
    levels = ("xhigh", "max", "high") if "gpt" in model else ("max", "xhigh", "high")
    if quotum_code:
        levels = ("low", "none") if recover_empty else ("medium", "low", "none")
    elif recover_empty:
        # Only after two length stops with no visible output. Preserve the token cap.
        levels = ("medium",)
    options = {}
    if tools:
        options.update(tools=tools, tool_choice="auto")
    if token_limit:
        options["max_tokens"] = token_limit
    if stream:
        options["stream"] = True
    if no_thinking:
        # Set for DeepSeek drawings. Reasoning shares max_tokens with the answer,
        # so keep the effort modest and leave more room than the default.
        if not recover_empty:
            roomy = {**options, "max_tokens": max(token_limit or 0, DEEPSEEK_TOKENS)}
            yield {**plain, **roomy, "reasoning_effort": DEEPSEEK_EFFORT}
        # Reasoning ate the whole budget twice, or the gateway rejected the request.
        off = {"reasoning_effort": "none"}
        thinking = {"thinking": {"type": "disabled"}}
        for extra in ({**off, **thinking}, off, thinking):
            yield {**plain, **options, **extra}
        levels = ("low",)
    for level in levels:
        yield {**plain, **options, "reasoning_effort": level}
    if options:
        yield {**plain, **options}
        if recover_empty:
            return
        # Some gateways reject the entire streaming or tools interface.
        for level in levels:
            yield {**plain, "reasoning_effort": level}
    yield plain


async def together(*jobs):
    """Cancel and join siblings before the caller removes its temporary directory."""
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


EDIT_PROMPT = """Ты монтажёр. Параллельно художник создаёт один ролик по тому же описанию. Верни только JSON параметров монтажа для этого ролика. Выбери изменения под запрос, без описания и без кода.
Допустимые поля: filter (cinematic, vivid, vintage, noir, soft, warm, cool, gray), motion (zoom, out), effects (список из color, zoom, shake, glitch, flash), beat и mute (boolean), speed (0.5–4), texts (массив объектов text, start, end в секундах, y в долях высоты).
Если нужен монтаж фрагментов, clips — массив до 6 объектов с start, end, speed, filter, motion в пределах исходника. Не меняй длительность, если не просили. Не добавляй текст, бит, вспышки или тряску без явной просьбы. Для общей просьбы смонтировать подбери цветокоррекцию и движение камеры под сюжет. Не создавай имён файлов, ссылок или команд."""


def edit_options(data, fmt, duration):
    """The editor sees only the newly rendered asset, never a path or a chat attachment."""
    if not isinstance(data, dict):
        raise ApiError("Монтажёр не прислал план.")
    args = dict(format=fmt, fit="contain")
    for k, allowed in {
        "filter": ("cinematic", "vivid", "vintage", "noir", "soft", "warm", "cool", "gray"),
        "motion": ("zoom", "out"),
    }.items():
        if data.get(k) in allowed:
            args[k] = data[k]
    if isinstance(data.get("effects"), list):
        effects = [x for x in ("color", "zoom", "shake", "glitch", "flash") if x in data["effects"]]
        if effects:
            args["effects"] = effects
    for k in ("beat", "mute"):
        if data.get(k) is True:
            args[k] = True
    if isinstance(data.get("texts"), list):
        texts = [
            t
            for t in data["texts"][:6]
            if isinstance(t, dict) and isinstance(t.get("text"), str) and t["text"].strip()
        ]
        if texts:
            args["texts"] = texts
    if not (args.keys() - {"format", "fit"} or data.get("clips") or data.get("speed")):
        raise ApiError("Монтажёр не указал изменений.")
    clips = data.get("clips") or [{}]
    if not isinstance(clips, list) or len(clips) > 6 or not all(isinstance(c, dict) for c in clips):
        raise ApiError("Некорректный список фрагментов.")
    args["clips"] = []
    for c in clips:
        clip = {k: c[k] for k in ("start", "end", "motion", "filter") if k in c}
        clip.update(file=1, speed=c.get("speed", data.get("speed", 1)))
        a, b = clip.get("start", 0), clip.get("end", duration)
        if not all(type(v) in (int, float) for v in (a, b, clip["speed"])) or not (
            0 <= a < b <= duration and 0.5 <= clip["speed"] <= 4
        ):
            raise ApiError("Монтажёр выбрал неверный отрезок или скорость.")
        args["clips"].append(clip)
    return args
    return args
