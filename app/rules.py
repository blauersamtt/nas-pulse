# NAS Pulse – Monitoring für Unraid
# Copyright (C) 2026 zerokool
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Regeln „Wenn … dann … sonst …“.

Lüfter-Aktionen gelten, solange ihr Zweig aktiv ist (mehrere Regeln für denselben Lüfter: der höchste Wert gewinnt).
Nachrichten und Container-Aktionen laufen einmal beim Umschalten – nie direkt nach dem Start von NAS Pulse.
Temperatur-Bedingungen haben 2 °C Hysterese, damit nichts hin- und herspringt.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time

from .config import S
from .i18n import L, Txt

log = logging.getLogger("naspulse.rules")

METRICS = [  # key, Bezeichnung, Einheit, Art (Bezeichnung/Einheit als Txt, aufgelöst in metric_list)
    ("hdd_max", Txt("Heisseste Festplatte", "Hottest hard disk"), "°C", "temp"),
    ("ssd_max", Txt("Heisseste SSD / NVMe", "Hottest SSD / NVMe"), "°C", "temp"),
    ("cpu_temp", Txt("CPU-Temperatur", "CPU temperature"), "°C", "temp"),
    ("board_max", Txt("Mainboard (wärmster Sensor)", "Motherboard (warmest sensor)"), "°C", "temp"),
    ("cpu", Txt("CPU-Auslastung", "CPU load"), "%", "num"),
    ("spinning", Txt("Drehende Festplatten", "Spinning hard disks"), Txt("Stück", "disks"), "num"),
    ("parity", Txt("Paritätsprüfung / Rebuild läuft", "Parity check / rebuild running"), "", "bool"),
    ("hour", Txt("Uhrzeit (Stunde)", "Time of day (hour)"), Txt("Uhr", "h"), "num"),
    ("power_w", Txt("Stromverbrauch", "Power draw"), "W", "num"),
]
OPS = (">", ">=", "<", "<=", "==", "!=")
ACTIONS = ("none", "fan", "curve", "notify", "container")
CT_ACTIONS = ("stop", "start", "pause", "unpause", "restart")
DISK_RX = re.compile(r"^disk:[\w .\-]{1,40}$")
HYST = 2.0


def metrics(snap: dict) -> dict:
    m: dict = {}
    if not snap:
        return m
    ur = (snap.get("disks") or {}).get("unraid") or {}
    devs = [d for d in ur.get("devices") or [] if d.get("type") != "Flash"]
    hdd = [d["temp"] for d in devs if d.get("rotational") and d.get("temp") is not None and not d.get("spun_down")]
    ssd = [d["temp"] for d in devs if not d.get("rotational") and d.get("temp") is not None]
    sens = snap.get("sensors") or {}
    ssd += [t["temp"] for c in sens.get("chips", []) if c.get("kind") == "nvme" for t in c["temps"] if t["label"] == "Composite"]
    board = [t["temp"] for c in sens.get("chips", []) if c.get("kind") in ("board", "chipset") for t in c["temps"]]
    pw = snap.get("power") or {}
    m.update({
        "hdd_max": max(hdd) if hdd else None, "ssd_max": max(ssd) if ssd else None,
        "cpu_temp": sens.get("cpu_temp"), "board_max": max(board) if board else None,
        "cpu": (snap.get("cpu") or {}).get("total"),
        "spinning": sum(1 for d in devs if d.get("rotational") and not d.get("spun_down")),
        "parity": 1 if (ur.get("parity") or {}).get("active") else 0,
        "hour": time.localtime().tm_hour + time.localtime().tm_min / 60,
        "power_w": pw.get("total_w") or pw.get("est_total_w") or pw.get("cpu_package"),
    })
    for d in devs:
        m[f"disk:{d['name']}"] = d["temp"] if not d.get("spun_down") else None
    return m


def metric_list(m: dict) -> list[dict]:
    out = [{"key": k, "label": str(l), "unit": str(u), "kind": kd, "value": m.get(k)} for k, l, u, kd in METRICS]
    out += [{"key": k, "label": L(f"Temperatur {k[5:]}", f"Temperature {k[5:]}"), "unit": "°C", "kind": "temp", "value": v}
            for k, v in m.items() if k.startswith("disk:")]
    return out


def _kind(key: str) -> str:
    if key.startswith("disk:"):
        return "temp"
    return next((kd for k, _, _, kd in METRICS if k == key), "num")


def _num(x, lo=-1e6, hi=1e6) -> float:
    v = float(x)
    if not (lo <= v <= hi):
        raise ValueError
    return v


def _clean_action(a: dict | None, fan_ids: set[str], where: str) -> dict:
    a = a or {}
    t = a.get("type") or "none"
    if t not in ACTIONS:
        raise ValueError(L(f"{where}: unbekannte Aktion", f"{where}: unknown action"))
    if t == "none":
        return {"type": "none"}
    if t in ("fan", "curve"):
        fans = [f for f in a.get("fans") or [] if f == "*" or f in fan_ids]
        if not fans:
            raise ValueError(L(f"{where}: mindestens einen Lüfter wählen", f"{where}: choose at least one fan"))
        if t == "fan":
            return {"type": "fan", "fans": fans, "pct": _num(a.get("pct"), 0, 100)}
        m = str(a.get("m") or "")
        if not (m in {k for k, *_ in METRICS} or DISK_RX.match(m)):
            raise ValueError(L(f"{where}: Messwert für die Kurve wählen", f"{where}: choose a metric for the curve"))
        lo, hi = _num(a.get("lo"), -50, 200), _num(a.get("hi"), -50, 200)
        if hi <= lo:
            raise ValueError(L(f"{where}: der obere Wert der Kurve muss grösser sein als der untere",
                               f"{where}: the upper value of the curve must be greater than the lower one"))
        return {"type": "curve", "fans": fans, "m": m, "lo": lo, "hi": hi, "plo": _num(a.get("plo"), 0, 100), "phi": _num(a.get("phi"), 0, 100)}
    if t == "notify":
        txt = str(a.get("text") or "").strip()[:200]
        if not txt:
            raise ValueError(L(f"{where}: Text der Nachricht fehlt", f"{where}: message text is missing"))
        return {"type": "notify", "text": txt}
    name = str(a.get("name") or "").strip()[:100]
    if not re.match(r"^[\w.\-]{1,100}$", name):
        raise ValueError(L(f"{where}: Container wählen", f"{where}: choose a container"))
    act = a.get("action")
    if act not in CT_ACTIONS:
        raise ValueError(L(f"{where}: Container-Aktion wählen", f"{where}: choose a container action"))
    return {"type": "container", "name": name, "action": act}


def validate(rules: list, fan_ids: set[str]) -> list[dict]:
    if not isinstance(rules, list) or len(rules) > 40:
        raise ValueError(L("Höchstens 40 Regeln", "At most 40 rules"))
    out, ids = [], set()
    for i, r in enumerate(rules, 1):
        name = str(r.get("name") or L(f"Regel {i}", f"Rule {i}")).strip()[:60]
        rid = str(r.get("id") or "")
        if not re.match(r"^[\w\-]{1,24}$", rid) or rid in ids:
            rid = f"r{int(time.time() * 1000) % 10**9}{i}"
        ids.add(rid)
        conds = []
        for c in (r.get("conds") or [])[:6]:
            m = str(c.get("m") or "")
            if not (m in {k for k, *_ in METRICS} or DISK_RX.match(m)):
                raise ValueError(L(f"„{name}“: unbekannter Messwert", f"“{name}”: unknown metric"))
            if c.get("op") not in OPS:
                raise ValueError(L(f"„{name}“: unbekannter Vergleich", f"“{name}”: unknown comparison"))
            try:
                conds.append({"m": m, "op": c["op"], "v": _num(c.get("v"))})
            except (TypeError, ValueError):
                raise ValueError(L(f"„{name}“: Zahl in der Bedingung fehlt", f"“{name}”: number missing in the condition")) from None
        try:
            then = _clean_action(r.get("then"), fan_ids, L(f"„{name}“ (Dann)", f"“{name}” (Then)"))
            els = _clean_action(r.get("else"), fan_ids, L(f"„{name}“ (Sonst)", f"“{name}” (Else)"))
            hold = _num(r.get("hold") or 0, 0, 86400)
        except (TypeError, ValueError) as e:
            raise ValueError(str(e) if str(e) else L(f"„{name}“: ungültige Zahl", f"“{name}”: invalid number")) from None
        if then["type"] == "none" and els["type"] == "none":
            raise ValueError(L(f"„{name}“: Dann oder Sonst braucht eine Aktion", f"“{name}”: Then or Else needs an action"))
        out.append({"id": rid, "name": name, "on": bool(r.get("on", True)), "any": bool(r.get("any")),
                    "conds": conds, "then": then, "else": els, "hold": hold})
    return out


def curve(a: dict, m: dict) -> float:
    v = m.get(a["m"])
    if v is None:
        return a["plo"]
    f = max(0.0, min(1.0, (v - a["lo"]) / (a["hi"] - a["lo"])))
    return a["plo"] + (a["phi"] - a["plo"]) * f


class RuleEngine:
    def __init__(self, engine) -> None:
        self.engine = engine
        self.st: dict[str, dict] = {}

    @property
    def rules(self) -> list[dict]:
        return self.engine.fans.cfg.get("rules") or []

    def reset(self) -> None:
        self.st.clear()

    def _cond(self, c: dict, m: dict, active: bool) -> bool:
        v = m.get(c["m"])
        if v is None:
            return False
        t, op = c["v"], c["op"]
        if active and _kind(c["m"]) == "temp":
            t = t - HYST if op in (">", ">=") else t + HYST if op in ("<", "<=") else t
        return {">": v > t, ">=": v >= t, "<": v < t, "<=": v <= t, "==": abs(v - t) < 1e-6, "!=": abs(v - t) >= 1e-6}[op]

    def evaluate(self, m: dict) -> dict[str, list[tuple[float, str]]]:
        now = time.time()
        demands: dict[str, list[tuple[float, str]]] = {}
        managed = self.engine.fans.managed_ids()
        for r in self.rules:
            st = self.st.setdefault(r["id"], {"active": None, "pending": None, "since": now, "error": None, "last": None})
            if not r.get("on", True):
                st.update(active=None, pending=None)
                continue
            act = bool(st["active"])
            res = [self._cond(c, m, act) for c in r["conds"]]
            raw = True if not res else (any(res) if r.get("any") else all(res))
            if st["active"] is None:
                st.update(active=raw, since=now, pending=None)
            elif raw != st["active"]:
                st["pending"] = st["pending"] or now
                if now - st["pending"] >= r.get("hold", 0):
                    st.update(active=raw, since=now, pending=None)
                    self._fire(r, r["then"] if raw else r["else"], st)
            else:
                st["pending"] = None
            branch = r["then"] if st["active"] else r["else"]
            if branch["type"] in ("fan", "curve"):
                pct = branch["pct"] if branch["type"] == "fan" else curve(branch, m)
                for fid in (managed if "*" in branch["fans"] else branch["fans"]):
                    demands.setdefault(fid, []).append((pct, r["name"]))
        return demands

    def _fire(self, r: dict, a: dict, st: dict) -> None:
        if a["type"] not in ("notify", "container"):
            return
        st["last"] = time.time()
        with contextlib.suppress(RuntimeError):
            asyncio.get_running_loop().create_task(self._run(r, a, st))

    async def _run(self, r: dict, a: dict, st: dict) -> None:
        e = self.engine
        try:
            if a["type"] == "notify":
                e.event("warn", "rule", f"{r['name']}: {a['text']}")
            else:
                if not S.allow_actions:
                    raise RuntimeError(L("Eingriffe sind ausgeschaltet (Einstellungen → Eingriffe)", "Actions are turned off (Settings → Actions)"))
                msg = await e.container_do(a["name"], a["action"])
                if msg:
                    e.store.add_event("info", "audit", L(f"Regel „{r['name']}“: Container {a['name']} {msg}",
                                                          f"Rule “{r['name']}”: container {a['name']} {msg}"))
            st["error"] = None
        except Exception as ex:  # noqa: BLE001
            st["error"] = str(ex)
            e.event("warn", "rule", L(f"Regel „{r['name']}“ fehlgeschlagen: {ex}", f"Rule “{r['name']}” failed: {ex}"))

    def view(self) -> list[dict]:
        return [{"id": r["id"], "active": self.st.get(r["id"], {}).get("active"), "since": self.st.get(r["id"], {}).get("since"),
                 "pending": self.st.get(r["id"], {}).get("pending"), "error": self.st.get(r["id"], {}).get("error"),
                 "last": self.st.get(r["id"], {}).get("last")} for r in self.rules]
