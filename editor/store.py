"""SQLite. Восстанавливаются ссылки Telegram, история правок и выбранный режим."""

import json
import sqlite3
import time
from types import SimpleNamespace

FIELDS = ("file_id", "file_unique_id", "file_name", "mime_type", "file_size", "width", "height", "duration")


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=5)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS projects(chat INTEGER,uid INTEGER,topic INTEGER,updated REAL,body TEXT,PRIMARY KEY(chat,uid,topic))"
        )

    def save(self, key, p):
        items = [(kind, {k: getattr(f, k, None) for k in FIELDS}) for kind, f in p["items"]]
        body = json.dumps(
            dict(items=items, plans=p["plans"][-8:], redo=p.get("redo", [])[-8:], mode=p.get("mode", "NORMAL")),
            ensure_ascii=False,
            allow_nan=False,
        )
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO projects VALUES(?,?,?,?,?)", (*key, time.time(), body))

    def load(self, key):
        row = self.db.execute("SELECT body FROM projects WHERE chat=? AND uid=? AND topic=?", key).fetchone()
        if row:
            data = json.loads(row[0])
            data["items"] = [(kind, SimpleNamespace(**f)) for kind, f in data["items"]]
            return data

    def clear(self, key):
        with self.db:
            self.db.execute("DELETE FROM projects WHERE chat=? AND uid=? AND topic=?", key)

    def forget(self, key):
        with self.db:
            self.db.execute("DELETE FROM projects WHERE chat=? AND uid=?", key[:2])


def commit(p, plan):
    if not p["plans"] or p["plans"][-1] != plan:
        p["plans"].append(plan)
        del p["plans"][:-8]
        p["redo"] = []


def step(p, redo=False):
    a, b = ("redo", "plans") if redo else ("plans", "redo")
    if len(p[a]) <= (0 if redo else 1):
        return False
    p[b].append(p[a].pop())
    p["mode"] = p["plans"][-1].get("mode", "NORMAL")
    return True
