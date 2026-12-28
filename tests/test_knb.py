import asyncio
import itertools
import unittest
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import ChatPermissions, Message, Update

from editor import duels, knb


def person(uid, name=None):
    return NS(id=uid, username=name or f"player{uid}", full_name="<Anon>", is_bot=False)


class GameTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.games = duels.Games(knb.Match)
        self.chat = NS(id=-123, type="supergroup")
        self.bot = NS(
            id=100,
            me=AsyncMock(return_value=person(100, "thebot")),
            get_chat_member=AsyncMock(
                side_effect=lambda chat, uid: NS(
                    status="member", user=person(uid), can_restrict_members=uid == 100
                )
            ),
            get_chat=AsyncMock(
                return_value=NS(
                    permissions=ChatPermissions(
                        can_send_messages=True, can_send_photos=True, can_invite_users=True
                    )
                )
            ),
            restrict_chat_member=AsyncMock(return_value=True),
        )
        self.card = NS(message_id=80, chat=self.chat, edit_text=AsyncMock(), bot=self.bot)
        self.msg = NS(
            chat=self.chat,
            text="/кнб",
            sender_chat=None,
            from_user=person(1),
            reply_to_message=NS(from_user=person(2), sender_chat=None),
            reply=AsyncMock(return_value=self.card),
        )

    def tearDown(self):
        for game in list(self.games.matches.values()):
            self.games.close(game)
        self.assertFalse(self.games.busy)

    async def start(self, text="/кнб"):
        self.msg.text = text
        await self.games.start(self.msg, self.bot)
        self.game = next(iter(self.games.matches.values()))

    async def tap(self, uid, action, turn=None, card=None):
        data = f"knb:{self.game.key}:{self.game.round if turn is None else turn}:{action}"
        cb = NS(data=data, from_user=person(uid), message=card or self.card, answer=AsyncMock())
        await self.games.callback(cb, self.bot)
        return cb.answer.await_args.args[0]

    def test_every_combination(self):
        for size in (2, 3):
            for signs in itertools.product("rsp", repeat=size):
                losers = knb.losing_ids(dict(enumerate(signs)))
                if len(set(signs)) != 2:
                    self.assertEqual(len(losers), size)
                    continue
                expected = {frozenset("rs"): "s", frozenset("sp"): "p", frozenset("pr"): "r"}[
                    frozenset(signs)
                ]
                self.assertEqual(losers, [i for i, s in enumerate(signs) if s == expected])

    async def test_reply_private_lock_and_single_mute(self):
        await self.start()
        self.assertIn("@player2", self.msg.reply.await_args.args[0])
        await self.tap(4, "yes")
        await self.tap(2, "yes", card=NS(chat=self.chat, message_id=99))
        self.assertEqual(self.game.round, 0)
        await self.tap(2, "yes")
        await self.tap(1, "r")
        self.assertNotIn("🪨", self.card.edit_text.await_args.args[0])
        await self.tap(1, "p")
        await self.tap(4, "p")
        self.assertEqual(self.game.moves, {1: "r"})
        await asyncio.gather(self.tap(2, "s"), self.tap(2, "p"))
        self.assertFalse(self.games.matches)
        self.bot.restrict_chat_member.assert_awaited_once()
        args = self.bot.restrict_chat_member.await_args.kwargs
        self.assertEqual(args["user_id"], 2)
        self.assertEqual(args["until_date"], timedelta(seconds=60))
        self.assertTrue(args["permissions"].can_invite_users)
        self.assertFalse(args["permissions"].can_send_messages)
        self.assertFalse(args["permissions"].can_send_photos)
        self.assertIsNone(self.card.edit_text.await_args.kwargs["reply_markup"])

    async def test_three_tie_and_playoff(self):
        await self.start("/КНБ@thebot @Player2 @player3")
        await self.tap(2, "yes")
        await self.tap(2, "yes")
        self.assertEqual(self.game.round, 0)
        await self.tap(3, "yes")
        for uid, action in enumerate("rsp", 1):
            await self.tap(uid, action)
        self.assertEqual(self.game.round, 2)
        await self.tap(2, "p", turn=1)
        self.assertEqual(self.game.moves, {})
        for uid, action in enumerate("rss", 1):
            await self.tap(uid, action)
        self.assertEqual(self.game.active, [2, 3])
        self.bot.restrict_chat_member.assert_not_called()
        await self.tap(1, "p")
        await self.tap(2, "r")
        await self.tap(3, "p")
        self.assertEqual(self.bot.restrict_chat_member.await_args.kwargs["user_id"], 2)
        self.assertIn("🥇 @player1", self.card.edit_text.await_args.args[0])

    async def test_cancel_decline_expiry(self):
        for uid, action in [(1, "cancel"), (2, "no")]:
            await self.start()
            await self.tap(uid, action)
            self.assertFalse(self.games.matches)
        await self.start()
        await self.tap(2, "yes")
        await self.games.expire(self.game, 0)
        await self.tap(1, "s")
        await self.games.expire(self.game, 1)
        self.assertFalse(self.games.matches)
        self.bot.restrict_chat_member.assert_not_called()

    async def test_no_mute_for_admin_or_existing_restriction(self):
        for status in ("restricted", "left", "administrator", "creator"):
            self.bot.get_chat_member.side_effect = lambda chat, uid: NS(
                status=status, can_restrict_members=True
            )
            await self.start()
            await self.tap(2, "yes")
            await self.tap(1, "r")
            await self.tap(2, "p")
        self.bot.get_chat_member.side_effect = lambda chat, uid: NS(can_restrict_members=False)
        self.assertIn("нет права", await duels.mute(self.bot, 1, 2))
        self.bot.restrict_chat_member.assert_not_called()

    async def test_invalid_invites(self):
        self.msg.reply_to_message.forum_topic_created = NS(name="Games")
        await self.games.start(self.msg, self.bot)
        self.assertFalse(self.games.matches)
        self.assertEqual(self.msg.reply.await_args.args[0], knb.USAGE)
        for text in [
            "/кнб @player1",
            "/кнб @player2 @PLAYER2",
            "/кнб @thebot",
            "/кнб @a @b @c",
            "/кнб@other @player2",
        ]:
            self.msg.text = text
            await self.games.start(self.msg, self.bot)
            self.assertFalse(self.games.matches)

    async def test_two_winners_in_basic_group(self):
        self.chat.type = "group"
        await self.start("/knb @player2 @player3")
        await asyncio.gather(self.tap(2, "yes"), self.tap(3, "yes"))
        await asyncio.gather(self.tap(1, "s"), self.tap(2, "r"), self.tap(3, "r"))
        self.assertFalse(self.games.matches)
        self.assertIn("Победа · @player2, @player3", self.card.edit_text.await_args.args[0])
        self.bot.get_chat_member.assert_not_called()
        self.bot.restrict_chat_member.assert_not_called()

    async def test_aiogram_forum(self):
        dp = Dispatcher()
        duels.register(dp, knb.Match)
        async with Bot("123456:mock") as client:

            def msg(uid, text, mid):
                return Message.model_validate(
                    dict(
                        message_id=mid,
                        date=1721001111,
                        chat=dict(id=-123, type="supergroup", is_forum=True),
                        message_thread_id=15,
                        is_topic_message=True,
                        from_user=dict(id=uid, first_name="test", is_bot=False),
                        text=text,
                    )
                )

            card = msg(123456, "game", 80).as_(client)
            sent = []

            async def send(bot, method, **kw):
                sent.append(method)
                return True if isinstance(method, AnswerCallbackQuery) else card

            with patch.object(client.session, "make_request", send):
                cmd = msg(1, "/кнб", 10).model_copy(update={"reply_to_message": msg(2, "hello", 8)})
                await dp.feed_update(client, Update(update_id=1, message=cmd))
                self.assertIsInstance(sent[0], SendMessage)
                self.assertEqual(sent[0].message_thread_id, 15)
                self.assertIn("tg://user?id=2", sent[0].text)
                data = sent[0].reply_markup.inline_keyboard[0][1].callback_data
                update = Update.model_validate(
                    dict(
                        update_id=2,
                        callback_query=dict(
                            id="a",
                            message=card,
                            from_user=msg(2, "", 8).from_user,
                            chat_instance="t",
                            data=data,
                        ),
                    )
                )
                await dp.feed_update(client, update)
                self.assertIsInstance(sent[-1], EditMessageText)
                self.assertIn("отклоняет", sent[-1].text)
