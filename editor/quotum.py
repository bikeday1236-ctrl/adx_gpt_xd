"""Quotum chat endpoint and public text-model catalogue. Never send a key to the catalogue."""

import asyncio
import hashlib
import logging
import re
import sqlite3
import time

import aiohttp

URL = "https://api.quotum.org/v1/chat/completions"
CATALOG_URL = "https://api.quotum.org/v1/models?type=text"
LEGACY = "https://uncensoredlabs.dev/v1/chat/completions"
TOOKEN = "https://tooken.club/v1/chat/completions"
DEFAULT = "officina-deepseek-v4-1-flash-1214-uncensored"
FALLBACK = {
    DEFAULT: "DeepSeek V4.1 Flash 1214 Uncensored",
    "officina-qwen4-35b-a3b-uncensored": "Qwen 4 35B A3B Uncensored",
    "officina-inkling-2-mini-uncensored": "Inkling 2 Mini Uncensored",
    "deepseek-v4-flash": "DeepSeek V4 Flash",
    "gemini-4-argon": "Gemini 4 Argon",
    "kimi-k3": "Kimi K3",
    "minimax-m3-1-flash": "MiniMax M3.1 Flash",
    "openai-gpt-6-luna": "GPT-6 Luna",
    "openai-gpt-oss-120b": "GPT OSS 120B",
    "z-ai-glm-5-3": "GLM 5.3",
    "z-ai-glm-5-3-flash": "GLM 5.3 Flash",
}
ALIASES = {
    "deepseek/deepseek-v4.1-flash-1214-uncensored": DEFAULT,
    "qwen4-35b-a3b-abliterated": "officina-qwen4-35b-a3b-uncensored",
    "glm-5.3": "z-ai-glm-5-3",
    "glm-5.3-flash": "z-ai-glm-5-3-flash",
    "gpt-6-luna": "openai-gpt-6-luna",
}


def endpoint(url):
    url = url.strip().rstrip("/")
    if url == "https://api.quotum.org":
        return URL
    return url + "/chat/completions" if url.endswith("/v1") else url


def configure(env):
    """Keep each credential on its own service, even with stale URL overrides."""
    base = endpoint(env.get("API_URL") or LEGACY)
    keys = {}
    for name, value in env.items():
        match = re.fullmatch(r"UNCENSOREDLABS_KEY_([1-9]\d*)", name)
        if match and value.strip():
            keys[int(match[1])] = value.strip()
    routes = {}
    for number, key in sorted(keys.items()):
        if key in routes:
            continue
        url = endpoint(env.get(f"API_URL_{number}") or base)
        if key.startswith(("qk_", "qf_", "qpayg_")):
            url = URL
        elif key.startswith("tc_live_"):
            url = TOOKEN
        routes[key] = (url, number)
    use_quotum = any(url == URL for url, _ in routes.values()) if routes else base == URL
    default = (env.get("MODEL") or "").strip() or (DEFAULT if use_quotum else "qwen4-35b-a3b-abliterated")
    if use_quotum:
        default = ALIASES.get(default, default)
    providers = []
    for key, (url, number) in routes.items():
        if use_quotum and url != URL:
            continue
        model = default if use_quotum else (env.get(f"MODEL_{number}") or default).strip()
        providers.append((key, url, model))
    image_key = next((k for k in routes if k.startswith("tc_live_")), None)
    return use_quotum, default, providers, image_key


def parse_models(rows):
    models = {}
    if not isinstance(rows, list):
        return models
    for row in rows:
        if not isinstance(row, dict) or row.get("available", True) in (False, "false"):
            continue
        if row.get("type", row.get("model_type")) not in (None, "text", "chat"):
            continue
        key = row.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:+-]{0,199}", key):
            continue
        spec = row.get("model_spec")
        title = (
            row.get("display_name")
            or row.get("name")
            or (spec.get("name") if isinstance(spec, dict) else None)
        )
        if not isinstance(title, str) or not title.strip():
            title = FALLBACK.get(key, key)
        models[key] = " ".join(title.split())[:100]
    return dict(sorted(models.items(), key=lambda kv: (not kv[0].startswith("officina-"), kv[1].casefold())))


def button_id(key):
    return "q-" + hashlib.blake2s(key.encode(), digest_size=12).hexdigest()


class Catalog:
    def __init__(self, db):
        self.lock = asyncio.Lock()
        self.expires = 0
        self.stale = True
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS quotum_models(id TEXT PRIMARY KEY, label TEXT NOT NULL)")
        self.models = dict(db.execute("SELECT id,label FROM quotum_models ORDER BY rowid")) or FALLBACK.copy()

    async def refresh(self, db):
        async with self.lock:
            if time.monotonic() < self.expires:
                return
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as session:
                    async with session.get(CATALOG_URL) as resp:
                        resp.raise_for_status()
                        data = await resp.json(content_type=None)
                models = parse_models(data.get("data") if isinstance(data, dict) else data)
                if not models:
                    raise ValueError("empty model list")
                with db:
                    db.execute("DELETE FROM quotum_models")
                    db.executemany("INSERT INTO quotum_models VALUES (?,?)", models.items())
            except (aiohttp.ClientError, TimeoutError, ValueError, sqlite3.Error) as exc:
                logging.warning("Quotum catalog unavailable (%s), using cached models", type(exc).__name__)
                self.expires = time.monotonic() + 60
                self.stale = True
                return
            self.models.clear()
            self.models.update(models)
            self.expires = time.monotonic() + 1800
            self.stale = False
