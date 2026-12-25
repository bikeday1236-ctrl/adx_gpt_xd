"""Stream a single Telegram Desktop group export into the bot's local SQLite database."""

import asyncio
import re
import shutil
import time
from collections import Counter
from itertools import islice
from pathlib import Path

import ijson


class ImportIssue(Exception):
    pass


def check_export(source, chat, supergroup):
    # Validate the entire file before storing anything. Root fields may follow the array.
    meta = {}
    topics = set()
    total = 0
    for key, event, value in ijson.parse(source):
        if key in ("id", "type") and event in ("string", "number"):
            meta[key] = value
        elif key == "messages" and event == "start_array":
            meta["messages"] = True
        elif key == "messages.item" and event == "start_map":
            total += 1
            mid = action = None
        elif key == "messages.item.id":
            mid = value
        elif key == "messages.item.action":
            action = value
        elif (
            key == "messages.item"
            and event == "end_map"
            and action in ("topic_created", "topic_create", "create_topic")
        ):
            topics.add(mid)
    types = ("private_supergroup", "public_supergroup") if supergroup else ("private_group",)
    expected = -chat - (10**12 if supergroup else 0)
    if not meta.get("messages") or meta.get("type") not in types:
        raise ImportIssue("Нужен JSON-экспорт одной группы из Telegram Desktop.")
    if meta.get("id") not in (expected, chat) or expected <= 0:
        raise ImportIssue("Файл относится к другой группе. Импорт отменён.")
    if not total:
        raise ImportIssue("В экспорте нет сообщений.")
    source.seek(0)
    return total, topics


def content(row):
    text = row.get("text", "")
    if isinstance(text, list):
        text = "".join(piece if isinstance(piece, str) else piece.get("text", "") for piece in text)
    media = "фото" if row.get("photo") else row.get("media_type") or ("файл" if row.get("file") else "")
    return ((f"[{media}] " if media else "") + text).strip()


def save_batch(db, chat, rows, topics, forum, bot_id, stats_days):
    counts = Counter()
    now = time.time()
    forgotten = dict(db.execute("SELECT uid,until_ts FROM forgotten WHERE chat=?", (chat,)))
    with db:
        for row in rows:
            uid = re.fullmatch(r"user([0-9]{1,16})", str(row.get("from_id", "")))
            if row.get("type") != "message" or not uid:
                continue
            uid = int(uid[1])
            ts = int(row.get("date_unixtime") or 0)
            mid = row["id"]
            if uid == bot_id or not 0 < mid < 2**53 or not forgotten.get(uid, 0) < ts <= now + 60:
                continue
            parent = row.get("reply_to_message_id")
            topic = row.get("topic_id") or row.get("message_thread_id") or row.get("reply_to_top_id") or 0
            if not topic and parent:
                if parent in topics:
                    topic = parent
                elif forum or topics:
                    origin = db.execute(
                        "SELECT topic FROM log WHERE chat=? AND msg_id=?", (chat, parent)
                    ).fetchone()
                    if not origin:
                        counts["unknown"] += 1
                        continue
                    topic = origin[0]
            if forum and topic == 1:
                topic = 0
            text = content(row)
            if not text:
                continue
            name = " ".join((row.get("from") or "Участник").split())[:100]
            if db.execute("SELECT 1 FROM log WHERE chat=? AND msg_id=?", (chat, mid)).fetchone():
                counts["duplicates"] += 1
            else:
                db.execute(
                    "INSERT INTO log(chat,ts,uid,name,text,msg_id,topic,parent,edited) VALUES(?,?,?,?,?,?,?,?,?)",
                    (chat, ts, uid, name, text, mid, topic, parent, int(bool(row.get("edited_unixtime")))),
                )
                counts["added"] += 1
            if ts >= now - stats_days * 86400:
                db.execute(
                    "INSERT INTO stats(chat,ts,uid,name,msg_id,topic) SELECT ?,?,?,?,?,? "
                    "WHERE NOT EXISTS (SELECT 1 FROM stats WHERE chat=? AND msg_id=?)",
                    (chat, ts, uid, name, mid, topic, chat, mid),
                )
    return counts


async def import_group(db, chat, supergroup, forum, bot_id, stats_days, job, path=Path("result.json")):
    if not path.is_file() or path.is_symlink():
        raise ImportIssue("Загрузи result.json одной группы в папку бота рядом с bot.py на сервере.")
    job.status = "Проверяю архив Telegram"
    counts = Counter()
    with path.open("rb") as source:
        total, topics = await asyncio.to_thread(check_export, source, chat, supergroup)
        rows = ijson.items(source, "messages.item")
        folder = Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve().parent
        while True:
            batch = await asyncio.to_thread(lambda: list(islice(rows, 500)))
            if not batch:
                break
            if not db.execute("SELECT 1 FROM full_history WHERE chat=?", (chat,)).fetchone():
                raise ImportIssue("Для хранения архива нужен режим /history all.")
            if shutil.disk_usage(folder).free < 256 * 1024**2:
                raise ImportIssue("Мало места на диске. Освободи место и повтори импорт.")
            counts.update(save_batch(db, chat, batch, topics, forum, bot_id, stats_days))
            counts["read"] += len(batch)
            job.status = f"Импорт · {counts['read']} из {total} · добавлено {counts['added']}"
            await asyncio.sleep(0)
    return counts
