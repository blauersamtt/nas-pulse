# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Verlauf (SQLite), Ereignis-/Audit-Log und Alarme mit Benachrichtigung (ntfy, Gotify, Discord)."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import threading
import time

import httpx

from .config import S

log = logging.getLogger("naspulse")


class Store:
    def __init__(self, path) -> None:
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=NORMAL;
                CREATE TABLE IF NOT EXISTS metrics(ts INTEGER NOT NULL, key TEXT NOT NULL, value REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS ix_metrics ON metrics(key, ts);
                CREATE INDEX IF NOT EXISTS ix_metrics_ts ON metrics(ts);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
                    level TEXT NOT NULL, category TEXT NOT NULL, message TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS ix_events_ts ON events(ts);
            """)
        self._last_prune = 0.0

    def write_metrics(self, values: dict[str, float]) -> None:
        ts = int(time.time())
        rows = [(ts, k, float(v)) for k, v in values.items() if v is not None]
        with self.lock:
            self.db.executemany("INSERT INTO metrics VALUES (?,?,?)", rows)
            self.db.commit()
            if time.time() - self._last_prune > 3600:
                self._last_prune = time.time()
                self.db.execute("DELETE FROM metrics WHERE ts < ?", (ts - S.history_days * 86400,))
                self.db.execute("DELETE FROM events WHERE ts < ?", (ts - 90 * 86400,))
                self.db.commit()

    def history(self, keys: list[str], seconds: int, points: int = 240) -> dict:
        since = int(time.time()) - seconds
        bucket = max(S.history_every, seconds // points)
        out = {}
        with self.lock:
            for k in keys[:30]:
                cur = self.db.execute(
                    "SELECT (ts/?)*? AS b, AVG(value), MAX(value) FROM metrics WHERE key=? AND ts>=? GROUP BY b ORDER BY b",
                    (bucket, bucket, k, since))
                out[k] = [[r[0], round(r[1], 2), round(r[2], 2)] for r in cur.fetchall()]
        return {"bucket": bucket, "series": out}

    def keys(self, prefix: str) -> list[str]:
        with self.lock:
            return [r[0] for r in self.db.execute("SELECT DISTINCT key FROM metrics WHERE key LIKE ? AND ts > ?",
                                                   (prefix + "%", int(time.time()) - 86400))]

    def top(self, seconds: int) -> list[dict]:
        """Durchschnittliche CPU + geschätzte Energie je Verbraucher im Zeitraum."""
        since = int(time.time()) - seconds
        with self.lock:
            rows = self.db.execute(
                "SELECT key, SUM(value), COUNT(*), MAX(value) FROM metrics WHERE ts>=? AND (key LIKE 'g_cpu:%' OR key LIKE 'g_w:%') GROUP BY key",
                (since,)).fetchall()
        n_samples = max(1, seconds // S.history_every)
        res: dict = {}
        for key, s, cnt, mx in rows:
            kind, name = key.split(":", 1)
            r = res.setdefault(name, {"name": name, "cpu_avg": 0.0, "cpu_max": 0.0, "wh": 0.0})
            if kind == "g_cpu":
                r["cpu_avg"] = round(s / n_samples, 2)  # nicht erfasste Zeitpunkte = 0 %
                r["cpu_max"] = round(mx, 1)
            else:
                r["wh"] = round(s * S.history_every / 3600, 1)
        return sorted(res.values(), key=lambda r: -(r["wh"] or r["cpu_avg"]))[:25]

    def add_event(self, level: str, category: str, message: str) -> dict:
        ts = time.time()
        with self.lock:
            cur = self.db.execute("INSERT INTO events(ts,level,category,message) VALUES (?,?,?,?)", (ts, level, category, message))
            self.db.commit()
        return {"id": cur.lastrowid, "ts": ts, "level": level, "category": category, "message": message}

    def events(self, limit: int = 200, category: str | None = None) -> list[dict]:
        q = "SELECT id, ts, level, category, message FROM events"
        args: tuple = ()
        if category:
            q += " WHERE category=?"
            args = (category,)
        q += " ORDER BY id DESC LIMIT ?"
        with self.lock:
            rows = self.db.execute(q, args + (limit,)).fetchall()
        return [{"id": r[0], "ts": r[1], "level": r[2], "category": r[3], "message": r[4]} for r in rows]


async def notify(title: str, message: str, level: str = "warn", url: str | None = None) -> str | None:
    """Nachricht senden. Gibt None bei Erfolg zurück, sonst den Fehler als Text."""
    url = url or S.notify_url
    if not url:
        return "Keine Adresse eingetragen"
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            if "discord.com/api/webhooks" in url:
                r = await c.post(url, json={"content": f"**{title}**\n{message}"})
            elif "/message" in url and "token=" in url:  # Gotify
                r = await c.post(url, json={"title": title, "message": message, "priority": 8 if level == "crit" else 5})
            else:  # ntfy & generisch
                r = await c.post(url, content=message.encode(), params={
                    "title": title, "priority": "urgent" if level == "crit" else "default",
                    "tags": "warning" if level != "info" else "information_source"})
            r.raise_for_status()
        return None
    except Exception as e:
        log.warning("Benachrichtigung fehlgeschlagen: %s", e)
        return f"{type(e).__name__}: {e}"[:200]


class Alerts:
    """Schwellwert-Alarme mit Verzögerung (z. B. 'CPU > 90 % für 5 min')."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.pending: dict[str, float] = {}
        self.active: dict[str, dict] = {}

    def evaluate(self, snap: dict) -> list[dict]:
        cpu, mem, sens = snap.get("cpu") or {}, snap.get("mem") or {}, snap.get("sensors") or {}
        conds: list[tuple[str, bool, float, str, str]] = []  # id, aktiv, Verzögerung, Stufe, Text
        t = sens.get("cpu_temp")
        conds.append(("cpu_temp", bool(t and t >= S.t_cpu_temp), 30, "crit" if t and t >= 98 else "warn",
                      f"CPU-Temperatur {t:.0f} °C" if t else ""))
        conds.append(("cpu_load", cpu.get("total", 0) >= S.t_cpu_load, 300, "warn", f"CPU-Auslastung {cpu.get('total', 0):.0f} % seit 5 Minuten"))
        conds.append(("mem", mem.get("percent", 0) >= S.t_mem, 120, "warn", f"Arbeitsspeicher zu {mem.get('percent', 0):.0f} % belegt"))
        conds.append(("throttle", bool(cpu.get("throttling")), 0, "warn", "CPU drosselt wegen Überhitzung"))
        conds.append(("iowait", cpu.get("iowait", 0) >= 30, 120, "warn", f"System wartet auf Festplatten (IO-Wait {cpu.get('iowait', 0):.0f} %)"))
        inet = snap.get("internet") or {}
        conds.append(("internet", inet.get("online") is False, 60, "crit", "Internet nicht erreichbar"))
        for d in ((snap.get("disks") or {}).get("unraid") or {}).get("devices", []):
            lim = S.t_disk_temp if d["rotational"] else S.t_nvme_temp
            conds.append((f"disk_temp_{d['name']}", bool(d["temp"] and d["temp"] >= lim), 60, "warn",
                          f"{d['name']} hat {d['temp']:.0f} °C" if d["temp"] else ""))
        for nic in (snap.get("net") or {}).get("ifaces", []):
            if not nic["virtual"] and nic.get("util_pct") is not None:
                conds.append((f"nic_{nic['name']}", nic["util_pct"] >= 90, 60, "info", f"{nic['name']} ausgelastet ({nic['util_pct']:.0f} % der Leitung)"))

        now = time.time()
        fired = []
        for cid, on, delay, level, text in conds:
            if on:
                start = self.pending.setdefault(cid, now)
                if cid not in self.active and now - start >= delay:
                    a = {"id": cid, "level": level, "title": text, "since": start}
                    self.active[cid] = a
                    fired.append(a)
                    self.store.add_event(level, "alert", text)
                    asyncio.get_running_loop().create_task(notify(f"NAS Pulse: {text}", text, level))
                elif cid in self.active:
                    self.active[cid]["title"] = text
            else:
                self.pending.pop(cid, None)
                a = self.active.pop(cid, None)
                if a:
                    self.store.add_event("ok", "alert", f"Behoben: {a['title']}")
        return list(self.active.values())
