import asyncio
import html
import logging
import os
import re
import sys

import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import Message

API_URL = "https://uncensoredlabs.dev/v1/chat/completions"
MODEL = os.getenv("MODEL") or "qwen4-35b-a3b-abliterated"
TEMPERATURE = float(os.getenv("TEMPERATURE") or 0.7)
MAX_TOKENS = int(os.getenv("MAX_TOKENS") or 2048)
TIMEOUT = int(os.getenv("TIMEOUT") or 120)
MAX_PARALLEL = int(os.getenv("MAX_PARALLEL") or 3)
RUN_SECONDS = int(os.getenv("RUN_SECONDS") or 0)  # 0 = без обмеження
KEYS = [k for k in (os.getenv("UNCENSOREDLABS_KEY_1"), os.getenv("UNCENSOREDLABS_KEY_2")) if k]

# Команда кирилицею не є "справжньою" командою Telegram, тому розбираємо її самі
CMD = re.compile(r"^/(?:адхгпт|adhgpt)(?:@(\w+))?(?:\s+(.*))?$", re.I | re.S)

HELP = (
    "Напиши /адхгпт і свій запит, наприклад:\n"
    "/адхгпт поясни, що таке Python\n\n"
    "Можна відповісти (Reply) цією командою на чуже повідомлення "
    "або відповісти на повідомлення бота.\n"
    "/help — довідка"
)

log = logging.getLogger("adhgpt")
dp = Dispatcher()
semaphore = asyncio.Semaphore(MAX_PARALLEL)
busy: set[int] = set()  # лише в пам'яті, нічого не зберігається


class ApiError(Exception):
    pass


async def ask(prompt: str, max_tokens: int = MAX_TOKENS) -> str:
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": TEMPERATURE,
        "max_tokens": max_tokens,
    }
    timeout = aiohttp.ClientTimeout(total=TIMEOUT)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for number, key in enumerate(KEYS, 1):
                headers = {"Authorization": f"Bearer {key}"}
                async with session.post(API_URL, json=payload, headers=headers) as resp:
                    if resp.status in (401, 403, 429):
                        log.warning("Ключ %s: HTTP %s", number, resp.status)
                        continue
                    if resp.status != 200:
                        log.error("API: HTTP %s", resp.status)
                        raise ApiError("Сервер моделі повернув помилку. Спробуй пізніше.")
                    data = await resp.json()
                    text = data["choices"][0]["message"].get("content")
                    if not text:
                        raise ApiError("Модель повернула порожню відповідь.")
                    return text
            raise ApiError("API-ключі недоступні або вичерпано ліміт.")
    except asyncio.TimeoutError:
        raise ApiError("Модель не відповіла вчасно. Спробуй ще раз.")
    except aiohttp.ClientError as e:
        log.error("З'єднання: %s", type(e).__name__)
        raise ApiError("Сервер моделі недоступний.")
    except (KeyError, IndexError, TypeError, ValueError):
        raise ApiError("Незрозуміла відповідь від сервера моделі.")


def split(text: str, size: int = 2000) -> list[str]:
    parts = []
    while len(text) > size:
        cut = text.rfind("\n", 0, size)
        if cut < size // 2:
            cut = size
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    parts.append(text)
    return [p for p in parts if p.strip()]


def to_html(text: str) -> str:
    out = []
    for i, block in enumerate(re.split(r"```(?:[\w+-]*\n)?(.*?)```", text, flags=re.S)):
        block = html.escape(block, quote=False)
        if i % 2:
            out.append(f"<pre>{block}</pre>")
            continue
        for j, piece in enumerate(re.split(r"`([^`\n]+)`", block)):
            if j % 2:
                out.append(f"<code>{piece}</code>")
            else:
                out.append(re.sub(r"\*\*([^\n]+?)\*\*", r"<b>\1</b>", piece))
    return "".join(out)


async def send(message: Message, text: str) -> None:
    for part in split(text):
        try:
            await message.reply(to_html(part), parse_mode="HTML")
        except TelegramBadRequest:
            await message.reply(part)
        await asyncio.sleep(0.5)


async def generate(message: Message, prompt: str) -> None:
    user_id = message.from_user.id if message.from_user else message.chat.id
    if user_id in busy:
        await message.reply("Зачекай, попередній запит ще обробляється.")
        return
    if len(busy) >= MAX_PARALLEL * 3:
        await message.reply("Бот зараз перевантажений, спробуй за хвилину.")
        return
    busy.add(user_id)
    status = None
    try:
        status = await message.reply("Генерую...")
        async with semaphore:
            answer = await ask(prompt[:8000])
        await send(message, answer)
    except ApiError as e:
        await message.reply(str(e))
    finally:
        busy.discard(user_id)
        if status:
            try:
                await status.delete()
            except TelegramBadRequest:
                pass


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer("Привіт! Я ADHGPT.\n\n" + HELP)


@dp.message(Command("help"))
async def help_command(message: Message):
    await message.answer(HELP)


@dp.message(F.text.regexp(CMD))
async def command(message: Message, bot: Bot):
    target, prompt = CMD.match(message.text).groups()
    me = await bot.me()
    if target and target.lower() != me.username.lower():
        return
    prompt = (prompt or "").strip()
    reply = message.reply_to_message
    quoted = (reply.text or reply.caption) if reply else None
    if quoted:
        prompt = f"Повідомлення:\n{quoted}\n\nЗапит:\n{prompt or 'Дай відповідь на нього.'}"
    if not prompt:
        await message.reply("Напиши запит після команди: /адхгпт твій текст")
        return
    await generate(message, prompt)


@dp.message(F.text & ~F.text.startswith("/"))
async def text_message(message: Message, bot: Bot):
    reply = message.reply_to_message
    to_bot = bool(reply and reply.from_user and reply.from_user.id == bot.id)
    if to_bot:
        await generate(message, f"Твоя попередня відповідь:\n{reply.text}\n\nПродовження:\n{message.text}")
    elif message.chat.type == "private":
        await generate(message, message.text)


async def stop_later():
    await asyncio.sleep(RUN_SECONDS)
    log.info("Час роботи вичерпано, зупиняюся")
    await dp.stop_polling()


async def main():
    if not KEYS:
        sys.exit("Немає UNCENSOREDLABS_KEY_1 / KEY_2")
    if "--check" in sys.argv:
        try:
            await ask("Відповідай одним словом: ок", max_tokens=50)
        except ApiError as e:
            sys.exit(f"API не працює: {e}")
        print("API працює")
        return
    token = os.getenv("BOT_TOKEN")
    if not token:
        sys.exit("Немає BOT_TOKEN")
    bot = Bot(token)
    await bot.delete_webhook()
    timer = asyncio.create_task(stop_later()) if RUN_SECONDS else None
    try:
        await dp.start_polling(bot)
    finally:
        if timer:
            timer.cancel()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(main())
