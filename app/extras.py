# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Zusätze: Messsteckdose (Shelly/Tasmota), Backup-Wächter, Container-Updates und Wochenbericht."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta

import httpx

from .config import S
from .i18n import L
from .store import compute_stats, notify

log = logging.getLogger("naspulse")


def _load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _json(r: httpx.Response):
    try:
        return r.json()
    except ValueError:
        return None


# =========================================================================== Messsteckdose
def _base(url: str) -> str:
    url = url.strip().rstrip("/")
    return url if url.startswith(("http://", "https://")) else "http://" + url


async def fetch_plug(url: str) -> dict:
    """Leistung einer Shelly- (Gen1–3) oder Tasmota-Steckdose lesen. Probiert die Schnittstellen der Reihe nach."""
    base = _base(url)
    lock = L("Die Steckdose verlangt ein Passwort – für das lokale Netz in der App ausschalten",
             "The plug requires a password – turn that off for the local network in its app")
    async with httpx.AsyncClient(timeout=5, follow_redirects=True) as c:
        r = await c.get(f"{base}/rpc/Shelly.GetStatus")  # Shelly Plus/Pro/Gen3
        if r.status_code == 401:
            raise PermissionError(lock)
        j = _json(r) if r.status_code == 200 else None
        if isinstance(j, dict):
            for k, v in j.items():
                if isinstance(v, dict) and k.split(":")[0] in ("switch", "pm1", "em1") and ("apower" in v or "act_power" in v):
                    e = (v.get("aenergy") or {}).get("total")
                    return {"kind": "Shelly (Gen2/3)", "watts": float(v.get("apower", v.get("act_power"))),
                            "kwh": round(e / 1000, 3) if e is not None else None}
        r = await c.get(f"{base}/status")  # Shelly Gen1 (Plug S, 1PM, EM)
        if r.status_code == 401:
            raise PermissionError(lock)
        j = _json(r) if r.status_code == 200 else None
        if isinstance(j, dict):
            ms = j.get("meters") or j.get("emeters") or []
            if ms and "power" in ms[0]:
                tot = ms[0].get("total")  # Plug: Wattminuten, EM: Wh
                kwh = None if tot is None else (tot / 60000 if "meters" in j else tot / 1000)
                return {"kind": "Shelly (Gen1)", "watts": float(ms[0]["power"]), "kwh": round(kwh, 3) if kwh is not None else None}
        r = await c.get(f"{base}/cm", params={"cmnd": "Status 10"})  # Tasmota
        if r.status_code == 401:
            raise PermissionError(lock)
        j = _json(r) if r.status_code == 200 else None
        en = ((j or {}).get("StatusSNS") or {}).get("ENERGY") or {} if isinstance(j, dict) else {}
        if "Power" in en:
            p = en["Power"][0] if isinstance(en["Power"], list) else en["Power"]
            return {"kind": "Tasmota", "watts": float(p), "kwh": en.get("Total")}
    raise ValueError(L("Keine Shelly- oder Tasmota-Steckdose mit Strommessung gefunden",
                       "No Shelly or Tasmota plug with power metering found"))


def plug_error(e: Exception) -> str:
    if isinstance(e, (PermissionError, ValueError)):
        return str(e)
    if isinstance(e, httpx.TimeoutException):
        return L("Zeitüberschreitung – ist die Steckdose eingeschaltet und im WLAN?",
                 "Timed out – is the plug switched on and connected to Wi-Fi?")
    if isinstance(e, httpx.ConnectError):
        return L("Keine Verbindung – Adresse prüfen (z. B. http://192.168.1.50)",
                 "No connection – check the address (e.g. http://192.168.1.50)")
    return f"{type(e).__name__}: {e}"[:160]


class Plug:
    def __init__(self) -> None:
        self.on_event = None
        self.state: dict = {"enabled": False}
        self._url = None

    def watts(self) -> float | None:
        st = self.state
        return st["watts"] if st.get("ok") and time.time() - st.get("ts", 0) < 60 else None

    async def poll(self) -> None:
        url = S.plug_url
        if url != self._url:
            self._url, self.state = url, {"enabled": bool(url)}
        if not url:
            return
        was_ok = self.state.get("ok")
        try:
            d = await fetch_plug(url)
            self.state = {"enabled": True, "ok": True, "error": None, "ts": time.time(), "url": _base(url), **d}
            if was_ok is False and self.on_event:
                self.on_event("info", "power", L("Messsteckdose wieder erreichbar", "Smart plug reachable again"))
        except Exception as e:
            msg = plug_error(e)
            self.state.update(enabled=True, ok=False, error=msg, ts_err=time.time())
            if was_ok and self.on_event:
                self.on_event("warn", "power", L(f"Messsteckdose nicht erreichbar: {msg}", f"Smart plug unreachable: {msg}"))

    async def loop(self) -> None:
        while True:
            if S.demo:
                from .demo import demo_plug
                self.state = demo_plug() if S.plug_url else {"enabled": False}
            else:
                await self.poll()
            await asyncio.sleep(10)


# =========================================================================== Backup-Wächter
JOB_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")


def duplicacy_report(d: dict, job: str) -> tuple[str, bool, str, dict]:
    """Bericht von Duplicacy Web („Send report after completion“, JSON per POST)."""
    def num(k):
        try:
            return float(d.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0
    result = str(d.get("result") or "")
    directory = str(d.get("directory") or "").rstrip("/\\")
    storage = str(d.get("storage") or "")
    if job.lower() in ("duplicacy", "auto"):
        base = re.split(r"[/\\]", directory)[-1] if directory else "duplicacy"
        raw = f"{base}-{storage}" if storage else base
        job = re.sub(r"[^A-Za-z0-9_.-]+", "-", raw).strip("-._")[:40] or "duplicacy"
        if not job[0].isalnum():
            job = "d" + job[:39]
    st, en = num("start_time"), num("end_time")
    info = {"tool": "Duplicacy", "storage": storage[:60], "directory": directory[-80:],
            "duration": max(0.0, en - st) if st and en else None, "files": int(num("total_files")),
            "size": num("total_file_size"), "new_files": int(num("new_files")), "new_size": num("new_file_size"),
            "uploaded": num("upload_chunk_size")}
    ok = result.lower() == "success"
    return job, ok, "" if ok else L(f"Duplicacy meldet: {result or 'unbekannt'}", f"Duplicacy reports: {result or 'unknown'}"), info


class Backups:
    """Backups melden sich nach jedem Lauf per Aufruf einer geheimen Adresse („Heartbeat“).
    Bleibt die Meldung länger aus als erlaubt, gibt es eine Warnung."""

    def __init__(self) -> None:
        self.on_event = None
        self.f = S.data_dir / "backups.json"
        self.jobs: dict = _load(self.f, {})
        self._token: str | None = None

    @property
    def token(self) -> str:
        if self._token:
            return self._token
        f = S.data_dir / "hb_token"
        try:
            self._token = f.read_text().strip()
        except OSError:
            self._token = ""
        if len(self._token) < 16:
            self._token = secrets.token_urlsafe(18)
            f.write_text(self._token)
            try:
                os.chmod(f, 0o600)
            except OSError:
                pass
        return self._token

    def _emit(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, "backup", msg)

    def ping(self, job: str, ok: bool = True, msg: str = "", days: float | None = None, info: dict | None = None) -> dict:
        if not JOB_RX.match(job):
            raise ValueError(L("Name: Buchstaben, Ziffern, . _ - (höchstens 40 Zeichen)", "Name: letters, digits, . _ - (at most 40 characters)"))
        if job not in self.jobs and len(self.jobs) >= 30:
            raise ValueError(L("Höchstens 30 Backups", "At most 30 backups"))
        now = time.time()
        j = self.jobs.setdefault(job, {"first_ts": now, "count": 0})
        bad_before = j.get("overdue") or j.get("status") == "fail"
        j.update(last_ts=now, status="ok" if ok else "fail", msg=(msg or "")[:200], count=j.get("count", 0) + 1)
        if info and (ok or not j.get("info")):  # Fehlerberichte haben keine Zahlen – letzte gute Werte behalten
            j["info"] = info
        if days:
            j["days"] = max(0.04, min(60.0, float(days)))
        if ok:
            j["last_ok_ts"], j["overdue"] = now, False
            if bad_before:
                self._emit("info", L(f"Backup „{job}“ wieder erfolgreich", f"Backup “{job}” succeeded again"))
        else:
            self._emit("warn", L(f"Backup „{job}“ ist fehlgeschlagen", f"Backup “{job}” failed") + (f": {msg[:120]}" if msg else ""))
        _save(self.f, self.jobs)
        return j

    def delete(self, job: str) -> None:
        if self.jobs.pop(job, None) is not None:
            _save(self.f, self.jobs)

    def check(self) -> None:
        now, changed = time.time(), False
        for name, j in self.jobs.items():
            limit = (j.get("days") or S.backup_max_days) * 86400
            ref = j.get("last_ok_ts") or j["first_ts"]
            if now - ref > limit and not j.get("overdue"):
                j["overdue"], changed = True, True
                days = (now - ref) / 86400
                self._emit("warn", L(f"Backup „{name}“ ist seit {days:.0f} Tagen nicht mehr gelaufen",
                                     f"Backup “{name}” has not run for {days:.0f} days"))
        if changed:
            _save(self.f, self.jobs)

    def view(self) -> list[dict]:
        now = time.time()
        out = []
        for name, j in self.jobs.items():
            limit = j.get("days") or S.backup_max_days
            ref = j.get("last_ok_ts")
            out.append({"name": name, **{k: j.get(k) for k in ("status", "msg", "count", "last_ts", "last_ok_ts", "first_ts", "info")},
                        "days": limit, "overdue": bool(j.get("overdue")),
                        "due_ts": (ref or j["first_ts"]) + limit * 86400, "age_h": round((now - ref) / 3600, 1) if ref else None})
        return sorted(out, key=lambda x: (not x["overdue"], x["status"] != "fail", x["name"].lower()))

    async def loop(self) -> None:
        if S.demo and not self.jobs:
            from .demo import demo_backups
            self.jobs = demo_backups()
        while True:
            self.check()
            await asyncio.sleep(300)


# =========================================================================== Container-Updates
ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json", "application/vnd.oci.image.manifest.v1+json"])


def parse_ref(ref: str) -> tuple[str, str, str] | None:
    """'lscr.io/linuxserver/plex:latest' → ('lscr.io', 'linuxserver/plex', 'latest'). None bei fest gepinnten Digests."""
    if not ref or "@" in ref:
        return None
    name, tag = ref, "latest"
    if ":" in ref.rsplit("/", 1)[-1]:
        name, tag = ref.rsplit(":", 1)
    parts = name.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        host, repo = parts[0], "/".join(parts[1:])
    else:
        host, repo = "docker.io", name
    if host in ("docker.io", "index.docker.io"):
        host = "registry-1.docker.io"
        if "/" not in repo:
            repo = "library/" + repo
    return host, repo, tag


def _challenge(h: str) -> dict:
    return dict(re.findall(r'(\w+)="([^"]*)"', h or ""))


async def remote_digest(c: httpx.AsyncClient, host: str, repo: str, tag: str, tokens: dict) -> str:
    url = f"https://{host}/v2/{repo}/manifests/{tag}"
    hdr = {"Accept": ACCEPT}
    tk = tokens.get((host, repo))
    if tk:
        hdr["Authorization"] = f"Bearer {tk}"
    r = await c.head(url, headers=hdr)
    if r.status_code == 401:  # anonymes Token holen (Docker Hub, ghcr.io, lscr.io …)
        ch = _challenge(r.headers.get("www-authenticate", ""))
        if not ch.get("realm"):
            raise PermissionError(L("Registry verlangt eine Anmeldung", "Registry requires a login"))
        params = {k: v for k, v in (("service", ch.get("service")), ("scope", ch.get("scope") or f"repository:{repo}:pull")) if v}
        t = await c.get(ch["realm"], params=params)
        t.raise_for_status()
        tk = (t.json() or {}).get("token") or (t.json() or {}).get("access_token")
        tokens[(host, repo)] = tk
        hdr["Authorization"] = f"Bearer {tk}"
        r = await c.head(url, headers=hdr)
    if r.status_code == 404:
        raise LookupError(L("Image oder Tag nicht (mehr) in der Registry", "Image or tag not (or no longer) in the registry"))
    r.raise_for_status()
    dg = r.headers.get("docker-content-digest")
    if not dg:  # manche Registries liefern den Digest nur beim GET
        g = await c.get(url, headers=hdr)
        g.raise_for_status()
        dg = "sha256:" + hashlib.sha256(g.content).hexdigest()
    return dg


class ImageUpdates:
    EVERY = 6 * 3600

    def __init__(self, docker) -> None:
        self.docker = docker
        self.on_event = None
        self.f = S.data_dir / "updates.json"
        self.state: dict = {"checked_ts": None, "items": {}, **_load(self.f, {}), "running": False}

    def annotate(self, containers: list[dict]) -> None:
        items = self.state["items"]
        for c in containers:
            c["update"] = (items.get(c["name"]) or {}).get("status")

    async def check(self) -> dict:
        if self.state["running"] or not self.docker or not self.docker.client:
            return self.state
        self.state["running"] = True
        try:
            conts = list(self.docker.containers)
            ins = self.docker._inspect
            sem, tokens = asyncio.Semaphore(4), {}
            async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": "nas-pulse"}) as c:
                async def one(ct):
                    js = (ins.get(ct["id"]) or (None, None, {}))[2]
                    ref = (js.get("Config") or {}).get("Image") or ct.get("image") or ""
                    item = {"image": ref, "status": "unknown", "error": None}
                    p = parse_ref(ref)
                    if not p:
                        item["status"] = "pinned"
                        return ct["name"], item
                    try:
                        img = js.get("Image")
                        local = await self.docker._get(f"/images/{img}/json") if img else {}
                        digs = {d.split("@", 1)[1] for d in local.get("RepoDigests") or [] if "@" in d}
                        if not digs:
                            item["status"] = "local"
                            return ct["name"], item
                        async with sem:
                            rd = await remote_digest(c, *p, tokens)
                        item["status"] = "current" if rd in digs else "update"
                    except Exception as e:
                        item["error"] = (str(e) or type(e).__name__)[:140]
                    return ct["name"], item
                res = dict(await asyncio.gather(*(one(ct) for ct in conts)))
            old = {n for n, x in self.state["items"].items() if x.get("status") == "update"}
            self.state.update(items=res, checked_ts=time.time())
            _save(self.f, {"checked_ts": self.state["checked_ts"], "items": res})
            new = sorted(n for n, x in res.items() if x["status"] == "update" and n not in old)
            if new and self.on_event:
                self.on_event("info", "container", L("Update verfügbar: ", "Update available: ") + ", ".join(new))
        finally:
            self.state["running"] = False
        return self.state

    async def loop(self) -> None:
        if S.demo:
            from .demo import demo_updates
            self.state.update(demo_updates())
            while True:  # nicht zurückkehren: _guard würde sonst sofort neu starten
                await asyncio.sleep(3600)
        await asyncio.sleep(120)
        while True:
            if self.docker and self.docker.containers and time.time() - (self.state.get("checked_ts") or 0) >= self.EVERY:
                try:
                    await self.check()
                except Exception:
                    log.exception(L("Update-Prüfung fehlgeschlagen", "Update check failed"))
            await asyncio.sleep(600)


# =========================================================================== Wochenbericht
class WeeklyReport:
    def __init__(self, engine) -> None:
        self.e = engine
        self.f = S.data_dir / "report.json"
        self.last: dict = _load(self.f, {})

    def build(self) -> tuple[str, str]:
        e, today = self.e, date.today()
        mon = today - timedelta(days=today.weekday() + 7)
        r = compute_stats(e.store, "week", mon, S.power_extra_w, e.tariff.price(), False)
        t, cur = r["total"], e.tariff.currency
        s_ts, e_ts = r["start"], r["end"]
        out = [L(f"Woche {r['label']}", r["label"])]  # englisches Label beginnt schon mit „Week“
        if t["kwh"] is not None:
            out.append(L(f"⚡ Strom: {t['kwh']:.1f} kWh · {t['cost']:.2f} {cur} (Ø {t['w_avg']:.0f} W)",
                         f"⚡ Power: {t['kwh']:.1f} kWh · {t['cost']:.2f} {cur} (avg {t['w_avg']:.0f} W)"))
        if t["cpu"] is not None:
            tmax = t["temp_max"]
            out.append(L(f"🖥 CPU Ø {t['cpu']:.0f} %, Spitze {t['cpu_max']:.0f} %"
                         + (f" · Temperatur max {tmax:.0f} °C" if tmax is not None else ""),
                         f"🖥 CPU avg {t['cpu']:.0f}%, peak {t['cpu_max']:.0f}%"
                         + (f" · temperature max {tmax:.0f} °C" if tmax is not None else "")))
        if t["up"] is not None:
            down = (1 - t["up"] / 100) * t["hours"] * 60
            ms = t["ms"]
            out.append("🌐 Internet: "
                       + (L(f"≈ {down:.0f} min Ausfall", f"≈ {down:.0f} min of outages") if down >= 1 else L("keine Ausfälle", "no outages"))
                       + ((L(f", Ø {ms:.0f} ms", f", avg {ms:.0f} ms")) if ms is not None else ""))
        if t["rx"] is not None:
            rx, tx = t["rx"] / 1e9, t["tx"] / 1e9
            out.append(L(f"↕ Daten: {rx:.0f} GB empfangen, {tx:.0f} GB gesendet", f"↕ Data: {rx:.0f} GB received, {tx:.0f} GB sent"))
        dt = e.store.hourly_max_like("disk_t:", s_ts, e_ts)
        if dt:
            hot = sorted(dt.items(), key=lambda kv: -kv[1])[:3]
            out.append(L("🌡 Platten max: ", "🌡 Max disk temperatures: ") + ", ".join(f"{k} {v:.0f} °C" for k, v in hot))
        ev = e.store.event_counts(s_ts, e_ts)
        if ev.get("crit") or ev.get("warn"):
            nc, nw = ev.get("crit", 0), ev.get("warn", 0)
            out.append(L(f"⚠ Meldungen: {nc} kritisch, {nw} Warnungen",
                         f"⚠ Events: {nc} critical, {nw} warning{'' if nw == 1 else 's'}"))
        dw = e.diskwatch.state
        for c in dw.get("capacity") or []:
            if c.get("days_left") is not None:
                out.append(L(f"💾 {c['name']}: {c['pct']:.0f} % belegt, voll in ca. {c['days_left']:.0f} Tagen",
                             f"💾 {c['name']}: {c['pct']:.0f}% used, full in about {c['days_left']:.0f} days"))
            else:
                out.append(L(f"💾 {c['name']}: {c['pct']:.0f} % belegt", f"💾 {c['name']}: {c['pct']:.0f}% used"))
        bad = [x["name"] for x in dw.get("smart") or [] if x["level"] != "ok"]
        if bad:
            out.append(L("🩺 SMART auffällig: ", "🩺 SMART warnings: ") + ", ".join(bad))
        bk = e.backups.view()
        late = [b["name"] for b in bk if b["overdue"] or b["status"] == "fail"]
        if bk:
            out.append("🗄 Backups: "
                       + (L(f"Problem bei {', '.join(late)}", f"problem with {', '.join(late)}") if late
                          else L(f"alle {len(bk)} in Ordnung", f"all {len(bk)} OK")))
        up = [n for n, x in (e.updates.state.get("items") or {}).items() if x.get("status") == "update"]
        if up:
            out.append(L("⬆ Container-Updates: ", "⬆ Container updates: ") + ", ".join(sorted(up)[:8]) + (" …" if len(up) > 8 else ""))
        return L("NAS Pulse – Wochenbericht", "NAS Pulse – Weekly report"), "\n".join(out)

    async def send(self) -> str | None:
        title, text = await asyncio.to_thread(self.build)
        return await notify(title, text, "info")

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(600)
            if not (S.weekly_report and S.notify_url) or S.demo:
                continue
            now = datetime.now()
            week = (now - timedelta(days=7)).strftime("%G-W%V")
            if now.weekday() == 0 and now.hour >= 8 and self.last.get("week") != week:
                err = await self.send()
                if not err:
                    self.last = {"week": week, "ts": time.time()}
                    _save(self.f, self.last)


# =========================================================================== Morgen-Bericht
_WD = (("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"), ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"))
_MON_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _f(v: float, d: int = 1) -> str:
    """Zahl mit d Nachkommastellen, auf Deutsch mit Komma."""
    s = f"{v:.{d}f}"
    return s.replace(".", ",") if L("de", "en") == "de" else s


def _gb(b: float) -> str:
    return f"{_f(b / 2**30)} GB" if b >= 2**30 else f"{b / 2**20:.0f} MB"


def _vol(b: float) -> str:
    return f"{_f(b / 1e9)} GB" if b >= 1e9 else f"{b / 1e6:.0f} MB"


class MorningReport:
    """Kurzbericht über den Vortag: Spitzen mit Uhrzeit, grösste Verbraucher, Daten, Ausfälle, Meldungen."""

    def __init__(self, engine) -> None:
        self.e = engine
        self.f = S.data_dir / "morning.json"
        self.last: dict = _load(self.f, {})

    def build(self, day: date | None = None) -> tuple[str, str]:
        e = self.e
        d = day or date.today() - timedelta(days=1)
        s = datetime(d.year, d.month, d.day)
        s_ts, e_ts = int(s.timestamp()), int((s + timedelta(days=1)).timestamp())
        at = lambda ts: time.strftime("%H:%M", time.localtime(ts))  # noqa: E731
        st = e.store
        out: list[str] = []

        cpu, temp = st.peak("cpu", s_ts, e_ts), st.peak("cpu_temp", s_ts, e_ts)
        if cpu:
            out.append(L(f"🖥 CPU Ø {cpu['avg']:.0f} %, Spitze {cpu['max']:.0f} % um {at(cpu['ts'])}",
                         f"🖥 CPU avg {cpu['avg']:.0f}%, peak {cpu['max']:.0f}% at {at(cpu['ts'])}")
                       + (L(f" · max {temp['max']:.0f} °C um {at(temp['ts'])}", f" · max {temp['max']:.0f} °C at {at(temp['ts'])}") if temp else ""))
        mem, swap = st.peak("mem", s_ts, e_ts), st.peak("swap", s_ts, e_ts)
        if mem:
            out.append(L(f"🧠 RAM Ø {mem['avg']:.0f} %, Spitze {mem['max']:.0f} % um {at(mem['ts'])}",
                         f"🧠 RAM avg {mem['avg']:.0f}%, peak {mem['max']:.0f}% at {at(mem['ts'])}")
                       + (f" · Swap max {swap['max']:.0f} %" if swap and swap["max"] >= 5 else ""))

        r = compute_stats(st, "day", d, S.power_extra_w, e.tariff.price(), False)
        t, cur = r["total"], e.tariff.currency
        pk, cpu_only = st.peak("ups_w", s_ts, e_ts), False
        if not pk:
            pk, cpu_only = st.peak("pkg_w", s_ts, e_ts), True
        if t["kwh"] is not None:
            out.append(L(f"⚡ Strom {_f(t['kwh'])} kWh · {_f(t['cost'], 2)} {cur}", f"⚡ Power {_f(t['kwh'])} kWh · {_f(t['cost'], 2)} {cur}")
                       + (L(f" · Spitze {pk['max']:.0f} W um {at(pk['ts'])}", f" · peak {pk['max']:.0f} W at {at(pk['ts'])}")
                          + (L(" (nur CPU)", " (CPU only)") if cpu_only else "") if pk else ""))

        gc = [g for g in st.group_day("g_cpu:", s_ts, e_ts, False) if g["avg"] >= 0.5][:3]
        if gc:
            out.append(L("🔥 Am meisten CPU: ", "🔥 Most CPU: ") + ", ".join(
                L(f"{g['name']} Ø {_f(g['avg'])} % (max {g['max']:.0f} %)", f"{g['name']} avg {g['avg']:.1f}% (max {g['max']:.0f}%)") for g in gc))
        gm = st.group_day("g_mem:", s_ts, e_ts, True)[:3]
        if gm:
            out.append(L("📦 Am meisten RAM: ", "📦 Most RAM: ") + ", ".join(
                L(f"{g['name']} Ø {_gb(g['avg'])} (max {_gb(g['max'])})", f"{g['name']} avg {_gb(g['avg'])} (max {_gb(g['max'])})") for g in gm))

        if t["rx"] is not None:
            out.append(L(f"↕ Daten: {_vol(t['rx'])} empfangen, {_vol(t['tx'])} gesendet", f"↕ Data: {_vol(t['rx'])} received, {_vol(t['tx'])} sent"))
        if t["up"] is not None:
            down = (1 - t["up"] / 100) * t["hours"] * 60
            out.append("🌐 Internet: " + (L(f"≈ {down:.0f} min Ausfall", f"≈ {down:.0f} min of outages") if down >= 1 else L("keine Ausfälle", "no outages"))
                       + (L(f", Ø {t['ms']:.0f} ms", f", avg {t['ms']:.0f} ms") if t["ms"] is not None else ""))
        dt = st.hourly_max_like("disk_t:", s_ts, e_ts)
        if dt:
            name, v = max(dt.items(), key=lambda kv: kv[1])
            out.append(L(f"🌡 Heisseste Platte: {name} {v:.0f} °C", f"🌡 Hottest disk: {name} {v:.0f} °C"))

        ev = st.event_counts(s_ts, e_ts)
        nc, nw = ev.get("crit", 0), ev.get("warn", 0)
        if nc or nw:
            first = next((x["message"] for x in st.events(1000) if s_ts <= x["ts"] < e_ts and x["level"] == ("crit" if nc else "warn")), "")
            out.append(L(f"⚠ {nc} kritisch, {nw} Warnungen", f"⚠ {nc} critical, {nw} warning{'' if nw == 1 else 's'}")
                       + (f" – {first[:90]}" if first else ""))
        else:
            out.append(L("✅ Keine Warnungen", "✅ No warnings"))
        bad = [b["name"] for b in e.backups.view() if b["overdue"] or b["status"] == "fail"]
        if bad:
            out.append(L("🗄 Backup-Problem: ", "🗄 Backup problem: ") + ", ".join(bad))

        if not cpu:
            out = [L("Für gestern sind keine Messwerte gespeichert.", "No measurements were stored for yesterday.")]
        wd = _WD[1 if L("de", "en") == "en" else 0][d.weekday()]
        title = L(f"NAS Pulse – Gestern ({wd} {d.day}.{d.month}.)", f"NAS Pulse – Yesterday ({wd} {d.day} {_MON_EN[d.month - 1]})")
        return title, "\n".join(out)

    async def send(self) -> str | None:
        title, text = await asyncio.to_thread(self.build)
        return await notify(title, text, "info")

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(300)
            if not (S.morning_report and S.notify_url) or S.demo:
                continue
            now = datetime.now()
            today = now.strftime("%Y-%m-%d")
            if now.hour >= S.morning_hour and self.last.get("day") != today:
                err = await self.send()
                if not err:
                    self.last = {"day": today, "ts": time.time()}
                    _save(self.f, self.last)
