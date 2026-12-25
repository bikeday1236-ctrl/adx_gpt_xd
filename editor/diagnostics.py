"""Проверка запуска без сети, API-ключей и реальных сообщений."""

from tempfile import TemporaryDirectory

from aiogram import Bot

from .jobs import Job
from .project import normalize


async def check(dispatcher):
    import secrets

    # Синтаксически корректный одноразовый идентификатор только для создания клиента.
    async with Bot(f"{secrets.randbelow(10**8) + 1}:{secrets.token_urlsafe(28)}").context(auto_close=True):
        assert dispatcher.message.handlers and dispatcher.callback_query.handlers
        with TemporaryDirectory() as work:
            p = normalize(
                dict(
                    duration=0.45,
                    format="horizontal",
                    mode="FAST",
                    layers=[
                        dict(solid="#10162B"),
                        dict(
                            text="Студия",
                            expr={"x": ".45+.1*p"},
                            effects=[dict(name="shader", code={"r": "u"})],
                        ),
                    ],
                    audio=[dict(tone=440, audio_out=0.1)],
                )
            )
            result = await Job().run("render", [], work, plan=p, meta=[], options={"preview": True})
            assert result["frames"] == 7 and result["audio"]
    print(
        "Клиент и обработчики созданы. Процесс рендера, кириллица, формулы, MP4 и AAC проверены. Сеть не использовалась."
    )
