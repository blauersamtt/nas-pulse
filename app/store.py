# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Verlauf (SQLite), Ereignis-/Audit-Log und Alarme mit Benachrichtigung (ntfy, Gotify, Discord)."""
from __future__ import annotations

import asyncio
import bisect
import logging
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta

import httpx

from .config import S
from .i18n import L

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
                -- Stundenwerte: bleiben erhalten, wenn die Rohdaten nach history_days gelöscht werden (Auswertung über Monate/Jahre)
                CREATE TABLE IF NOT EXISTS hourly(ts INTEGER NOT NULL, key TEXT NOT NULL, avg REAL NOT NULL, max REAL NOT NULL,
                    sum REAL NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(key, ts)) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS ix_hourly_ts ON hourly(ts);
            """)
        self._last_prune = 0.0
        self._last_rollup = 0.0

    def rollup(self) -> None:
        """Rohdaten zu Stundenwerten verdichten: die laufende Stunde und alles, was noch fehlt."""
        with self.lock:
            last = self.db.execute("SELECT MAX(ts) FROM hourly").fetchone()[0]
            start = last if last is not None else 0
            self.db.execute(
                "INSERT OR REPLACE INTO hourly(ts,key,avg,max,sum,n) SELECT (ts/3600)*3600 AS h, key, AVG(value), MAX(value), SUM(value), COUNT(*) "
                "FROM metrics WHERE ts >= ? GROUP BY h, key", (start,))
            self.db.execute("DELETE FROM hourly WHERE ts < ?", (int(time.time()) - 5 * 366 * 86400,))
            self.db.commit()
        self._last_rollup = time.time()

    def hourly_rows(self, keys: list[str], start: int, end: int) -> list[tuple]:
        q = ",".join("?" * len(keys))
        with self.lock:
            return self.db.execute(f"SELECT ts, key, avg, max, n FROM hourly WHERE ts>=? AND ts<? AND key IN ({q}) ORDER BY ts",
                                   (start, end, *keys)).fetchall()

    def hourly_groups(self, start: int, end: int) -> list[tuple]:
        with self.lock:
            return self.db.execute("SELECT key, SUM(sum), MAX(max) FROM hourly WHERE ts>=? AND ts<? AND (key LIKE 'g_cpu:%' OR key LIKE 'g_w:%') GROUP BY key",
                                   (start, end)).fetchall()

    def first_hour(self) -> int | None:
        with self.lock:
            return self.db.execute("SELECT MIN(ts) FROM hourly WHERE key='cpu'").fetchone()[0]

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

    def hourly_max_like(self, prefix: str, start: int, end: int) -> dict[str, float]:
        with self.lock:
            rows = self.db.execute("SELECT key, MAX(max) FROM hourly WHERE ts>=? AND ts<? AND key LIKE ? GROUP BY key",
                                   (start, end, prefix + "%")).fetchall()
        return {k[len(prefix):]: v for k, v in rows}

    def peak(self, key: str, start: int, end: int) -> dict | None:
        """Durchschnitt, Spitze und Zeitpunkt der Spitze eines Messwerts im Zeitraum (aus den Rohdaten)."""
        with self.lock:
            avg, n = self.db.execute("SELECT AVG(value), COUNT(*) FROM metrics WHERE key=? AND ts>=? AND ts<?", (key, start, end)).fetchone()
            if not n:
                return None
            mx, ts = self.db.execute("SELECT value, ts FROM metrics WHERE key=? AND ts>=? AND ts<? ORDER BY value DESC, ts LIMIT 1",
                                     (key, start, end)).fetchone()
        return {"avg": avg, "max": mx, "ts": ts, "n": n}

    def group_day(self, prefix: str, start: int, end: int, per_sample: bool) -> list[dict]:
        """Verbraucher im Zeitraum: Ø je Messung (per_sample) oder Ø über alle Messzeitpunkte (fehlend = 0)."""
        with self.lock:
            rows = self.db.execute("SELECT key, SUM(value), COUNT(*), MAX(value) FROM metrics WHERE ts>=? AND ts<? AND key LIKE ? GROUP BY key",
                                   (start, end, prefix + "%")).fetchall()
            total = self.db.execute("SELECT COUNT(DISTINCT ts) FROM metrics WHERE key='cpu' AND ts>=? AND ts<?", (start, end)).fetchone()[0] or 1
        out = [{"name": k[len(prefix):], "avg": s / (n if per_sample else total), "max": mx} for k, s, n, mx in rows]
        return sorted(out, key=lambda r: -r["avg"])

    def event_counts(self, start: float, end: float) -> dict[str, int]:
        with self.lock:
            return dict(self.db.execute("SELECT level, COUNT(*) FROM events WHERE ts>=? AND ts<? GROUP BY level", (start, end)).fetchall())

    def avg_since(self, key: str, since: float) -> float | None:
        with self.lock:
            v = self.db.execute("SELECT AVG(value) FROM metrics WHERE key=? AND ts>=?", (key, int(since))).fetchone()[0]
        return v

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


# ====================================================================== Auswertung Tag/Woche/Monat/Jahr
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
MON_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]
WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
MON_SHORT_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WD_EN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
STAT_KEYS = ["cpu", "mem", "iowait", "cpu_temp", "pkg_w", "ups_w", "net_rx", "net_tx", "inet_up", "inet_ms", "price"]
PERIODS = ("day", "week", "month", "year")


def _en() -> bool:
    return L("de", "en") == "en"


def _day_label(d, year: bool) -> str:
    """'Mo, 14. Dezember 2026' bzw. 'Mon, December 14, 2026' (ohne Jahr: 'Mo, 14. Dezember' / 'Mon, December 14')."""
    if _en():
        return f"{WD_EN[d.weekday()]}, {MONTHS_EN[d.month - 1]} {d.day}" + (f", {d.year}" if year else "")
    return f"{WD[d.weekday()]}, {d.day}. {MONTHS[d.month - 1]}" + (f" {d.year}" if year else "")


def _month_label(m: int, year: int) -> str:
    return f"{(MONTHS_EN if _en() else MONTHS)[m]} {year}"


def _bounds(period: str, d: date) -> tuple[datetime, datetime, str]:
    if period == "day":
        s = datetime(d.year, d.month, d.day)
        return s, s + timedelta(days=1), _day_label(d, True)
    if period == "week":
        s = datetime(d.year, d.month, d.day) - timedelta(days=d.weekday())
        e = s + timedelta(days=7)
        last = e - timedelta(days=1)
        kw = s.isocalendar()[1]
        return s, e, L(f"KW {kw} · {s.day}.{s.month}. – {last.day}.{last.month}.{last.year}",
                       f"Week {kw} · {MON_SHORT_EN[s.month - 1]} {s.day} – {MON_SHORT_EN[last.month - 1]} {last.day}, {last.year}")
    if period == "month":
        s = datetime(d.year, d.month, 1)
        return s, datetime(d.year + (d.month == 12), d.month % 12 + 1, 1), _month_label(d.month - 1, d.year)
    s = datetime(d.year, 1, 1)
    return s, datetime(d.year + 1, 1, 1), str(d.year)


def shift_date(period: str, d: date, n: int) -> date:
    if period == "day":
        return d + timedelta(days=n)
    if period == "week":
        return d + timedelta(days=7 * n)
    if period == "month":
        m = d.month - 1 + n
        return date(d.year + m // 12, m % 12 + 1, 1)
    return date(d.year + n, 1, 1)


def _buckets(period: str, s: datetime, e: datetime) -> list[dict]:
    out = []
    if period == "day":
        t, end = int(s.timestamp()), int(e.timestamp())
        while t < end:  # an Zeitumstellungs-Tagen 23 oder 25 Stunden
            h = time.localtime(t).tm_hour
            out.append({"start": t, "end": t + 3600, "label": L(f"{h:02d}–{(h + 1) % 24:02d} Uhr", f"{h:02d}:00–{(h + 1) % 24:02d}:00"),
                        "short": f"{h:02d}"})
            t += 3600
    elif period in ("week", "month"):
        wd = WD_EN if _en() else WD
        cur = s
        while cur < e:
            nxt = cur + timedelta(days=1)
            out.append({"start": int(cur.timestamp()), "end": int(nxt.timestamp()),
                        "label": _day_label(cur, False),
                        "short": wd[cur.weekday()] if period == "week" else str(cur.day)})
            cur = nxt
    else:
        short = MON_SHORT_EN if _en() else MON_SHORT
        for m in range(12):
            a, b = datetime(s.year, m + 1, 1), datetime(s.year + (m == 11), (m + 1) % 12 + 1, 1)
            out.append({"start": int(a.timestamp()), "end": int(b.timestamp()), "label": _month_label(m, s.year), "short": short[m]})
    return out


class _Acc:
    """Summen über Stundenwerte; daraus Durchschnitte, Energie und Kosten."""

    def __init__(self) -> None:
        self.w = {k: [0.0, 0] for k in ("cpu", "mem", "iowait", "cpu_temp", "inet_up", "inet_ms")}
        self.mx = {"cpu": None, "cpu_temp": None}
        self.hours = 0          # Stunden mit Messwerten
        self.p_hours = 0        # Stunden mit Strom-Messung
        self.wh = 0.0
        self.cost = 0.0
        self.rx = 0.0
        self.tx = 0.0
        self.ups_hours = 0
        self.cpu_n = 0

    def add(self, h: dict, extra_w: float, default_price: float) -> None:
        if "cpu" in h:
            self.hours += 1
            self.cpu_n += h["cpu"][2]
        for k in self.w:
            if k in h:
                self.w[k][0] += h[k][0] * h[k][2]
                self.w[k][1] += h[k][2]
        for k in self.mx:
            if k in h:
                self.mx[k] = h[k][1] if self.mx[k] is None else max(self.mx[k], h[k][1])
        watts = None
        if "ups_w" in h:
            watts = h["ups_w"][0]
            self.ups_hours += 1
        elif "pkg_w" in h:
            watts = h["pkg_w"][0] + extra_w
        if watts is not None:
            price = h["price"][0] if "price" in h else default_price
            self.p_hours += 1
            self.wh += watts
            self.cost += watts / 1000 * price
        if "net_rx" in h:
            self.rx += h["net_rx"][0] * 3600
        if "net_tx" in h:
            self.tx += h["net_tx"][0] * 3600

    def avg(self, k: str, d: int = 1):
        s, n = self.w[k]
        return round(s / n, d) if n else None

    def result(self, span_h: float) -> dict:
        up = self.avg("inet_up", 4)
        return {"hours": self.hours, "span_h": round(span_h, 2), "cov": round(min(1.0, self.hours / span_h), 3) if span_h > 0 else None,
                "cpu": self.avg("cpu"), "cpu_max": self.mx["cpu"], "mem": self.avg("mem"), "iowait": self.avg("iowait"),
                "temp": self.avg("cpu_temp"), "temp_max": self.mx["cpu_temp"],
                "kwh": round(self.wh / 1000, 3) if self.p_hours else None, "cost": round(self.cost, 3) if self.p_hours else None,
                "w_avg": round(self.wh / self.p_hours, 1) if self.p_hours else None, "p_hours": self.p_hours,
                "rx": round(self.rx) if self.hours else None, "tx": round(self.tx) if self.hours else None,
                "up": round(up * 100, 2) if up is not None else None, "ms": self.avg("inet_ms")}


def compute_stats(store: Store, period: str, d: date, extra_w: float, default_price: float, with_extra: bool = True) -> dict:
    s, e, label = _bounds(period, d)
    s_ts, e_ts, now = int(s.timestamp()), int(e.timestamp()), time.time()
    bks = _buckets(period, s, e)
    hours: dict[int, dict] = {}
    for ts, key, avg, mx, n in store.hourly_rows(STAT_KEYS, s_ts, e_ts):
        hours.setdefault(ts, {})[key] = (avg, mx, n)
    starts = [b["start"] for b in bks]
    accs = [_Acc() for _ in bks]
    tot = _Acc()
    for ts in sorted(hours):
        i = bisect.bisect_right(starts, ts) - 1
        if 0 <= i < len(bks):
            accs[i].add(hours[ts], extra_w, default_price)
        tot.add(hours[ts], extra_w, default_price)
    elapsed = lambda a, b: max(0.0, (min(b, now) - a) / 3600)  # noqa: E731
    buckets = []
    for b, a in zip(bks, accs):
        buckets.append({**b, **a.result(elapsed(b["start"], b["end"])), "future": b["start"] > now})
    span = elapsed(s_ts, e_ts)
    res = {"period": period, "date": d.isoformat(), "label": label, "start": s_ts, "end": e_ts,
           "current": s_ts <= now < e_ts, "total": tot.result(span), "buckets": buckets,
           "source": "ups" if tot.ups_hours and tot.ups_hours >= tot.p_hours / 2 else ("pkg" if tot.p_hours else None)}
    t = res["total"]
    # Hochrechnung für den laufenden Zeitraum: bisheriger Durchschnitt über den ganzen Zeitraum
    full_h = (e_ts - s_ts) / 3600
    if res["current"] and t["p_hours"] and t["kwh"] is not None:
        f = full_h / t["p_hours"]
        res["forecast"] = {"kwh": round(t["kwh"] * f, 2), "cost": round(t["cost"] * f, 2)}
    if not with_extra:
        return res
    # Vorperiode zum Vergleich
    pd = shift_date(period, d, -1)
    prev = compute_stats(store, period, pd, extra_w, default_price, with_extra=False)
    res["prev"] = {"label": prev["label"], "date": pd.isoformat(), **prev["total"]}
    res["next_date"] = shift_date(period, d, 1).isoformat()
    res["next_ok"] = e_ts <= now
    first = store.first_hour()
    res["first_ts"] = first
    res["prev_ok"] = first is not None and first < s_ts
    # Verbraucher im Zeitraum
    groups: dict[str, dict] = {}
    for key, ssum, mx in store.hourly_groups(s_ts, e_ts):
        kind, name = key.split(":", 1)
        g = groups.setdefault(name, {"name": name, "cpu": 0.0, "cpu_max": 0.0, "kwh": 0.0})
        if kind == "g_cpu":
            g["cpu"] = round(ssum / max(1, tot.cpu_n), 2)  # nicht erfasste Zeitpunkte zählen als 0 %
            g["cpu_max"] = round(mx, 1)
        else:
            g["kwh"] = round(ssum / max(1, tot.cpu_n) * tot.hours / 1000, 3)
    price = (t["cost"] / t["kwh"]) if t.get("kwh") else default_price
    for g in groups.values():
        g["cost"] = round(g["kwh"] * price, 3)
    res["groups"] = sorted(groups.values(), key=lambda g: -(g["kwh"] * 1000 + g["cpu"]))[:30]
    res["price_avg"] = round(price, 4) if price else None
    return res


async def notify(title: str, message: str, level: str = "warn", url: str | None = None) -> str | None:
    """Nachricht senden. Gibt None bei Erfolg zurück, sonst den Fehler als Text."""
    url = url or S.notify_url
    if not url:
        return L("Keine Adresse eingetragen", "No address configured")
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
        log.warning(L("Benachrichtigung fehlgeschlagen: %s", "Notification failed: %s"), e)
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
                      L(f"CPU-Temperatur {t:.0f} °C", f"CPU temperature {t:.0f} °C") if t else ""))
        load, memp, iow = cpu.get("total", 0), mem.get("percent", 0), cpu.get("iowait", 0)
        conds.append(("cpu_load", load >= S.t_cpu_load, 300, "warn",
                      L(f"CPU-Auslastung {load:.0f} % seit 5 Minuten", f"CPU load {load:.0f}% for 5 minutes")))
        conds.append(("mem", memp >= S.t_mem, 120, "warn", L(f"Arbeitsspeicher zu {memp:.0f} % belegt", f"Memory {memp:.0f}% used")))
        conds.append(("throttle", bool(cpu.get("throttling")), 0, "warn", L("CPU drosselt wegen Überhitzung", "CPU is throttling due to overheating")))
        conds.append(("iowait", iow >= 30, 120, "warn",
                      L(f"System wartet auf Festplatten (IO-Wait {iow:.0f} %)", f"System is waiting on disks (IO wait {iow:.0f}%)")))
        inet = snap.get("internet") or {}
        conds.append(("internet", inet.get("online") is False, 60, "crit", L("Internet nicht erreichbar", "Internet unreachable")))
        for d in ((snap.get("disks") or {}).get("unraid") or {}).get("devices", []):
            cid, t = f"disk_temp_{d['name']}", d.get("temp")
            if d.get("temp_hot") is not None:  # Unraid: dieselben Grenzen wie im Dashboard (Disk Settings, auch pro Platte)
                hot, mx = d["temp_hot"], d["temp_max"]
                # 2 °C Hysterese, damit 45/46 °C nicht ständig an- und ausgeht
                on = bool(t and not d.get("spun_down") and t > (hot - 2 if cid in self.active else hot))
                crit = bool(t and mx and t > mx)
                text = (L(f"{d['name']} überhitzt: {t:.0f} °C (Grenze {mx:.0f} °C)", f"{d['name']} overheated: {t:.0f} °C (limit {mx:.0f} °C)") if crit
                        else L(f"{d['name']} ist heiss: {t:.0f} °C (Warnung ab {hot + 1:.0f} °C)", f"{d['name']} is hot: {t:.0f} °C (warning from {hot + 1:.0f} °C)")
                        if t else "")
                conds.append((cid, on, 120, "crit" if crit else "warn", text))
                continue
            lim = S.t_disk_temp if d["rotational"] else S.t_nvme_temp
            conds.append((cid, bool(t and t >= lim), 60, "warn",
                          L(f"{d['name']} hat {t:.0f} °C", f"{d['name']} is at {t:.0f} °C") if t else ""))
        for nic in (snap.get("net") or {}).get("ifaces", []):
            if not nic["virtual"] and nic.get("util_pct") is not None:
                conds.append((f"nic_{nic['name']}", nic["util_pct"] >= 90, 60, "info",
                               L(f"{nic['name']} ausgelastet ({nic['util_pct']:.0f} % der Leitung)",
                                 f"{nic['name']} saturated ({nic['util_pct']:.0f}% of link speed)")))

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
                    a = self.active[cid]
                    a["title"] = text
                    if level == "crit" and a["level"] != "crit":  # aus Warnung wird Alarm: nochmals melden
                        a["level"] = level
                        fired.append(a)
                        self.store.add_event(level, "alert", text)
                        asyncio.get_running_loop().create_task(notify(f"NAS Pulse: {text}", text, level))
            else:
                self.pending.pop(cid, None)
                a = self.active.pop(cid, None)
                if a:
                    self.store.add_event("ok", "alert", L(f"Behoben: {a['title']}", f"Resolved: {a['title']}"))
        return list(self.active.values())
