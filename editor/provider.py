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


def failure(error):
    data = json.dumps(error, ensure_ascii=False).lower()[:2000]
    if re.search(r"content[_ -]?filter|moderation|safety|policy.violation|blocked|refusal", data):
        return ApiError("Фильтр модели отклонил запрос.", 403)
    if re.search(r"insufficient|quota|balance|billing|credit|баланс|payment.required|\b402\b", data):
        return ApiError("Провайдер отклонил запрос. Проверь баланс и лимиты API.", 402)
    if re.search(r"rate[_ -]?limit|too many requests|\b429\b", data):
        return ApiError("Достигнут лимит запросов провайдера. Попробуй позже.", 429)
    if re.search(r"invalid.api.key|unauthorized|authentication|permission.denied|forbidden|\b40[13]\b", data):
        return ApiError("Провайдер не дал доступ. Проверь API-ключ и права на модель.", 401)
    if re.search(r"context[_ ]length|context window|too many tokens|prompt.too.long", data):
        return ApiError("Запрос не помещается в контекст модели. Сократи описание или число вложений.", 400)
    if re.search(
        r"model.not.found|unknown model|invalid.request|unsupported.parameter|\b40[04]\b|\b422\b", data
    ):
        return ApiError("Провайдер не принял модель или параметры. Проверь /adx_model.", 400)
    return ApiError("Провайдер прервал ответ. Полный результат не получен.", 502)
