"""Group rock-paper-scissors."""

import re

from .duels import Duel

COMMAND = re.compile(r"^/(?:кнб|knb)(?:@(\w+))?(?:\s+(.*))?$", re.I | re.S)
MOVES = {"r": "🪨 Камень", "s": "✂️ Ножницы", "p": "📄 Бумага"}
BEATS = {"r": "s", "s": "p", "p": "r"}
USAGE = (
    "🪨 Камень · ✂️ Ножницы · 📄 Бумага\n\n"
    "Вдвоём — ответь на сообщение соперника командой /кнб.\n"
    "Втроём — напиши /кнб @ник1 @ник2.\n\n"
    "После принятия выберите жест. Проигравшему — мут на 1 минуту, если есть права."
)


def losing_ids(moves):
    """All different or all equal is a draw. Tied losers play on."""
    signs = set(moves.values())
    if len(signs) != 2:
        return list(moves)
    losing = next(BEATS[s] for s in signs if BEATS[s] in signs)
    return [uid for uid, sign in moves.items() if sign == losing]


class Match(Duel):
    command = COMMAND
    usage = USAGE
    prefix = "knb"
    heading = "<b>Камень · Ножницы · Бумага</b>"
    max_guests = 2

    @property
    def instructions(self):
        if len(self.players) + len(self.guests) == 3:
            return "Если двое проиграли раунд, они играют между собой.\n"
        return ""

    def begin(self):
        self.active = list(self.players)
        self.moves = {}
        self.first = None

    def board(self, penalty):
        lines = [f"{'🔒' if uid in self.moves else '⏳'} {self.players[uid]}" for uid in self.active]
        text = (
            f"{self.heading} · раунд {self.round}\n\n{self.last}"
            + "\n".join(lines)
            + "\n\nВыбери жест за 60 секунд. Ход тайный, изменить его нельзя.\n"
            + penalty
        )
        rows = [[self.button(label, action) for action, label in MOVES.items()]]
        return text, rows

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
