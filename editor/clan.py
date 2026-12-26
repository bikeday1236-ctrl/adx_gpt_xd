"""One persistent B1ZE scoreboard per Telegram group."""

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

import aiohttp
from aiogram.exceptions import TelegramBadRequest

ROOT = "https://ps99.biggamesapi.io"
MSK = timezone(timedelta(hours=3))
IDLE = "Пока что КБ нету. Проверяю каждые 30 минут."
log = logging.getLogger(__name__)


async def game(session, path):
    async with session.get(ROOT + path) as response:
        response.raise_for_status()
        body = await response.json(content_type=None)
        if body.get("status") != "ok":
            raise ValueError("PS99 API")
        return body["data"]


async def usernames(session, ids):
    async with session.post(
        "https://users.roblox.com/v1/users", json={"userIds": list(map(int, ids)), "excludeBannedUsers": False}
    ) as response:
        response.raise_for_status()
        return {str(row["id"]): row["name"] for row in (await response.json())["data"]}


def scores(clan, battle, detail, players):
    if clan["Name"].upper() != "B1ZE":
        raise ValueError("Wrong clan")
    ids = {str(int(row["UserID"])) for row in clan["Members"]}
    if clan.get("Owner"):
        ids.add(str(int(clan["Owner"])))
    if not ids:
        raise ValueError("Missing roster")
    board = next((r for r in detail.get("topClans", []) if r["name"].upper() == "B1ZE"), {})
    entry = (clan.get("Battles") or {}).get(battle, {})
    rows = entry.get("PointContributions", entry.get("PointsContributions"))
    if rows is None:
        rows = (clan.get("Contribution") or {}).get(battle)
    if rows is None:
        rows = (clan.get("Contribution") or {}).get("Battle")
    if rows is None:
        rows = [
            {"UserID": p["UserID"], "Points": p["ActiveBattlePoints"]}
            for p in players
            if p.get("Clan", {}).get("Name") == "B1ZE"
        ]
        if not ids.issubset({str(p["UserID"]) for p in rows}):
            raise ValueError("Missing battle contributions")
    points = dict.fromkeys(ids, 0)
    for row in rows:
        uid = str(row["UserID"])
        if uid in points:
            points[uid] = int(row["Points"])
    total = entry.get("Points", board.get("points", sum(points.values())))
    place = entry.get("Place") or board.get("reportedPlace") or board.get("rank") or "—"
    return dict(
        battle=battle,
        title=detail.get("meta", {}).get("title") or battle,
        points=points,
        total=int(total),
        place=place,
        capacity=clan.get("MemberCapacity") or 50,
    )


async def fetch():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as session:
        try:
            info = await game(session, "/v1/clans/players")
            battle = info["activeBattleConfigName"]
        except (aiohttp.ClientError, TimeoutError, KeyError, ValueError):
            active = await game(session, "/api/activeClanBattle")
            if active is None:
                return None
            battle = active["configName"]
            info = {}
        if battle in (None, ""):
            return None
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,64}", battle):
            raise ValueError("Invalid battle")
        try:
            detail = await game(session, "/v1/clans/battles/" + battle)
        except (aiohttp.ClientError, TimeoutError, ValueError):
            detail = {}
        meta = detail.get("meta", {})
        now = time.time()
        if (
            meta.get("state") in ("past", "upcoming")
            or (meta.get("finishTime") or float("inf")) <= now
            or (meta.get("startTime") or 0) > now
        ):
            return None
        clan = await game(session, "/api/clan/B1ZE")
        data = scores(clan, battle, detail, info.get("players", []))
        try:
            data["names"] = await usernames(session, data["points"])
        except (aiohttp.ClientError, TimeoutError, ValueError, KeyError):
            data["names"] = {}
        return data


def number(n):
    return f"{n:,}".replace(",", "\u00a0")


def report(data, old, now):
    if data is None:
        return IDLE
    points = data["points"]
    previous = old.get("points", {}) if old.get("battle") == data["battle"] else {}
    names = data["names"]
    lines = [
        f"🔴 LIVE: {data['title'][:90]} | B1ZE",
        f"📅 {now.astimezone(MSK):%d.%m.%Y %H:%M} МСК",
        f"👥 Members: {len(points)}/{data['capacity']}",
        f"💎 Total points: {number(data['total'])}",
        f"🏆 Place: {data['place']}",
        "",
        f"📊 TOP {len(points)}:",
    ]
    for rank, uid in enumerate(sorted(points, key=lambda k: (-points[k], k)), 1):
        prefix = ["🥇", "🥈", "🥉"][rank - 1] if rank <= 3 else f"{rank}."
        diff = points[uid] - previous.get(uid, points[uid])
        gain = f" (+{number(diff)})" if diff > 0 else ""
        lines.append(f"{prefix} {names.get(uid) or 'ID' + uid} - {number(points[uid])}⭐{gain}")
    text = "\n".join(lines)
    if len(text) > 4096:
        text = text.replace("\u00a0", "")
    return text


class ClanTracker:
    def __init__(self, db):
        self.db = db
        db.execute(
            "CREATE TABLE IF NOT EXISTS clan_live(chat INTEGER PRIMARY KEY, topic INTEGER, msg INTEGER, snapshot TEXT)"
        )
        self.lock = asyncio.Lock()
        self.last = 0
        self.cached = None

    def get(self, chat):
        return self.db.execute("SELECT topic,msg,snapshot FROM clan_live WHERE chat=?", (chat,)).fetchone()

    async def check(self, bot, chat, topic=None, off=False):
        async with self.lock:
            row = self.get(chat)
            if off:
                self.db.execute("DELETE FROM clan_live WHERE chat=?", (chat,))
                self.db.commit()
                return
            if not row:
                if not topic:
                    return
                self.db.execute("INSERT INTO clan_live VALUES(?,?,NULL,'{}')", (chat, topic))
                self.db.commit()
                row = self.get(chat)
            thread, msg, raw = row
            old = json.loads(raw)
            if not self.last or time.monotonic() - self.last >= 30:
                self.cached = await fetch()
                self.last = time.monotonic()
            data = self.cached
            if data:
                data = {
                    **data,
                    "names": {k: data["names"].get(k) or old.get("names", {}).get(k) for k in data["points"]},
                }
            if msg and data and old.get("checked") == self.last and old.get("battle") == data["battle"]:
                return
            text = report(data, old, datetime.now(MSK))
            if msg:
                try:
                    await bot.edit_message_text(text, chat_id=chat, message_id=msg)
                except TelegramBadRequest as exc:
                    if "message to edit not found" in exc.message.lower():
                        msg = None
                    elif "message is not modified" not in exc.message.lower():
                        raise
            if not msg:
                msg = (await bot.send_message(chat, text, message_thread_id=thread)).message_id
            snapshot = {**data, "checked": self.last} if data else {}
            self.db.execute(
                "UPDATE clan_live SET msg=?,snapshot=? WHERE chat=?", (msg, json.dumps(snapshot), chat)
            )
            self.db.commit()

    async def run(self, bot):
        while True:
            for (chat,) in self.db.execute("SELECT chat FROM clan_live").fetchall():
                try:
                    await self.check(bot, chat)
                except Exception as exc:
                    log.warning("B1ZE check failed (%s)", type(exc).__name__)
            await asyncio.sleep(1800)
