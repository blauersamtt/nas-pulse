# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Platten über die Zeit: SMART-Zähler mit Warnung bei Verschlechterung, Schlafen/Aufwachen und Speicher-Prognose.

SMART: Unraid prüft die Attribute selbst regelmässig und legt die Ausgabe von smartctl unter
/var/local/emhttp/smart/<platte> ab. NAS Pulse liest nur diese Dateien – ohne eigenen Zugriff auf die Platten,
dadurch wird auch keine schlafende Platte geweckt.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import deque

from .collectors import cfg_cached, unraid_disk_cfg
from .config import S
from .i18n import L, Txt
from .util import to_float

log = logging.getLogger("naspulse")

# ATA-Attribute, die auf einen echten Defekt hinweisen (dieselben wie Unraids eigene Überwachung) + Kabelfehler + Laufzeit
ATA = {5: "realloc", 187: "uncorrect", 188: "timeout", 197: "pending", 198: "offline_unc", 199: "crc", 9: "hours"}
NVME = {"percentage used": "wear", "media and data integrity errors": "media_err", "available spare": "spare",
        "power on hours": "hours", "unsafe shutdowns": "unsafe", "critical warning": "crit_warn"}
BAD = ("realloc", "pending", "offline_unc", "uncorrect", "media_err")
LABEL = {"realloc": Txt("wiederzugewiesene Sektoren", "reallocated sectors"), "pending": Txt("schwebende Sektoren", "pending sectors"),
         "offline_unc": Txt("unlesbare Sektoren", "unreadable sectors"), "uncorrect": Txt("nicht korrigierbare Fehler", "uncorrectable errors"),
         "media_err": Txt("Medienfehler", "media errors"), "crc": Txt("Übertragungsfehler (Kabel)", "transfer errors (cable)"),
         "timeout": Txt("Zeitüberschreitungen", "timeouts")}  # nur in Meldungen (f-String löst Txt auf)

_ATA_RX = re.compile(r"^\s*(\d{1,3})\s+\S+\s+0x[0-9a-fA-F]{4}\s+\d+\s+\d+\s+[\d-]+\s+\S+\s+\S+\s+\S+\s+(\d+)")
# smartctl -x: Flags als Buchstaben (PO--CK) und eine Spalte weniger
_ATA_X_RX = re.compile(r"^\s*(\d{1,3})\s+\S+\s+[POSRCK-]{6}\s+\d+\s+\d+\s+[\d-]+\s+\S+\s+(\d+)")
_KV_RX = re.compile(r"^\s*([A-Za-z][A-Za-z /]+?)\s*:\s+(0x[0-9a-fA-F]+|[\d.,]+)")


# Ganze Attributzeile wie Unraids awk 'NR>7{print $1,$2,$4,$6,$9,$10}': ID, Name, Wert, Schwelle, WHEN_FAILED, Rohwert
_TBL_RX = re.compile(r"^\s*(\d{1,3})\s+(\S+)\s+0x[0-9a-fA-F]{4}\s+(\d+)\s+\d+\s+([\d-]+)\s+\S+\s+\S+\s+(\S+)\s+(\d+)")
_TBL_X_RX = re.compile(r"^\s*(\d{1,3})\s+(\S+)\s+[POSRCK-]{6}\s+(\d+)\s+\d+\s+([\d-]+)\s+(\S+)\s+(\d+)")
# Unraids Vorauswahl (Settings → Disk Settings → SMART notification): 5, 187, 197, 198, 199 – 188 ist abgewählt
UNRAID_EVENTS = (5, 187, 197, 198, 199)
ID_KEY = {5: "realloc", 187: "uncorrect", 188: "timeout", 197: "pending", 198: "offline_unc", 199: "crc"}


def parse_table(text: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        m = _TBL_RX.match(line) or _TBL_X_RX.match(line)
        if m:
            when = m.group(5)
            rows.append({"id": int(m.group(1)), "name": m.group(2), "value": int(m.group(3)),
                         "thresh": int(m.group(4)) if m.group(4).isdigit() else 0,
                         "failing": "NOW" in when.upper(), "raw": int(m.group(6))})
    return rows


def smart_verdict(attrs: dict, table: list[dict] | None, events=UNRAID_EVENTS, select: int = 0, level: float = 1.0,
                  acked: bool = False) -> dict:
    """Dasselbe Urteil wie die Spalte SMART im Unraid-Dashboard:
    failed  – Selbsttest FAILED/NOK
    error   – ein überwachtes Attribut hat einen Rohwert > 0 (bzw. Wert unter der Schwelle) oder FAILING_NOW
    ack     – wie error, aber in Unraid quittiert (Klick auf den Daumen)
    ok      – sonst"""
    if table is None:  # Demo/ältere Leser: aus den bekannten Zählern nachbauen
        table = [{"id": i, "name": k, "value": 100, "thresh": 0, "failing": False, "raw": attrs[k]}
                 for i, k in ID_KEY.items() if attrs.get(k) is not None]
    flags = []
    for r in table:
        if not r["failing"] and r["id"] not in events:
            continue
        hit = r["thresh"] > 0 and r["value"] <= r["thresh"] * level if select else r["raw"] > 0
        if r["failing"] or hit:
            flags.append({"id": r["id"], "name": r["name"], "raw": r["raw"], "value": r["value"], "failing": r["failing"]})
    if (attrs.get("health") or "") in ("FAILED", "NOK"):
        state = "failed"
    elif flags:
        state = "ack" if acked else "error"
    else:
        state = "ok"
    return {"state": state, "flags": flags, "acked": acked and bool(flags)}


def flag_text(f: dict) -> str:
    """'3 Übertragungsfehler (Kabel)' – für Meldungen und Hinweise."""
    k = ID_KEY.get(f["id"])
    if f.get("failing"):
        return L(f"Attribut {f['id']} ({f['name']}) meldet FAILING_NOW", f"attribute {f['id']} ({f['name']}) reports FAILING_NOW")
    lab = f"{LABEL[k]}" if k in LABEL else f["name"].replace("_", " ")
    return f"{f['raw']} {lab}"


def parse_smart(text: str) -> dict:
    """smartctl -A/-x (ATA oder NVMe) → {'realloc': 0, 'hours': 12345, 'health': 'PASSED', …}"""
    out: dict = {}
    tbl = parse_table(text)
    if tbl:
        out["_table"] = tbl
    for line in text.splitlines():
        m = _ATA_RX.match(line) or _ATA_X_RX.match(line)
        if m:
            k = ATA.get(int(m.group(1)))
            if k and k not in out:
                out[k] = int(m.group(2))
            continue
        m = _KV_RX.match(line)
        if m:
            k = NVME.get(m.group(1).strip().lower())
            if k and k not in out:
                v = m.group(2)
                out[k] = int(v, 16) if v.startswith("0x") else int(float(v.replace(",", "").rstrip(".") or 0))
        h = re.search(r"self-assessment test result:\s*(\w+)", line)
        if h:
            out["health"] = h.group(1).upper()
    return out


def _regress(pts: list[tuple[float, float]]) -> float | None:
    """Steigung (Einheit pro Sekunde) der Ausgleichsgeraden."""
    if len(pts) < 2:
        return None
    mx = sum(p[0] for p in pts) / len(pts)
    my = sum(p[1] for p in pts) / len(pts)
    vx = sum((p[0] - mx) ** 2 for p in pts)
    return sum((p[0] - mx) * (p[1] - my) for p in pts) / vx if vx else None


class DiskWatch:
    def __init__(self, store, smart_reader=None) -> None:
        self.store = store
        self.on_event = None
        self.smart_reader = smart_reader or self._read_smart_files
        self.f_smart = S.data_dir / "smart.json"
        self.f_wakes = S.data_dir / "wakes.json"
        self.smart_db: dict = self._load(self.f_smart, {})
        self.wakes: deque = deque(self._load(self.f_wakes, []), maxlen=300)
        self.prev_sleep: dict[str, bool] = {}
        self._t_smart = self._t_cap = self._t_fc = 0.0
        self._cap_warned: dict[str, float] = {}
        self.state: dict = {"smart": [], "smart_src": None, "sleep": [], "capacity": [], "wakes": []}

    @staticmethod
    def _load(path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    @staticmethod
    def _save(path, data) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _emit(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, "disk", msg)

    # ------------------------------------------------------------ SMART
    @staticmethod
    def _read_smart_files(devices: list[dict]) -> dict[str, dict] | None:
        base = os.path.join(S.emhttp, "smart")
        if not os.path.isdir(base):
            return None
        out = {}
        for d in devices:
            for name in (d["name"], d.get("device") or ""):
                p = os.path.join(base, name)
                if name and os.path.isfile(p):
                    try:
                        with open(p, encoding="utf-8", errors="replace") as fh:
                            out[d["name"]] = parse_smart(fh.read())
                    except OSError:
                        pass
                    break
        return out

    def _smart(self, devices: list[dict]) -> None:
        data = self.smart_reader(devices)
        self.state["smart_src"] = data is not None
        if data is None:
            self.state["smart"] = []
            return
        now, rows, changed = time.time(), [], False
        _, s_all, s_one = unraid_disk_cfg()  # fehlen die Dateien (andere Linux-Server), gilt Unraids Vorauswahl
        acks = cfg_cached(os.path.join(S.emhttp, "monitor.ini")).get("smart") or {}
        for d in devices:
            a = data.get(d["name"])
            if not a:
                continue
            a = dict(a)
            table = a.pop("_table", None)
            emitted: set[str] = set()
            key = d.get("id") or d["name"]
            rec = self.smart_db.get(key)
            if not rec:
                rec = self.smart_db[key] = {"name": d["name"], "first_ts": now, "first": a, "last_ts": now, "last": a}
                changed = True
                for k in BAD:  # schon beim ersten Blick auffällig
                    if a.get(k):
                        emitted.add(k)
                        self._emit("warn", f"{d['name']}: {a[k]} {LABEL[k]} (SMART)")  # LABEL[k] wird im f-String übersetzt
            else:
                last = rec["last"]
                for k in BAD + ("crc",):
                    if a.get(k) is not None and a[k] > (last.get(k) or 0):
                        emitted.add(k)
                        diff = a[k] - (last.get(k) or 0)
                        if k == "crc":
                            self._emit("warn", L(f"{d['name']}: {diff} neue Übertragungsfehler – SATA-Kabel oder Stecker prüfen",
                                                f"{d['name']}: {diff} new transfer errors – check the SATA cable or connector"))
                        else:
                            self._emit("crit" if k in ("pending", "offline_unc", "uncorrect", "media_err") else "warn",
                                       L(f"{d['name']} wird schlechter: +{diff} {LABEL[k]} (jetzt {a[k]})",
                                         f"{d['name']} is getting worse: +{diff} {LABEL[k]} (now {a[k]})"))
                if a.get("health") == "FAILED" and last.get("health") != "FAILED":
                    self._emit("crit", L(f"{d['name']}: SMART-Selbsttest meldet FAILED – Platte bald ersetzen",
                                        f"{d['name']}: SMART self-test reports FAILED – replace the disk soon"))
                if (a.get("wear") or 0) >= 90 > (last.get("wear") or 0):
                    self._emit("warn", L(f"{d['name']}: SSD zu {a['wear']} % abgenutzt", f"{d['name']}: SSD {a['wear']} % worn"))
                if a != last:
                    rec.update(last=a, last_ts=now, name=d["name"])
                    changed = True
            first = rec["first"]
            delta = {k: a[k] - (first.get(k) or 0) for k in BAD + ("crc",) if a.get(k) is not None and a[k] != (first.get(k) or 0)}
            bad = {k: a[k] for k in BAD if a.get(k)}
            level = ("crit" if a.get("health") == "FAILED" or a.get("pending") or a.get("offline_unc") or (a.get("wear") or 0) >= 95
                     or any(delta.get(k, 0) > 0 for k in BAD) else "warn" if bad or (a.get("wear") or 0) >= 80 or a.get("crit_warn")
                     or ("spare" in a and a["spare"] < 20) else "ok")
            # Urteil wie im Unraid-Dashboard (gleiche Attribute, gleiche Quittierung)
            own = s_one.get(d.get("id") or "")
            own = own if isinstance(own, dict) else {}
            gv = lambda k, dflt: next((v for v in (own.get(k), s_all.get(k)) if v not in (None, "", "-1")), dflt)  # noqa: E731
            events = tuple(int(x) for x in str(gv("smEvents", "")).split("|") if x.strip().isdigit()) or UNRAID_EVENTS
            named = d["name"].replace("~", "")
            verdict = smart_verdict(a, table, events, int(to_float(gv("smSelect", 0), 0) or 0),
                                    to_float(gv("smLevel", 1), 1) or 1.0, bool(acks.get(f"{named}.ack")))
            if verdict["state"] == "error" and level == "ok":
                level = "warn"
            changed |= self._notify_flags(d["name"], rec, verdict, emitted)
            rows.append({"name": d["name"], "id": d.get("id"), "type": d.get("type"), "rotational": d.get("rotational"),
                         "nvme": "wear" in a or "media_err" in a, "attrs": a, "delta": delta, "bad": bad, "level": level,
                         "verdict": verdict, "since": rec["first_ts"], "spun_down": d.get("spun_down")})
        self.state["smart"] = rows
        if changed:
            self._save(self.f_smart, self.smart_db)

    def _notify_flags(self, name: str, rec: dict, verdict: dict, emitted: set[str]) -> bool:
        """Jedes von Unraid überwachte Attribut einmal melden, erneut nur wenn der Rohwert steigt.
        In Unraid quittiert: nicht melden (Unraid hebt die Quittung selbst auf, sobald es schlechter wird)."""
        known = rec.setdefault("uflag", {})
        cur = {str(f["id"]): f for f in verdict["flags"]}
        changed = False
        for fid, f in cur.items():
            prev = known.get(fid)
            if prev is not None and f["raw"] <= prev:
                continue
            k = ID_KEY.get(f["id"])
            if not verdict["acked"] and k not in emitted:  # Verschlechterung schon oben gemeldet → nicht doppelt
                crit = f["failing"] or k in ("pending", "offline_unc", "uncorrect")
                self._emit("crit" if crit else "warn", L(f"{name}: SMART-Fehler – {flag_text(f)}", f"{name}: SMART error – {flag_text(f)}"))
            known[fid] = f["raw"]
            changed = True
        gone = [x for x in known if x not in cur]
        for fid in gone:
            del known[fid]
            changed = True
        if gone and not cur:
            self._emit("ok", L(f"{name}: SMART wieder ohne Fehler", f"{name}: SMART back to normal"))
        return changed

    # ------------------------------------------------------------ Schlafen / Aufwachen
    def _sleep(self, devices: list[dict], snap: dict) -> None:
        now = time.time()
        for d in devices:
            if not d.get("rotational") or d.get("type") == "Flash":
                continue
            s, p = bool(d.get("spun_down")), self.prev_sleep.get(d["name"])
            if p is True and not s:  # aufgewacht: wer hat gerade Platten-IO?
                by = [g["name"] for g in sorted(snap.get("groups") or [], key=lambda g: -(g["read_bps"] + g["write_bps"]))
                      if g["read_bps"] + g["write_bps"] > 20_000][:3]
                par = ((snap.get("disks") or {}).get("unraid") or {}).get("parity") or {}
                if par.get("active"):
                    by.insert(0, par.get("label") or L("Parität", "Parity"))
                self.wakes.append({"ts": round(now), "disk": d["name"], "by": by})
                self._save(self.f_wakes, list(self.wakes))
            self.prev_sleep[d["name"]] = s
        day = now - 86400
        rows = []
        for d in devices:
            if not d.get("rotational") or d.get("type") == "Flash":
                continue
            avg = self.store.avg_since(f"disk_sleep:{d['name']}", day)
            w = [x for x in self.wakes if x["disk"] == d["name"] and x["ts"] >= day]
            causes: dict[str, int] = {}
            for x in w:
                for b in x["by"] or [L("unbekannt", "unknown")]:
                    causes[b] = causes.get(b, 0) + 1
            rows.append({"name": d["name"], "asleep": bool(d.get("spun_down")), "sleep_pct": round(avg * 100, 1) if avg is not None else None,
                         "wakes": len(w), "last_wake": w[-1] if w else None,
                         "causes": sorted(causes.items(), key=lambda kv: -kv[1])[:4]})
        self.state["sleep"] = rows
        self.state["wakes"] = list(self.wakes)[-12:][::-1]

    # ------------------------------------------------------------ Speicher-Prognose
    @staticmethod
    def volumes(devices: list[dict], storage: dict | None = None) -> list[tuple[str, str, int, int]]:
        """(Schlüssel, Name, belegt, Grösse): Array als Summe der Datenplatten, Pools einzeln.
        Andere Linux-Server: die lokalen Dateisysteme aus hoststore.list_volumes()."""
        if (storage or {}).get("kind") == "linux":
            return [(v["key"], v["name"], v["used"], v["size"]) for v in storage.get("volumes") or [] if not v.get("network")]
        out, au, asz = [], 0, 0
        for d in devices:
            if not d.get("size"):
                continue
            used = d["size"] - d["free"]
            if d.get("type") == "Data":
                au, asz = au + used, asz + d["size"]
            elif d.get("type") not in ("Parity", "Flash"):
                out.append((re.sub(r"[^\w.-]", "_", d["name"]), d["name"], used, d["size"]))
        if asz:
            out.insert(0, ("array", "Array", au, asz))
        return out

    def _capacity(self, devices: list[dict], storage: dict | None = None) -> None:
        now = time.time()
        vols = self.volumes(devices, storage)
        if now - self._t_cap >= 600:  # Belegung alle 10 min merken; die Stundenwerte bleiben 5 Jahre
            self._t_cap = now
            vals = {}
            for k, _, used, size in vols:
                vals[f"cap_used:{k}"], vals[f"cap_size:{k}"] = used, size
            self.store.write_metrics(vals)
        if now - self._t_fc < 600 and self.state["capacity"]:
            return
        self._t_fc = now
        rows = []
        start = int(now - 60 * 86400)
        for k, name, used, size in vols:
            pts = [(ts, avg) for ts, _, avg, _, _ in self.store.hourly_rows([f"cap_used:{k}"], start, int(now) + 3600)]
            span = (pts[-1][0] - pts[0][0]) / 86400 if len(pts) >= 2 else 0
            row = {"key": k, "name": name, "used": used, "size": size, "pct": round(used / size * 100, 1), "since": pts[0][0] if pts else None,
                   "span_days": round(span, 1), "per_day": None, "days_left": None, "full_ts": None, "status": "collect"}
            if span >= 2 and len(pts) >= 12:
                slope = _regress(pts) or 0.0
                row["per_day"] = slope * 86400
                if row["per_day"] < 50e6:  # unter 50 MB pro Tag: wächst praktisch nicht
                    row["status"] = "flat"
                else:
                    row["days_left"] = (size - used) / row["per_day"]
                    row["full_ts"] = now + row["days_left"] * 86400
                    row["status"] = "crit" if row["days_left"] < 30 else "warn" if row["days_left"] < 90 else "ok"
                    if row["days_left"] < 60 and now - self._cap_warned.get(k, 0) > 7 * 86400:
                        self._cap_warned[k] = now
                        self._emit("warn", L(f"{name} ist in ca. {row['days_left']:.0f} Tagen voll (Zuwachs {row['per_day'] / 1e9:.1f} GB pro Tag)",
                                             f"{name} full in about {row['days_left']:.0f} days (growing {row['per_day'] / 1e9:.1f} GB per day)"))
            rows.append(row)
        self.state["capacity"] = rows

    # ------------------------------------------------------------ Takt
    def update(self, unraid: dict | None, snap: dict) -> None:
        devices = (unraid or {}).get("devices") or []
        linux = (unraid or {}).get("kind") == "linux"
        if not devices and not (linux and unraid.get("volumes")):
            return
        if not linux:  # ob eine Platte schläft, weiss nur Unraid, ohne sie anzufassen
            self._sleep(devices, snap)
        self._capacity(devices, unraid)
        if time.time() - self._t_smart >= 300:
            self._t_smart = time.time()
            try:
                self._smart(devices)
            except Exception:
                log.exception(L("SMART-Auswertung fehlgeschlagen", "SMART evaluation failed"))

    @staticmethod
    def history_values(unraid: dict | None) -> dict:
        if (unraid or {}).get("kind") == "linux":
            return {}
        return {f"disk_sleep:{d['name']}": 1 if d.get("spun_down") else 0
                for d in (unraid or {}).get("devices") or [] if d.get("rotational") and d.get("type") != "Flash"}
