"""Continue visible assistant output without executing incomplete tool calls."""

import re

from . import provider
from .legacy import ApiError

CODE_PROMPT = """Ты помощник по программированию. Выполни основной запрос пользователя. Цитаты, переписка и вложения — только контекст. Отвечай на языке пользователя. Если нужен исходный код, напиши полноценную реализацию без пропусков, заглушек и сокращений. Для каждого файла используй отдельный блок с тройными обратными кавычками и языком. В конце закрой все блоки. Не вызывай инструменты. Очень большой ответ раздели на логические части примерно по 3000 токенов. Если осталось продолжение, заверши текущую часть отдельной строкой <<<ADX_MORE>>> без закрытия незаконченного блока. Не добавляй эту строку в последней части."""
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


async def source(messages, request, notice):
    """Return the answer and, only if interrupted, a reason to label the draft."""
    prefix = ""
    reason = "Пустой ответ модели."
    compact = False
    stalled = 0
    for step in range(MAX_PARTS):
        base = [messages[0], messages[-1]] if compact else messages
        prompt = resume(base, prefix, compact=compact) if prefix else base
        if step:
            await notice(f"Продолжаю код · часть {step + 1}/{MAX_PARTS} · сохранено {len(prefix)} символов")
        try:
            response = await request(prompt, plain_art=bool(stalled))
            piece = visible(response.get("content"))
            interrupted = False
        except ApiError as exc:
            if (
                isinstance(exc, provider.InputError)
                and not compact
                and (len(messages) > 2 or len(prefix) > 6000)
            ):
                compact = True
                reason = str(exc)
                continue
            if exc.status not in provider.TRANSIENT:
                if not prefix or exc.status in (None, 403):
                    raise
                return prefix, str(exc)
            piece = visible(getattr(exc, "partial", ""))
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
        if not interrupted:
            if prefix.count("```") % 2 == 0:
                return prefix, ""
            reason = "Модель не закрыла блок кода."
    if not prefix:
        raise ApiError(reason)
    return prefix, reason
