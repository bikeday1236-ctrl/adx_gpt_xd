"""A two-robot duel with a shared, hidden power pack."""

import re
import secrets

from .duels import Alert, Duel

ITEMS = {"scan": "🔍 Сканер", "eject": "🧲 Экстрактор"}


def power_pack():
    count = 2 + secrets.randbelow(3)
    pack = [True] * count + [False] * (6 - count)
    secrets.SystemRandom().shuffle(pack)
    return pack


class Match(Duel):
    prefix = "bugshot"
    command = re.compile(r"^/(?:багшот|bugshot)(?:@(\w+))?(?:\s+(.*))?$", re.I | re.S)
    heading = "<b>🤖 Багшот · дуэль роботов</b>"
    instructions = (
        "В блоке 6 скрытых зарядов. ⚡ отключает робота сразу. "
        "Пустой на своём роботе даёт ещё ход, на чужом передаёт ход сопернику.\n"
        "Каждому достанется один предмет. Первый игрок выбирается случайно.\n\n"
    )
    usage = (
        "🤖 Багшот · игра вдвоём\n\nОтветь на сообщение соперника командой /багшот "
        "или напиши /багшот @ник в группе.\n\n"
        + instructions
        + "🔇 Проигравшему — мут во всей группе на минуту, если есть права."
    )

    def begin(self):
        self.current = secrets.choice(list(self.players))
        self.items = {uid: secrets.choice(tuple(ITEMS)) for uid in self.players}
        self.pack = power_pack()
        self.scanned = False

    def board(self, penalty):
        live = sum(self.pack)
        empty = len(self.pack) - live
        text = (
            f"{self.heading}\n\n{self.last}"
            f"🔋 В блоке {len(self.pack)}/6 · порядок скрыт\n"
            f"⚡ Перегрузка × {live}   ·   ○ Пустые × {empty}\n\n"
        )
        for uid, name in self.players.items():
            item = ITEMS.get(self.items[uid], "без предмета")
            text += f"{'▶️' if uid == self.current else '▫️'} {name}  ·  {item}\n"
        text += (
            f"\nХодит <b>{self.players[self.current]}</b> · 60 сек.\n"
            "⚡ Робот отключится.\n"
            "○ Свой робот — ещё ход. Чужой — смена хода.\n"
        )
        rows = [[self.button("🤖 Свой робот", "own"), self.button("🎯 Соперник", "other")]]
        item = self.items[self.current]
        if item == "scan":
            rows.append([self.button("🔍 Узнать заряд тайно", "scan")])
        elif item == "eject":
            rows.append([self.button("🧲 Убрать следующий заряд", "eject")])
        elif self.scanned:
            rows.append([self.button("🔍 Повторить показ", "peek")])
        if item:
            text += "Предмет одноразовый, ход сохраняется.\n"
        return text + "\n" + penalty, rows

    def scan_result(self):
        return Alert("Следующий заряд — " + ("⚡ перегрузка." if self.pack[0] else "○ пустой."))

    def play(self, uid, action):
        if uid != self.current:
            return "Сейчас ход другого игрока."
        if action == "peek" and self.scanned:
            return self.scan_result()
        if action not in ("own", "other") and (action not in ITEMS or self.items[uid] != action):
            return "Это действие недоступно."

        actor = self.players[uid]
        # Advance the button version on every action, even if the same player goes again.
        self.round += 1
        self.revision += 1
        if action in ITEMS:
            self.items[uid] = None
        if action == "scan":
            self.scanned = True
            self.last = f"🔍 {actor} проверил заряд. Результат скрыт.\n\n"
            return self.scan_result()

        self.scanned = False
        live = self.pack.pop(0)
        if action == "eject":
            kind = "⚡ перегрузка" if live else "○ пустой"
            self.last = f"🧲 {actor} извлёк заряд · {kind}."
            if not any(self.pack):
                self.pack = power_pack()
                self.last += "\n🔋 Перегрузок не осталось. Загружен новый блок."
            self.last += "\n\n"
            return "Заряд извлечён. Ход остаётся у тебя."

        rival = next(player for player in self.players if player != uid)
        target = uid if action == "own" else rival
        self.last = f"{actor} → 🤖 {self.players[target]}\n"
        if live:
            self.loser = target
            winner = rival if target == uid else uid
            self.last += "⚡ Перегрузка! Робот отключён.\n\n"
            self.end = f"🏆 Победа · {self.players[winner]}\nПроигрыш · {self.players[target]}"
            return "⚡ Перегрузка! Дуэль завершена."
        self.current = target
        result = "○ Пусто. " + ("Ещё один ход!" if target == uid else "Ход переходит сопернику.")
        self.last += result + "\n\n"
        return result
