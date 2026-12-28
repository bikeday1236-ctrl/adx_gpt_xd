import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage
from aiogram.types import Message, Update

from editor import bugshot, duels, knb


def user(uid):
    return NS(id=uid, username=f"player{uid}", is_bot=False)


class RobotTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.games = duels.Games(bugshot.Match)
        self.bot = NS(me=AsyncMock(return_value=user(100)))
        self.chat = NS(id=-123, type="supergroup")
        self.card = NS(chat=self.chat, message_id=7, edit_text=AsyncMock(), bot=self.bot)
        self.msg = NS(
            text="/багшот",
            chat=self.chat,
            from_user=user(1),
            sender_chat=None,
            reply_to_message=NS(from_user=user(2), sender_chat=None),
            reply=AsyncMock(return_value=self.card),
        )
        stub = patch.object(duels, "mute", new_callable=AsyncMock, return_value="Мут на 1 минуту")
        self.mute = stub.start()
        self.addCleanup(stub.stop)

    def tearDown(self):
        for game in list(self.games.matches.values()):
            self.games.close(game)
        self.assertFalse(self.games.busy)

    async def tap(self, uid, action, turn=None):
        game = self.game
        cb = NS(
            from_user=user(uid),
            data=f"bugshot:{game.key}:{game.round if turn is None else turn}:{action}",
            message=self.card,
            answer=AsyncMock(),
        )
        await self.games.callback(cb, self.bot)
        return cb.answer.await_args

    async def start(self):
        await self.games.start(self.msg, self.bot)
        game = self.game = next(iter(self.games.matches.values()))
        self.assertIn("мут во всей группе", self.msg.reply.await_args.args[0])
        await self.tap(2, "yes")
        self.assertIn(game.current, (1, 2))
        self.assertEqual(set(game.items), {1, 2})
        self.assertTrue(all(item in bugshot.ITEMS for item in game.items.values()))
        game.current = 1
        game.items = {1: "scan", 2: "eject"}
        game.pack = [False, False, True, True, False, True]
        return game

    def test_power_packs(self):
        for count in range(2, 5):
            with patch.object(bugshot.secrets, "randbelow", return_value=count - 2):
                pack = bugshot.power_pack()
                self.assertEqual(len(pack), 6)
                self.assertEqual(sum(pack), count)

    async def test_private_scan_and_repeat(self):
        game = await self.start()
        pack = game.pack[:]
        await self.tap(1, "eject")
        await self.tap(2, "scan")
        self.assertEqual(game.round, 1)
        result = await self.tap(1, "scan")
        self.assertTrue(result.kwargs["show_alert"])
        self.assertIn("пустой", result.args[0])
        self.assertNotIn(result.args[0], game.view()[0])
        self.assertEqual(game.current, 1)
        self.assertIsNone(game.items[1])
        self.assertEqual(game.pack, pack)
        self.assertEqual(await self.tap(1, "peek"), result)
        self.assertNotEqual(await self.tap(2, "peek"), result)
        await self.tap(1, "scan")
        self.assertEqual(game.round, 2)
        await self.tap(1, "own")
        self.assertNotEqual(await self.tap(1, "peek"), result)
        self.assertEqual(game.pack, pack[1:])

    async def test_turn_change_duplicate_presses_and_loss(self):
        game = await self.start()
        await asyncio.gather(self.tap(1, "own", 1), self.tap(1, "own", 1))
        self.assertEqual(len(game.pack), 5)
        self.assertEqual(game.current, 1)
        await self.tap(1, "other")
        self.assertEqual(game.current, 2)
        await self.tap(1, "other")
        await self.tap(3, "other")
        self.assertEqual(len(game.pack), 4)
        await asyncio.gather(self.tap(2, "own", 3), self.tap(2, "other", 3))
        self.mute.assert_awaited_once_with(self.bot, self.chat.id, 2)
        self.assertIn("Победа · @player1", game.end)
        self.assertFalse(self.games.matches)
        self.assertIsNone(self.card.edit_text.await_args.kwargs["reply_markup"])

    async def test_eject_and_target(self):
        game = await self.start()
        await self.tap(1, "other")
        await self.tap(2, "eject")
        await self.tap(2, "eject")
        self.assertEqual(game.current, 2)
        self.assertEqual(game.pack, [True, True, False, True])
        self.assertIsNone(game.items[2])
        self.mute.assert_not_called()
        await self.tap(2, "other")
        self.mute.assert_awaited_once_with(self.bot, self.chat.id, 1)

    async def test_reload_does_not_give_new_items(self):
        game = await self.start()
        game.items = {1: "eject", 2: None}
        game.pack = [True, False]
        await self.tap(1, "eject")
        self.assertEqual(len(game.pack), 6)
        self.assertEqual(game.items, {1: None, 2: None})
        self.assertEqual(game.current, 1)
        self.mute.assert_not_called()

    async def test_invites_and_expiry(self):
        self.msg.text = "/багшот @player2 @player3"
        await self.games.start(self.msg, self.bot)
        self.assertFalse(self.games.matches)
        self.msg.text = "/BUGSHOT@player100 @Player2"
        await self.games.start(self.msg, self.bot)
        self.game = next(iter(self.games.matches.values()))
        await self.tap(3, "yes")
        self.assertEqual(self.game.round, 0)
        await self.tap(2, "no")
        self.assertFalse(self.games.matches)
        game = await self.start()
        await self.tap(1, "scan")
        await self.games.expire(game, 1)
        self.assertFalse(game.end)
        await self.games.expire(game, 2)
        self.assertFalse(self.games.matches)
        self.mute.assert_not_called()

    async def test_forum_dispatch_and_shared_busy_state(self):
        dp = Dispatcher()
        duels.register(dp, knb.Match, bugshot.Match)
        async with Bot("123456:mock") as client:

            def message(uid, mid, text):
                return Message.model_validate(
                    dict(
                        message_id=mid,
                        date=1721001111,
                        text=text,
                        chat=dict(id=-123, type="supergroup", is_forum=True),
                        message_thread_id=15,
                        is_topic_message=True,
                        from_user=dict(id=uid, first_name="test", is_bot=False),
                    )
                ).as_(client)

            card = message(123456, 7, "card")
            sent = []

            async def send(bot, method, **kw):
                sent.append(method)
                return True if isinstance(method, AnswerCallbackQuery) else card

            with patch.object(client.session, "make_request", send):
                cmd = message(1, 10, "/багшот").model_copy(update={"reply_to_message": message(2, 9, "hi")})
                await dp.feed_update(client, Update(update_id=1, message=cmd))
                self.assertIsInstance(sent[0], SendMessage)
                self.assertEqual(sent[0].message_thread_id, 15)
                data = sent[0].reply_markup.inline_keyboard[0][0].callback_data
                self.assertTrue(data.startswith("bugshot:"))
                knb_cmd = cmd.model_copy(update={"text": "/кнб"})
                await dp.feed_update(client, Update(update_id=2, message=knb_cmd))
                self.assertIn("закончи", sent[-1].text)
                for mid, uid in [(3, 2), (4, 1)]:
                    update = Update.model_validate(
                        dict(
                            update_id=mid,
                            callback_query=dict(
                                id=str(mid),
                                message=card,
                                from_user=message(uid, mid, "").from_user,
                                chat_instance="t",
                                data=data,
                            ),
                        )
                    )
                    with (
                        patch.object(bugshot.secrets, "choice", side_effect=[1, "scan", "eject"]),
                        patch.object(
                            bugshot, "power_pack", return_value=[True, True, False, False, False, True]
                        ),
                    ):
                        await dp.feed_update(client, update)
                    self.assertIsInstance(sent[-1], EditMessageText)
                    if mid == 3:
                        data = sent[-1].reply_markup.inline_keyboard[0][1].callback_data
                self.assertIn("Победа", sent[-1].text)
                self.mute.assert_awaited_once_with(client, -123, 2)
