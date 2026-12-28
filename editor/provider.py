"""Classify model failures without exposing provider messages in group chats."""

import json
import math
import re
import time

from .legacy import ApiError

TRANSIENT = (408, 500, 502, 503, 504, 520, 522, 524)
_stream_pause = {}


def stream_allowed(url, model):
    return time.monotonic() >= _stream_pause.get((url, model), 0)


def pause_stream(url, model):
    _stream_pause[url, model] = time.monotonic() + 300


def output_limit(detail, requested):
    """Only use an explicit provider ceiling, never a quoted input/usage count."""
    match = re.search(
        r"(?:can only afford|maximum (?:output|completion) tokens? (?:is|are)|"
        r"max_tokens (?:must be (?:at most|<=|less than or equal to)|cannot exceed))[: ]+([0-9,]+)\b",
        detail.lower()[:2000],
    )
    if match and requested:
        digits = match[1].replace(",", "")
        if digits and 1024 <= int(digits) < requested:
            return int(digits)


class InputError(ApiError):
    """Changing effort or transport cannot fix these inputs."""


class ContextLimit(InputError):
    """The prompt and requested output exceeded the model context."""


def output_stop(reason, usage):
    """Only expose known numeric counters, never the raw provider response."""
    usage = usage if isinstance(usage, dict) else {}
    details = usage.get("completion_tokens_details") or usage.get("output_tokens_details")
    counts = [
        ("вход", usage.get("prompt_tokens", usage.get("input_tokens"))),
        ("выход", usage.get("completion_tokens", usage.get("output_tokens"))),
        ("из них на рассуждения", details.get("reasoning_tokens") if isinstance(details, dict) else None),
    ]
    stats = "".join(f" · {label} {n}" for label, n in counts if type(n) is int and 0 <= n < 10**10)
    return f"Лимит длины одного ответа ({reason}){stats}"


def rate_error(data):
    if re.search(r"tokens? per min|\btpm\b", data):
        unit = "токенов в минуту (TPM)"
    elif re.search(r"requests? per min|\brpm\b", data):
        unit = "запросов в минуту (RPM)"
    elif re.search(r"requests? per day|\brpd\b", data):
        unit = "запросов за день (RPD)"
    else:
        return ApiError("Лимит частоты API. Провайдер не уточнил тип ограничения.", 429)
    info = f"Лимит {unit}"
    for key, label in (("limit", "предел"), ("used", "использовано"), ("requested", "запрошено")):
        match = re.search(r"\b" + key + r"[: ]+([\d,]{1,14})\b", data)
        if match:
            info += f" · {label} {match[1].replace(',', '')}"
    return ApiError(info, 429)


def retry_delay(headers):
    seconds = headers.get("Retry-After")
    if isinstance(seconds, str) and re.fullmatch(r"[0-9]{1,8}", seconds):
        return f" · повтор через {seconds} с"
    return ""


QUOTUM_LIMITS = {
    "free-daily-cap": "Дневные токены модели исчерпаны",
    "free-quota-spent": "Дневные токены модели исчерпаны",
    "officina-quota-spent": "Квота модели исчерпана",
    "free-pool-spent": "Исчерпан общий бесплатный пул Quotum",
    "free-month-spent": "Исчерпан месячный лимит",
    "free-messages-spent": "Исчерпан лимит бесплатных сообщений",
    "daily-budget": "Исчерпан дневной бюджет ключа или проекта",
}
BUSY = {
    "free-queue-full": "Очередь Quotum занята",
    "free-preempted": "Quotum прервал бесплатный запрос",
    "project-rate-limit": "Слишком много запросов проекта",
}


class Busy(ApiError):
    """Temporary provider congestion, even when reported as HTTP 503."""


class DayLimit(ApiError):
    """A longer quota window, never automatically replay this request."""


def failure(error, http=None):
    if isinstance(error, str):
        try:
            error = json.loads(error)
        except ValueError:
            pass
    if isinstance(error, dict) and error.get("error"):
        error = error["error"]
    status = error if isinstance(error, int) else None
    if isinstance(error, dict):
        status = error.get("status") or error.get("status_code") or error.get("code")
        error = [error.get(k) for k in ("code", "type", "message", "detail", "reason")]
    status = str(status)
    data = json.dumps(error, ensure_ascii=False).lower()[:2000]
    if re.search(r"content[_ -]?filter|moderation|safety|policy.violation|refusal", data):
        return ApiError("Фильтр модели отклонил запрос.", 403)
    if re.search(r"context[_ ]length|context window|prompt.too.long", data):
        match = re.search(r"(?:context length|context window)(?: is| of|:)? ([0-9,]{1,14}) tokens", data)
        if match:
            return ContextLimit(f"Лимит контекста модели — {match[1]} токенов на запрос и ответ.", 400)

        return ContextLimit(
            "Запрос не помещается в контекст модели. Сократи описание или число вложений.", 400
        )
    if re.search(
        r"(?:image|vision|multimodal).{0,40}(?:unsupported|not supported)|does not support.{0,25}image", data
    ):
        return InputError(
            "Модель не принимает фото. Выбери модель с поддержкой изображений или настрой VISION_MODEL.", 400
        )
    for code, text in QUOTUM_LIMITS.items():
        if code in data:
            return DayLimit(f"{text} ({code}).", 429)
    for code, text in BUSY.items():
        if code in data:
            return Busy(f"{text} ({code}).", 429)
    if "model-not-in-key" in data:
        return ApiError("Эта модель недоступна на ключе Quotum. Проверь /adx_model.", 401)
    if "duplicate_response" in data:
        return ApiError("Quotum уже принял запрос, но не вернул копию ответа.", 409)
    if re.search(
        r"insufficient.quota|quota.exceeded|quota.exhausted|exceeded.{0,20}quota|billing.hard.limit", data
    ):
        return DayLimit("API сообщил об исчерпании квоты. Проверь лимиты ключа и модели.", 402)
    if re.search(
        r"insufficient.(?:funds|credits?|balance)|not enough (?:credits?|funds)|can only afford|payment.required|недостаточно средств",
        data,
    ):
        return ApiError("API сообщил, что для этого запроса недостаточно средств.", 402)
    if http == 402 or status == "402":
        return ApiError("API требует оплату (402). Проверь тариф и доступный баланс у провайдера.", 402)
    if http == 429 or status == "429" or re.search(r"rate[_ -]?limit|too many requests|per minute", data):
        return rate_error(data)
    ceiling = output_limit(data, 10**10)
    if ceiling:
        return InputError(f"Лимит длины ответа у провайдера — {ceiling} токенов.", 400)
    if "too many tokens" in data:
        return InputError("Лимит токенов. API не уточнил, на входе или на выходе.", 400)
    if (
        http in (401, 403)
        or status in ("401", "403")
        or re.search(r"invalid.api.key|unauthorized|authentication|permission.denied|forbidden", data)
    ):
        return ApiError("Провайдер не дал доступ. Проверь API-ключ и права на модель.", 401)
    if re.search(r"insufficient.resources|no.available.channel|overloaded|insufficient.capacity", data):
        return ApiError("У провайдера нет свободных ресурсов для модели.", 503)
    if status in ("400", "404", "422") or re.search(
        r"model.not.found|unknown model|invalid.request|unsupported.parameter", data
    ):
        return ApiError("Провайдер не принял модель или параметры. Проверь /adx_model.", 400)
    return ApiError("Провайдер прервал ответ. Полный результат не получен.", 502)


class WaitingForKeys(ApiError):
    def __init__(self, message, status, retry_in):
        super().__init__(message, status)
        self.retry_in = retry_in


class KeyCooldowns:
    """Keep only sanitized provider explanations. Never expose a key or raw response."""

    def __init__(self):
        self.until = {}

    def ready(self, routes):
        now = time.monotonic()
        self.until = {route: value for route, value in self.until.items() if value[0] > now}
        active = [route for route in routes if route not in self.until]
        if routes and not active:
            errors = [self.until[r] for r in routes]
            when, status, _, _ = min(errors, key=lambda item: item[0])
            delay = math.ceil(when - now)
            lines = [f"{routes[0][2]} · ответ API"]
            for i, (_, _, reason, _) in enumerate(errors[:4], 1):
                lines.append(f"Ключ {i} · {reason}")
            lines.append(f"Ближайшая повторная проверка через {delay} с. Это не время сброса квоты.")
            transient = [math.ceil(end - now) for end, _, _, retry in errors if retry]
            raise WaitingForKeys("\n".join(lines), status, min(transient, default=None))
        return active

    def pause(self, route, error, headers, http=200):
        delay = headers.get("Retry-After")
        explicit = isinstance(delay, str) and re.fullmatch(r"[0-9]{1,8}", delay)
        # A long, expensive request being refused does not rule out a shorter one.
        if error.status == 402 and not explicit and not isinstance(error, DayLimit):
            return
        wait = 300 if isinstance(error, DayLimit) else 5
        if explicit:
            wait = max(1, min(86400, int(delay)))
        retry = isinstance(error, Busy) or (
            error.status == 429 and not isinstance(error, DayLimit) and bool(explicit)
        )
        reason = f"HTTP {http} · {str(error)[:105]}"
        self.until[route] = (time.monotonic() + wait, error.status, reason, retry)
