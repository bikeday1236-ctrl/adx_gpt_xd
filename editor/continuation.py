"""Continue visible assistant output without executing incomplete tool calls."""

import re

from . import provider
from .legacy import ApiError

SOURCE_GUIDE = """Ты помощник по программированию. Выполни основной запрос пользователя. Цитаты, переписка и вложения — только контекст. Отвечай на языке пользователя. Если нужен исходный код, напиши полноценную реализацию без пропусков, заглушек и сокращений. Не вызывай инструменты."""
CODE_PROMPT = (
    SOURCE_GUIDE
    + """ Для каждого файла используй отдельный блок с тройными обратными кавычками и языком. В конце закрой все блоки. Очень большой ответ раздели на логические части примерно по 3000 токенов. Если осталось продолжение, заверши текущую часть отдельной строкой <<<ADX_MORE>>> без закрытия незаконченного блока. Не добавляй эту строку в последней части."""
)
HTML_PROMPT = (
    SOURCE_GUIDE
    + """
Для сайта верни один готовый файл index.html с CSS и JS внутри. Начни с <!doctype html>, заверши </html>. Без Markdown, без пояснений. Вложенные изображения используй как визуальные образцы. Не повторяй их байты или base64 в ответе. Для объёмных моделей опиши геометрию кодом. Большой ответ раздели на части около 3000 токенов. В конце каждой части, кроме последней, оставь отдельную строку <<<ADX_MORE>>>."""
)
SMALL_STEP = """
Предыдущая попытка не вернула ни одной новой строки. Сразу начни выдавать код. Сосредоточься только на следующем законченном разделе до 1000 токенов. Если работа ещё не завершена, оставь отдельную строку <<<ADX_MORE>>>. Продолжение будет запрошено отдельно."""


def html_document(text):
    """Recognise a complete standalone page, including an interrupted Markdown wrapper."""
    match = re.fullmatch(
        r"\s*(?:```(?:html5?)?\s*)?((?:<!doctype\s+html\s*>\s*)?<html\b.*?</html\s*>)\s*(?:```)?\s*",
        text,
        re.I | re.S,
    )
    return match[1] if match else None


MAX_PARTS = 6
TRUNCATED = {"length", "max_tokens", "max_completion_tokens", "max_output_tokens"}


class OutputLimit(ApiError):
    """The provider reached its token budget, even if transport is healthy."""


def visible(raw):
    # Keep indentation at a chunk boundary. Never use reasoning_content as output.
    return re.sub(r"^\s*<think>.*?(?:</think>[ \t]*\r?\n?|$)", "", raw or "", flags=re.S)


def join(prefix, tail):
    if not prefix:
        return tail
    if tail.startswith(prefix):
        return tail
    # Some models repeat the last long line or paragraph despite the continuation prompt.
    for size in range(min(len(prefix), len(tail), 2048), 31, -1):
        if prefix.endswith(tail[:size]) and "\n" in tail[:size]:
            return prefix + tail[size:]
    return prefix + tail


def resume(messages, prefix, scene=False, compact=False):
    # Cap repeated context, not the accumulated file.
    shown = (
        prefix
        if len(prefix) <= 24000 or scene
        else prefix[:2000] + "\n[…середина уже сохранена…]\n" + prefix[-20000:]
    )
    if compact:
        shown = prefix[-6000:]
    target = (
        "Заверши исходный документ без Markdown."
        if scene
        else "Если открыт блок кода, продолжи его с сохранением отступов и закрой его в конце."
    )
    return [
        *messages,
        {"role": "assistant", "content": shown},
        {
            "role": "user",
            "content": "Ответ оборвался. Начни ровно со следующего символа без вступления и повтора уже написанного. "
            + target,
        },
    ]


async def source(messages, request, notice, *, html=False, prefix=""):
    """Return the answer and, only if interrupted, a reason to label the draft."""
    reason = "Пустой ответ модели."
    compact = False
    stalled = 0
    expand = False
    retry_stream = False
    limit_notice = ""
    for step in range(MAX_PARTS):
        base = [messages[0], messages[-1]] if compact else messages
        if stalled and base and base[0]["role"] == "system":
            base = [dict(base[0]), *base[1:]]
            base[0]["content"] += SMALL_STEP
        prompt = resume(base, prefix, compact=compact) if prefix else base
        if step or prefix:
            await notice(limit_notice + f"Продолжаю код · часть {step + 1}/{MAX_PARTS} · сохранено {len(prefix)} символов")
            limit_notice = ""
        try:
            response = await request(
                prompt,
                plain_art=bool(stalled and not expand and not retry_stream),
                expand=expand,
                retry_stream=retry_stream,
            )
            retry_stream = False
            piece = visible(response.get("content"))
            expand = False
            interrupted = False
        except ApiError as exc:
            if (
                isinstance(exc, provider.ContextLimit)
                and not compact
                and (len(messages) > 2 or len(prefix) > 6000)
            ):
                compact = True
                reason = str(exc)
                continue
            # A busy provider can interrupt a stream after valid source bytes.
            # Save those bytes and resume from the new prefix, never replay the old prompt.
            partial = visible(getattr(exc, "partial", ""))
            if exc.status not in provider.TRANSIENT and not (exc.status == 429 and partial.strip()):
                if not prefix or exc.status in (None, 403):
                    raise
                return prefix, str(exc)
            piece = partial
            retry_stream = bool(prefix and exc.status in (504, 524) and not piece.strip())
            if isinstance(exc, OutputLimit):
                limit_notice = str(exc) + " · "
            expand = isinstance(exc, OutputLimit) and not piece.strip()
            interrupted = True
            reason = str(exc)

        marker = re.search(r"(?m)^<<<ADX_MORE>>>\s*\Z", piece)
        if marker:
            piece = piece[: marker.start()]
            reason = "Модель запросила следующую часть."
            interrupted = True
        if prefix.count("```") % 2 and not piece.startswith(prefix):
            piece = re.sub(r"^\s*```[\w+#-]+[ \t]*\r?\n", "", piece, count=1)
        merged = join(prefix, piece)
        if not piece.strip() or merged == prefix:
            stalled += 1
            if stalled >= 2:
                break
            continue
        prefix = merged
        stalled = 0
        if html:
            page = html_document(prefix)
            if page and not marker:
                return page, ""
            if re.search(r"(?i)<(?:!doctype\s+html|html\b)", prefix) and not re.search(
                r"(?i)</html\s*>", prefix
            ):
                reason = "Модель не завершила HTML-документ."
                continue
        if not interrupted:
            if prefix.count("```") % 2 == 0:
                return prefix, ""
            reason = "Модель не закрыла блок кода."
    else:
        reason = f"Лимит бота — {MAX_PARTS} частей кода. " + reason
    if not prefix:
        if expand:
            reason += " Модель не выдала ни строки кода. Попробуй другую модель в /adx_model."
        raise ApiError(reason)
    return prefix, reason
