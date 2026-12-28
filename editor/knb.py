"""Group rock-paper-scissors. Live matches are local to the polling process."""

import asyncio
import html
import logging
import re
import secrets
from datetime import timedelta

from aiogram import F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup

COMMAND = re.compile(r"^/(?:кнб|knb)(?:@(\w+))?(?:\s+(.*))?$", re.I | re.S)
USERNAME = re.compile(r"@[a-zA-Z][a-zA-Z0-9_]{0,31}")
MOVES = {"r": "🪨 Камень", "s": "✂️ Ножницы", "p": "📄 Бумага"}
BEATS = {"r": "s", "s": "p", "p": "r"}
USAGE = (
    "🪨 Камень · ✂️ Ножницы · 📄 Бумага\n\n"
    "Вдвоём — ответь на сообщение соперника командой /кнб.\n"
    "Втроём — напиши /кнб @ник1 @ник2.\n\n"
    "После принятия выберите жест. Проигравшему — мут на 1 минуту, если есть права."
)
WAIT = 60
API_ERRORS = (TelegramAPIError, TimeoutError)


def mention(user):
    if user.username and USERNAME.fullmatch("@" + user.username):
        return "@" + user.username
    name = html.escape(" ".join(user.full_name.split())[:40] or "Игрок")
    return f'<a href="tg://user?id={user.id}">{name}</a>'


def opponents(message, args, bot_name):
    """Resolve replies by ID. Plain @mentions are verified at the button press."""
    if args:
        names = args.split()
        if len(names) not in (1, 2) or not all(USERNAME.fullmatch(n) for n in names):
            raise ValueError(USAGE)
        handles = [name[1:].lower() for name in names]
        if len(set(handles)) != len(handles):
            raise ValueError("Укажи двух разных игроков.")
        if (message.from_user.username or "").lower() in handles or bot_name.lower() in handles:
            raise ValueError("Пригласи других участников, кроме себя и бота.")
        return dict(zip(handles, names))

    target = message.reply_to_message
    if not target or not target.from_user or getattr(target, "forum_topic_created", None):
        raise ValueError(USAGE)
    if target.sender_chat or target.from_user.is_bot or target.from_user.id == message.from_user.id:
        raise ValueError("Ответь на сообщение другого игрока. Боты и анонимные отправители не участвуют.")
    return {target.from_user.id: mention(target.from_user)}


def losing_ids(moves):
    """All different or all equal is a draw. Tied losers play on."""
    signs = set(moves.values())
    if len(signs) != 2:
        return list(moves)
    losing = next(BEATS[s] for s in signs if BEATS[s] in signs)
    return [uid for uid, sign in moves.items() if sign == losing]


async def mute(bot, chat, uid):
    # Never replace an existing restriction. Telegram handles expiry even on restart.
    try:
        me = await bot.get_chat_member(chat, bot.id)
        if not getattr(me, "can_restrict_members", False):
            return "Без мута · у бота нет права ограничивать участников."
        defaults = (await bot.get_chat(chat)).permissions
        if defaults is None or not defaults.can_send_messages:
            return "Без мута · нет обычного доступа к сообщениям."
        member = await bot.get_chat_member(chat, uid)
        if member.status != "member" or member.user.is_bot:
            return "Без мута · администратор, участник с ограничениями или вне группы."
        permissions = defaults.model_copy(
            update={
                key: False
                for key in ChatPermissions.model_fields
                if key.startswith("can_send_") or key == "can_add_web_page_previews"
            }
        )
        ok = await bot.restrict_chat_member(
            chat_id=chat,
            user_id=uid,
            permissions=permissions,
            use_independent_chat_permissions=True,
            until_date=timedelta(seconds=60),
        )
        return "🔇 Мут на 1 минуту во всей группе." if ok else "Telegram не подтвердил мут."
    except API_ERRORS:
        return "Не удалось подтвердить мут в Telegram."


class Match:
    def __init__(self, message, guests):
        self.key = secrets.token_hex(6)
        self.chat = message.chat.id
        self.supergroup = message.chat.type == "supergroup"
        self.host = message.from_user.id
        self.players = {self.host: mention(message.from_user)}
        self.guests = guests
        self.round = 0
        self.active = []
        self.moves = {}
        self.last = ""
        self.first = None
        self.end = ""
        self.loser = None
        self.card = None
        self.timer = None
        self.lock = asyncio.Lock()
        self.revision = 0
        self.shown = 0
        self.published = 0

    def view(self):
        def button(label, action):
            return InlineKeyboardButton(text=label, callback_data=f"knb:{self.key}:{self.round}:{action}")

        heading = "<b>Камень · Ножницы · Бумага</b>"
        if self.end:
            return f"{heading}\n\n{self.last}{self.end}", None
        penalty = (
            "🔇 Проигравшему — мут во всей группе на 1 минуту, если есть права."
            if self.supergroup
            else "Игра без мута в обычной группе."
        )
        if not self.round:
            waiting = " ".join(self.guests.values())
            text = (
                f"{heading}\n\n{self.players[self.host]} приглашает в игру!\n"
                f"✅ В игре · {', '.join(self.players.values())}\n"
                f"⏳ {waiting} — примете вызов?\n\n"
            )
            if len(self.players) + len(self.guests) == 3:
                text += "Если двое проиграли раунд, они играют между собой.\n"
            text += f"{penalty}\n⏱ На ответ — 60 секунд."
            rows = [
                [button("✅ Принять", "yes"), button("❌ Отказаться", "no")],
                [button("Отменить вызов", "cancel")],
            ]
        else:
            lines = [f"{'🔒' if uid in self.moves else '⏳'} {self.players[uid]}" for uid in self.active]
            text = (
                f"{heading} · раунд {self.round}\n\n{self.last}"
                + "\n".join(lines)
                + "\n\nВыбери жест за 60 секунд. Ход тайный, изменить его нельзя.\n"
                + penalty
            )
            rows = [[button(label, action) for action, label in MOVES.items()]]
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    def play(self, uid, action):
        if uid not in self.active or action not in MOVES:
            return "Этот ход доступен только игрокам раунда."
        if uid in self.moves:
            return "Уже выбрано · " + MOVES[self.moves[uid]]
        self.moves[uid] = action
        self.revision += 1
        if len(self.moves) == len(self.active):
            self.last = "\n".join(f"{self.players[i]} — {MOVES[self.moves[i]]}" for i in self.active) + "\n\n"
            losers = losing_ids(self.moves)
            safe = [self.players[i] for i in self.active if i not in losers]
            if len(losers) == 1:
                self.loser = losers[0]
                winners = [name for i, name in self.players.items() if i != self.loser]
                if self.first:
                    self.end = f"🥇 {self.first}\n🥈 {safe[0]}\n🥉 {self.players[self.loser]}"
                else:
                    self.end = f"🏆 Победа · {', '.join(winners)}"
                self.end += f"\nПроигрыш · {self.players[self.loser]}"
            else:
                if safe:
                    self.first = safe[0]
                    self.last += f"🏆 {safe[0]} проходит. Остальные играют за второе место.\n\n"
                else:
                    self.last += "🤝 Ничья. Ещё раунд!\n\n"
                self.active = [i for i in self.active if i in losers]
                self.moves.clear()
                self.round += 1
        return "Ход принят · " + MOVES[action]


class Games:
    def __init__(self):
        self.matches = {}
        self.busy = set()

    def close(self, game):
        if self.matches.pop(game.key, None) is None:
            return
        if game.timer:
            game.timer.cancel()
        for uid in game.players:
            self.busy.discard((game.chat, uid))

    def schedule(self, game):
        if game.timer:
            game.timer.cancel()
        turn = game.shown
        game.timer = asyncio.get_running_loop().call_later(
            WAIT, lambda: asyncio.create_task(self.expire(game, turn))
        )

    async def expire(self, game, turn):
        if game.key not in self.matches or game.end or game.round != turn:
            return
        game.end = "⌛ Время вышло. Игра закрыта без мута."
        game.revision += 1
        await self.refresh(game)

    async def start(self, message, bot):
        target, args = COMMAND.fullmatch(message.text).groups()
        if target and target.lower() != (await bot.me()).username.lower():
            return
        if message.chat.type not in ("group", "supergroup"):
            return await message.reply(USAGE)
        if message.sender_chat or not message.from_user or message.from_user.is_bot:
            return await message.reply("Отправь команду от своего имени.")
        try:
            guests = opponents(message, (args or "").strip(), (await bot.me()).username if args else "")
        except ValueError as exc:
            return await message.reply(str(exc))
        game = Match(message, guests)
        if (game.chat, game.host) in self.busy:
            return await message.reply("Сначала закончи текущую игру или отмени вызов.")
        self.busy.add((game.chat, game.host))
        self.matches[game.key] = game
        text, keyboard = game.view()
        try:
            game.card = await message.reply(text, reply_markup=keyboard, parse_mode="HTML")
            self.schedule(game)
        finally:
            if game.card is None:
                self.close(game)

    def press(self, game, user, action):
        uid = user.id
        if game.round:
            return game.play(uid, action)
        if action == "cancel" and uid == game.host:
            game.end = "Вызов отменён."
        else:
            handle = uid if uid in game.guests else (user.username or "").lower()
            if handle not in game.guests or uid in game.players or action not in ("yes", "no"):
                return "Кнопка доступна только приглашённому игроку."
            if action == "no":
                game.end = f"{mention(user)} отклоняет вызов. Игра отменена."
            else:
                if (game.chat, uid) in self.busy:
                    return "Ты уже участвуешь в другой игре."
                self.busy.add((game.chat, uid))
                game.players[uid] = mention(user)
                del game.guests[handle]
                if not game.guests:
                    game.round = 1
                    game.active = list(game.players)
        game.revision += 1
        return "Игра отменена." if game.end else "Вызов принят!"

    async def callback(self, callback, bot):
        parts = callback.data.split(":")
        game = self.matches.get(parts[1]) if len(parts) == 4 else None
        msg = callback.message
        if (
            not game
            or not game.card
            or not msg
            or msg.chat.id != game.chat
            or msg.message_id != game.card.message_id
            or game.end
        ):
            return await callback.answer("Игра уже закрыта.")
        if str(game.round) != parts[2] or game.shown != game.round:
            return await callback.answer("Раунд сменился. Используй новые кнопки.")
        # No await between checking and committing a move, even with concurrent clicks.
        old = game.revision
        answer = self.press(game, callback.from_user, parts[3])
        changed = game.revision != old
        try:
            await callback.answer(answer)
        except API_ERRORS:
            pass
        if changed:
            await self.refresh(game)

    async def refresh(self, game):
        async with game.lock:
            if game.key not in self.matches or game.published == game.revision:
                return
            revision, turn, final = game.revision, game.round, bool(game.end)
            try:
                if game.loser is not None and game.supergroup:
                    game.end += "\n" + await mute(game.card.bot, game.chat, game.loser)
                text, keyboard = game.view()
                try:
                    await game.card.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
                except TelegramBadRequest as exc:
                    if "message is not modified" not in str(exc).lower():
                        raise
                if not final and turn != game.shown:
                    game.shown = turn
                    self.schedule(game)
                game.published = revision
            except API_ERRORS:
                self.close(game)
                logging.warning("Не удалось обновить сообщение КНБ")
            finally:
                if final:
                    self.close(game)


def register(dp):
    games = Games()
    dp.message.register(games.start, F.text.regexp(COMMAND))
    dp.callback_query.register(games.callback, F.data.startswith("knb:"))
