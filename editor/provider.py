"""Classify model failures without exposing provider messages in group chats."""

import json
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
    if re.search(r"context[_ ]length|context window|too many tokens|prompt.too.long", data):
        return ContextLimit("Запрос не помещается в контекст модели. Сократи описание или число вложений.", 400)
    if re.search(
        r"(?:image|vision|multimodal).{0,40}(?:unsupported|not supported)|does not support.{0,25}image", data
    ):
        return InputError(
            "Модель не принимает фото. Выбери модель с поддержкой изображений или настрой VISION_MODEL.", 400
        )
    if re.search(r"rate[_ -]?limit|too many requests|per minute", data):
        return ApiError("Достигнут лимит частоты запросов или токенов. Попробуй позже.", 429)
    if re.search(
        r"insufficient.quota|quota.exceeded|quota.exhausted|exceeded.{0,20}quota|billing.hard.limit", data
    ):
        return ApiError("API сообщил об исчерпании квоты. Проверь лимиты ключа и модели.", 402)
    if re.search(
        r"insufficient.(?:funds|credits?|balance)|not enough (?:credits?|funds)|can only afford|payment.required|недостаточно средств",
        data,
    ):
        return ApiError("API сообщил, что для этого запроса недостаточно средств.", 402)
    if http == 402 or status == "402":
        return ApiError("API требует оплату (402). Проверь тариф и доступный баланс у провайдера.", 402)
    if http == 429 or status == "429":
        return ApiError("Достигнут лимит запросов провайдера. Попробуй позже.", 429)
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
