# NAS Pulse – Monitoring für Unraid
# Copyright (C) 2026 zerokool
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lüfter auslesen und steuern über die PWM-Ausgänge des Mainboard-Chips (hwmon).

Sicherheitsnetz:
- Nichts wird gesteuert, bevor die Steuerung eingeschaltet und der Lüfter einzeln übernommen ist.
  Ausnahme: „Von Hand“ stellt auf Knopfdruck alle Lüfter auf einen festen Wert, bis man es beendet.
- Vor der Übernahme merkt sich NAS Pulse den Originalzustand (pwmN_enable / pwmN) und gibt ihn
  beim Ausschalten, beim Beenden des Containers und nach einem Absturz beim nächsten Start zurück.
- Notbremse: Erreicht eine Platte, SSD oder CPU die Alarmgrenze, laufen alle gesteuerten Lüfter mit 100 %.
- Nie unter das eingestellte Minimum; nach unten nur langsam, nach oben sofort.
- Dreht ein gesteuerter Lüfter nicht, obwohl er soll, gibt es eine Meldung und er läuft auf 100 %.
- Ändert ein anderes Programm (z. B. Dynamix Auto Fan Control) den Wert, gibt NAS Pulse den Lüfter ab.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import glob
import json
import logging
import os
import random
import re
import threading
import time
from pathlib import Path

from .config import S
from .i18n import L, Txt, tr
from .util import read, read_int

log = logging.getLogger("naspulse.fans")

SKIP_CHIPS = re.compile(r"^(amdgpu|nouveau|radeon|i915|xe|nvme|drivetemp|coretemp|k10temp)")
# pwmN_enable -> mode_key (die Oberfläche vergleicht mode_key, "mode" ist nur die Anzeige)
MODE_KEY = {0: "full", 1: "manual", 2: "auto", 3: "auto", 4: "auto", 5: "auto"}
MODE_LABEL = {"np": Txt("NAS Pulse", "NAS Pulse"), "full": Txt("volle Drehzahl", "full speed"),
              "manual": Txt("manuell", "manual"), "auto": Txt("automatisch", "automatic"),
              "unknown": Txt("unbekannt", "unknown")}
MODE = {en: MODE_LABEL[k] for en, k in MODE_KEY.items()}
STEP_DOWN = 2.0       # % pro Takt nach unten (Takt ≈ 2 s)
CALIB_STEPS = (100, 75, 55, 40, 30, 22, 15, 10)


def _write(path: str, value: int) -> None:
    with open(path, "w") as f:
        f.write(str(int(value)))


def discover(sysroot: str) -> list[dict]:
    """Alle PWM-Kanäle aller Hardware-Monitore. id = Chipname/pwmN (hwmon-Nummern wechseln beim Booten)."""
    out, seen = [], {}
    for hw in sorted(glob.glob(f"{sysroot}/class/hwmon/hwmon*")):
        chip = read(f"{hw}/name") or os.path.basename(hw)
        if SKIP_CHIPS.match(chip):
            continue
        try:
            idxs = sorted(int(m.group(1)) for f in os.listdir(hw) if (m := re.match(r"^pwm(\d+)$", f)))
        except OSError:
            continue
        if not idxs:
            continue
        seen[chip] = seen.get(chip, 0) + 1
        key = chip if seen[chip] == 1 else f"{chip}-{seen[chip]}"
        for i in idxs:
            p = f"{hw}/pwm{i}"
            en = f"{hw}/pwm{i}_enable"
            fan = f"{hw}/fan{i}_input"
            out.append({"id": f"{key}/pwm{i}", "chip": chip, "idx": i, "pwm_path": p,
                        "enable_path": en if os.path.exists(en) else None,
                        "fan_path": fan if os.path.exists(fan) else None,
                        "label": read(f"{hw}/fan{i}_label") or Txt(f"Lüfter {i}", f"Fan {i}"),
                        "writable": os.access(p, os.W_OK)})
    return out


DEMO_CH = [("CPU_FAN", 1, 1850), ("SYS_FAN1", 2, 1400), ("SYS_FAN2", 3, 1400), ("SYS_FAN3", 4, 0)]


class FanControl:
    def __init__(self, demo: bool = False) -> None:
        self.demo = demo
        self.file = S.data_dir / "fans.json"
        self.cfg = {"enabled": False, "fans": {}, "rules": [], "orig": {}}
        with contextlib.suppress(Exception):
            self.cfg.update(json.loads(self.file.read_text()))
        if demo and not self.file.exists():
            self._demo_cfg()
        self.on_event = None
        self.channels: list[dict] = []
        self.cur: dict[str, float] = {}        # zuletzt gesetzter Wert in %
        self.written: dict[str, int] = {}      # zuletzt geschriebener PWM-Rohwert
        self.stall: dict[str, int] = {}
        self.foreign: dict[str, list[float]] = {}
        self.errors: dict[str, Txt] = {}  # Vergleiche intern über den deutschen Text (_err)
        self.info: dict[str, tuple[float, str | Txt]] = {}  # id -> (Ziel, Grund)
        self.calibrating: str | None = None
        self.emergency: str | None = None
        # Von Hand: {"pct", "minutes"}. Ohne Zeitlimit steht es auch in fans.json und gilt nach einem Neustart weiter.
        man = self.cfg.get("manual")
        self._man: dict | None = {"pct": float(man["pct"]), "minutes": None} if isinstance(man, dict) and man.get("pct") else None
        self._man_end: float | None = None     # time.monotonic(), damit eine Zeitumstellung nichts verlängert
        self._man_skip: set[str] = set()       # von Hand abgegeben, weil ein anderes Programm sie steuert
        self._lock = threading.RLock()         # Takt und API laufen in verschiedenen Threads
        self._closed = False
        self.sim = {f"nct6798/pwm{i}": {"pct": 45.0, "enable": 5, "max": mx} for _, i, mx in DEMO_CH}
        self._scan_ts = 0.0
        self.scan()
        if not self.cfg["enabled"] and not self._man and self.cfg.get("orig"):  # nach Absturz: dem BIOS zurückgeben
            self.release_all()
        self._state: dict = {}
        self._build_state()

    @property
    def state(self) -> dict:
        """Zustand für API/Live-Daten – Txt-Texte in der aktuellen Sprache aufgelöst."""
        return tr(self._state)

    def _err(self, fid: str) -> str:
        """Fehler eines Lüfters als deutscher Text – nur für interne Vergleiche."""
        e = self.errors.get(fid)
        return e[0] if e else ""

    # ------------------------------------------------------------------ Grundlagen
    def _demo_cfg(self) -> None:
        # Demo-Daten: werden einmal in fans.json geschrieben, daher in der Sprache beim ersten Start
        self.cfg.update({
            "enabled": True,
            "fans": {"nct6798/pwm2": {"name": L("Platten vorne", "Front disks"), "managed": True, "min_pct": 25, "base_pct": 35},
                     "nct6798/pwm3": {"name": L("Platten hinten", "Rear disks"), "managed": True, "min_pct": 25, "base_pct": 35}},
            "rules": [
                {"id": "r1", "name": L("Platten-Kurve", "Disk curve"), "on": True, "any": False, "conds": [], "hold": 0,
                 "then": {"type": "curve", "fans": ["nct6798/pwm2", "nct6798/pwm3"], "m": "hdd_max", "lo": 35, "hi": 45, "plo": 30, "phi": 100},
                 "else": {"type": "none"}},
                {"id": "r2", "name": L("Paritätsprüfung", "Parity check"), "on": True, "any": False, "conds": [{"m": "parity", "op": "==", "v": 1}], "hold": 0,
                 "then": {"type": "fan", "fans": ["*"], "pct": 70}, "else": {"type": "none"}},
                {"id": "r3", "name": L("Tdarr bei Hitze pausieren", "Pause Tdarr when hot"), "on": True, "any": False, "conds": [{"m": "hdd_max", "op": ">=", "v": 48}], "hold": 120,
                 "then": {"type": "container", "name": "tdarr", "action": "pause"}, "else": {"type": "container", "name": "tdarr", "action": "unpause"}},
                {"id": "r4", "name": L("Nachtruhe", "Quiet hours"), "on": False, "any": True, "conds": [{"m": "hour", "op": ">=", "v": 22}, {"m": "hour", "op": "<", "v": 7}], "hold": 0,
                 "then": {"type": "notify", "text": L("Nachtruhe beginnt", "Quiet hours start")}, "else": {"type": "none"}},
            ],
        })

    def save(self) -> None:
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=1))
        tmp.replace(self.file)

    def _event(self, level: str, msg: str) -> None:
        if self.on_event:
            self.on_event(level, "fans", msg)

    def scan(self) -> None:
        if self.demo:
            self.channels = [{"id": f"nct6798/pwm{i}", "chip": "nct6798", "idx": i, "label": lbl, "writable": True,
                              "fan_path": "sim", "enable_path": "sim", "pwm_path": "sim"} for lbl, i, _ in DEMO_CH]
        else:
            self.channels = discover(S.sys)
        self._scan_ts = time.time()

    def ch(self, fid: str) -> dict | None:
        return next((c for c in self.channels if c["id"] == fid), None)

    def fcfg(self, fid: str) -> dict:
        c = self.cfg["fans"].get(fid) or {}
        return {"name": c.get("name") or "", "managed": bool(c.get("managed")), "min_pct": float(c.get("min_pct", 30)),
                "base_pct": float(c.get("base_pct", 50)), "calib": c.get("calib")}

    def name(self, fid: str) -> str:
        ch = self.ch(fid)
        return self.fcfg(fid)["name"] or str(ch["label"] if ch else fid)

    def title(self, fid: str) -> str:
        n = self.name(fid)
        return n if n.lower().startswith(("lüfter", "fan")) else L(f"Lüfter „{n}“", f"Fan “{n}”")

    def managed_ids(self) -> list[str]:
        return [c["id"] for c in self.channels if self.fcfg(c["id"])["managed"] and c["writable"]]

    # ------------------------------------------------------------------ Hardware
    def read_ch(self, ch: dict) -> tuple[int | None, int | None, int | None]:
        """(pwm 0–255, enable-Modus, Drehzahl)"""
        if self.demo:
            s = self.sim[ch["id"]]
            mx = s["max"]
            rpm = 0 if not mx or s["pct"] < 18 else int(mx * (0.25 + 0.75 * s["pct"] / 100) + random.uniform(-15, 15))
            return round(s["pct"] * 2.55), s["enable"], rpm
        return (read_int(ch["pwm_path"]), read_int(ch["enable_path"]) if ch["enable_path"] else None,
                read_int(ch["fan_path"]) if ch["fan_path"] else None)

    def _set(self, ch: dict, pct: float) -> None:
        raw = max(0, min(255, round(pct * 2.55)))
        if self.demo:
            self.sim[ch["id"]].update(pct=pct, enable=0 if raw == 255 else 1)  # wie der echte nct6775
        else:
            if ch["enable_path"] and read_int(ch["enable_path"]) != 1:
                _write(ch["enable_path"], 1)
            _write(ch["pwm_path"], raw)
        self.written[ch["id"]] = raw

    def take(self, ch: dict) -> None:
        if ch["id"] in self.cfg["orig"]:
            return
        pwm, en, _ = self.read_ch(ch)
        self.cfg["orig"][ch["id"]] = {"pwm": pwm, "enable": en}
        self.save()

    def release(self, fid: str, why: str = "") -> None:
        orig = self.cfg["orig"].pop(fid, None)
        self.cur.pop(fid, None)
        self.written.pop(fid, None)
        ch = self.ch(fid)
        err = None
        if orig and ch:
            if self.demo:
                self.sim[fid].update(enable=orig.get("enable") or 5, pct=(orig.get("pwm") or 115) / 2.55)
            else:
                err = self.give_back(ch, orig)
        self.save()
        if err:
            self._event("crit", L(f"{self.title(fid)} konnte nicht ans BIOS zurück ({err}) – läuft sicherheitshalber mit 100 %. "
                                  "Unter Lüfter & Regeln → „Ans BIOS“ erneut versuchen.",
                                  f"{self.title(fid)} could not be handed back to the BIOS ({err}) – running at 100 % to be safe. "
                                  "Try again under Fans & rules → “Back to BIOS”."))
        elif why:
            self._event("warn", L(f"{self.title(fid)} wieder dem BIOS übergeben: {why}",
                                  f"{self.title(fid)} handed back to the BIOS: {why}"))

    def _fix_trip_points(self, ch: dict) -> bool:
        """nct6775 & Co. schalten nur in die BIOS-Kurve (SmartFan IV), wenn deren Punkte aufsteigen.
        Manche BIOS lassen den letzten (kritischen) Punkt tiefer stehen – dann lehnt der Treiber ab.
        Korrigiert wird nur dieser letzte Punkt, und zwar nach oben (volle Drehzahl bei kritischer Temperatur)."""
        base, pts, i = ch["pwm_path"], [], 1
        while os.path.exists(f"{base}_auto_point{i}_pwm") and os.path.exists(f"{base}_auto_point{i}_temp"):
            pwm, temp = read_int(f"{base}_auto_point{i}_pwm"), read_int(f"{base}_auto_point{i}_temp")
            if pwm is None or temp is None:
                return False
            pts.append((i, pwm, temp))
            i += 1
        if len(pts) < 2:
            return False
        body, (last, lpwm, ltemp), (_, ppwm, ptemp) = pts[:-1], pts[-1], pts[-2]
        if any(a[1] > b[1] or a[2] > b[2] for a, b in zip(body, body[1:])):
            return False  # die eigentliche Kurve ist schief – daran ändert NAS Pulse nichts
        changed = False
        try:
            if ltemp < ptemp:
                _write(f"{base}_auto_point{last}_temp", ptemp)
                changed = True
            if lpwm < ppwm:
                _write(f"{base}_auto_point{last}_pwm", 255)
                changed = True
        except OSError:
            return False
        if changed:
            log.info(L("Lüfter %s: kritischen Kurvenpunkt angehoben, damit der Treiber die BIOS-Kurve annimmt",
                       "Fan %s: raised the critical curve point so the driver accepts the BIOS curve"), ch["id"])
        return changed

    def give_back(self, ch: dict, orig: dict) -> str | None:
        """Ursprünglichen Modus zurückschreiben. None = geklappt, sonst Fehlertext (Lüfter läuft dann mit 100 %).
        Achtung: der Treiber meldet «manuell mit 255» als Modus 0 – darum wird 0/1 nur exakt so wiederhergestellt."""
        en, pwm = orig.get("enable"), orig.get("pwm")
        try:
            if not ch["enable_path"] or en is None:
                if pwm is not None:
                    _write(ch["pwm_path"], pwm)
                return None
            if en in (0, 1):  # war schon im BIOS fest eingestellt (z. B. Pumpe auf voller Drehzahl)
                if en == 1 and pwm is not None:
                    _write(ch["pwm_path"], pwm)
                _write(ch["enable_path"], en)
                return None
            try:
                _write(ch["enable_path"], en)
            except OSError as e:
                if e.errno != errno.EINVAL or not self._fix_trip_points(ch):
                    raise
                _write(ch["enable_path"], en)
            now = read_int(ch["enable_path"])
            if now is not None and now < 2:
                raise OSError(errno.EIO, L(f"Treiber blieb bei Modus {now}", f"driver stayed in mode {now}"))
            return None
        except OSError as e:
            log.warning(L("Lüfter %s zurückgeben fehlgeschlagen: %s", "Handing back fan %s failed: %s"), ch["id"], e)
            with contextlib.suppress(OSError):  # lieber volle Drehzahl als stehen
                if ch["enable_path"]:
                    _write(ch["enable_path"], 1)
                _write(ch["pwm_path"], 255)
            return (L("Treiber lehnt die BIOS-Kurve ab", "driver rejects the BIOS curve") if e.errno == errno.EINVAL
                    else (e.strerror or str(e)))

    def to_bios(self, fid: str) -> str | None:
        """Von Hand: einen nicht gesteuerten Lüfter (manuell/volle Drehzahl) zurück auf die BIOS-Kurve.
        Python vergleicht hier keine Modus-Texte – entschieden wird über cfg["orig"]/enabled."""
        ch = self.ch(fid)
        if not ch or not ch["writable"] or not ch["enable_path"]:
            return L("Lüfter nicht steuerbar", "Fan can't be controlled")
        if self._man:
            return L("Die Leistung ist von Hand eingestellt – zuerst beenden", "Fan power is set manually – stop that first")
        if fid in self.cfg["orig"] and self.cfg["enabled"]:
            return L("NAS Pulse steuert diesen Lüfter – erst dort abwählen", "NAS Pulse controls this fan – turn that off first")
        self.cfg["orig"].pop(fid, None)
        if self.demo:
            self.sim[fid].update(enable=5)
            err = None
        else:
            err = self.give_back(ch, {"enable": 5})
        self.save()
        self._build_state()
        self._event("warn" if err else "info", f"{self.title(fid)}: " + (
            L(f"BIOS-Kurve nicht möglich ({err})", f"BIOS curve not possible ({err})") if err
            else L("wieder auf der BIOS-Kurve", "back on the BIOS curve")))
        return err

    def release_all(self) -> None:
        for fid in list(self.cfg.get("orig") or {}):
            self.release(fid)

    def shutdown(self) -> None:
        """Beim Beenden: alles dem BIOS zurückgeben; ein noch laufender Takt darf danach nichts mehr übernehmen."""
        with self._lock:
            self._closed = True
            self.release_all()

    # ------------------------------------------------------------------ Takt
    def _emergency(self, m: dict) -> Txt | None:
        """Ab der Alarmgrenze; aufgehoben erst 3 °C darunter, damit nichts hin- und herspringt."""
        off = 3.0 if self.emergency else 0.0

        def ge(k, lim):
            v = m.get(k)
            return v is not None and v >= lim - off
        if ge("hdd_max", S.t_disk_temp):
            return Txt(f"Festplatte {m['hdd_max']:.0f} °C (Alarmgrenze {S.t_disk_temp:.0f} °C)",
                       f"Hard disk {m['hdd_max']:.0f} °C (alert limit {S.t_disk_temp:.0f} °C)")
        if ge("ssd_max", S.t_nvme_temp):
            return Txt(f"SSD {m['ssd_max']:.0f} °C (Alarmgrenze {S.t_nvme_temp:.0f} °C)",
                       f"SSD {m['ssd_max']:.0f} °C (alert limit {S.t_nvme_temp:.0f} °C)")
        if ge("cpu_temp", S.t_cpu_temp):
            return Txt(f"CPU {m['cpu_temp']:.0f} °C (Alarmgrenze {S.t_cpu_temp:.0f} °C)",
                       f"CPU {m['cpu_temp']:.0f} °C (alert limit {S.t_cpu_temp:.0f} °C)")
        return None

    # ------------------------------------------------------------------ Von Hand
    def manual_start(self, pct: float, minutes: int | None = None, who: str = "") -> None:
        """Alle beschreibbaren Lüfter fest auf pct – auch nicht ausgewählte und auch bei ausgeschalteter Steuerung.
        Regeln und Grundwert ruhen so lange; Notbremse und Minimum gelten weiter. minutes=None: bis man es beendet."""
        with self._lock:
            self._man = {"pct": float(pct), "minutes": minutes}
            self._man_end = time.monotonic() + minutes * 60 if minutes else None
            self._man_skip.clear()
            self.cfg.pop("manual", None)
            if not minutes:
                self.cfg["manual"] = {"pct": float(pct)}
            for c in self.channels:
                if self._err(c["id"]).startswith("ein anderes Programm"):
                    self.forget(c["id"])
            self.save()
        dur = "" if not minutes else f" ({minutes // 60} h)" if minutes % 60 == 0 else f" ({minutes} min)"
        self._event("info", L(f"Lüfter von Hand auf {pct:.0f} % gestellt{dur}{who}", f"Fans manually set to {pct:.0f} %{dur}{who}"))

    def manual_stop(self) -> None:
        with self._lock:
            if not self._man:
                return
            self._man = self._man_end = None
            self._man_skip.clear()
            self.cfg.pop("manual", None)
            self.save()
        self._event("info", L("Handsteuerung beendet – die Lüfter laufen wieder wie vorher",
                              "Manual control ended – the fans run as before again"))

    def forget(self, fid: str) -> None:
        """Neuer Versuch mit einem Lüfter: alte Fehler und Treffer eines fremden Programms vergessen."""
        self.errors.pop(fid, None)
        self.foreign.pop(fid, None)

    def tick(self, m: dict, demands: dict[str, list[tuple[float, str]]]) -> None:
        with self._lock:
            if not self._closed:
                self._tick(m, demands)

    def _tick(self, m: dict, demands: dict[str, list[tuple[float, str]]]) -> None:
        if time.time() - self._scan_ts > 120:
            self.scan()
        if self._man_end is not None and time.monotonic() >= self._man_end:
            self.manual_stop()
        man = self._man
        managed = set(self.managed_ids()) if self.cfg["enabled"] else set()
        active = managed | ({c["id"] for c in self.channels if c["writable"]} - self._man_skip if man else set())
        em = self._emergency(m) if self.cfg["enabled"] or man else None
        if not self.cfg["enabled"] and not man:
            self.emergency = None
        elif em and not self.emergency:
            self._event("crit", L(f"Notbremse: {em} – alle gesteuerten Lüfter auf 100 %",
                                  f"Emergency brake: {em} – all controlled fans at 100 %"))
        elif self.emergency and not em:
            self._event("info", L("Notbremse aufgehoben – die Lüfter laufen wieder wie vorher",
                                  "Emergency brake lifted – the fans run as before again"))
        self.emergency = em
        for fid in list(self.cfg.get("orig") or {}):  # nicht (mehr) gesteuerte Lüfter zurückgeben
            if fid not in active and fid != self.calibrating:
                self.release(fid)
        for fid in active:
            if fid == self.calibrating:
                continue
            ch, fc = self.ch(fid), self.fcfg(fid)
            dm = demands.get(fid) or []
            target, why = max(dm, key=lambda x: x[0]) if dm else (fc["base_pct"], Txt("Grundwert", "base value"))
            if man:
                target, why = man["pct"], Txt("von Hand", "manual")
                if not fc["managed"] and (self.cfg["orig"].get(fid) or {"enable": self.read_ch(ch)[1]}).get("enable") == 0:
                    # im BIOS fest auf voller Drehzahl (oft eine Pumpe) und nicht ausgewählt: nicht drosseln
                    target, why = 100.0, Txt("im BIOS fest auf 100 % – bleibt so", "fixed at 100 % in the BIOS – left as is")
            if em:
                target, why = 100.0, Txt("Notbremse", "emergency brake")
            if self._err(fid).startswith("dreht nicht"):
                target, why = 100.0, Txt("Lüfter dreht nicht – zur Sicherheit 100 %", "fan not spinning – 100 % to be safe")
            target = max(fc["min_pct"], min(100.0, float(target)))
            cur = self.cur.get(fid)
            cur = target if man or cur is None or target >= cur else max(target, cur - STEP_DOWN)
            try:
                self.take(ch)
                pwm_now, en_now, rpm = self.read_ch(ch)
                last = self.written.get(fid)
                # nct6775 meldet «manuell mit 255» als Modus 0 – bei 100 % ist das unser eigener Wert, kein fremder
                ours = en_now in (None, 1) or (en_now == 0 and last == 255)
                if last is not None and pwm_now is not None and (abs(pwm_now - last) > 12 or not ours):
                    hits = [t for t in self.foreign.get(fid, []) if time.time() - t < 600] + [time.time()]
                    self.foreign[fid] = hits
                    if len(hits) >= 3:
                        if fid in managed:
                            self.cfg["fans"].setdefault(fid, {})["managed"] = False
                        self._man_skip.add(fid)
                        self.errors[fid] = Txt("ein anderes Programm oder das BIOS steuert diesen Lüfter",
                                               "another program or the BIOS controls this fan")
                        self.release(fid, L("ein anderes Programm (z. B. Dynamix Auto Fan Control) oder das BIOS ändert den Wert ebenfalls",
                                            "another program (e.g. Dynamix Auto Fan Control) or the BIOS is changing the value too"))
                        continue
                self._set(ch, cur)
                self.cur[fid] = cur
                self.info[fid] = (round(target), why)
                if self._err(fid).startswith("Schreiben"):
                    self.errors.pop(fid, None)
            except OSError as e:
                if not self._err(fid).startswith("Schreiben"):
                    self._event("warn", L(f"{self.title(fid)}: Schreiben nicht möglich ({e.strerror or e})",
                                          f"{self.title(fid)}: can't write ({e.strerror or e})"))
                self.errors[fid] = Txt(f"Schreiben nicht möglich: {e.strerror or e}", f"Can't write: {e.strerror or e}")
                continue
            # Stillstand erkennen – nur bei ausgewählten Lüftern, an den übrigen Anschlüssen steckt oft gar keiner
            if fid in managed and ch["fan_path"] and rpm is not None:
                if rpm == 0 and cur >= max(fc["min_pct"], 30) and not (fc["calib"] and fc["calib"].get("spin") is None):
                    self.stall[fid] = self.stall.get(fid, 0) + 1
                    if self.stall[fid] == 4:
                        self.errors[fid] = Txt("dreht nicht", "not spinning")
                        self._event("crit", L(f"{self.title(fid)} dreht nicht, obwohl {cur:.0f} % eingestellt sind – Kabel und Lüfter prüfen",
                                              f"{self.title(fid)} is not spinning although it is set to {cur:.0f} % – check the cable and fan"))
                elif rpm > 0:
                    if self._err(fid) == "dreht nicht":
                        self._event("info", L(f"{self.title(fid)} dreht wieder ({rpm} U/min)",
                                              f"{self.title(fid)} is spinning again ({rpm} RPM)"))
                        self.errors.pop(fid, None)
                    self.stall[fid] = 0
        self._build_state()

    # ------------------------------------------------------------------ Ausmessen
    async def calibrate(self, fid: str, metrics) -> dict:
        ch = self.ch(fid)
        if not ch or not ch["writable"]:
            raise RuntimeError(L("Lüfter nicht steuerbar", "Fan can't be controlled"))
        if self.calibrating:
            raise RuntimeError(L("Es wird schon ein Lüfter gemessen", "A fan is already being measured"))
        self.calibrating = fid
        was_managed = fid in self.cfg["orig"]
        pts = []
        try:
            self.take(ch)
            for pct in CALIB_STEPS:
                if self._emergency(metrics()):
                    raise RuntimeError(L("abgebrochen – Notbremse (zu heiss)", "aborted – emergency brake (too hot)"))
                self._set(ch, pct)
                await asyncio.sleep(1 if self.demo else 6)
                pts.append([pct, self.read_ch(ch)[2]])
            self._set(ch, 100)
        finally:
            self.calibrating = None
            if not was_managed and not self.fcfg(fid)["managed"]:
                self.release(fid)
            else:
                self.cur[fid] = 100.0
        has_rpm = any(r is not None for _, r in pts)
        spin = min((p for p, r in pts if r), default=None) if has_rpm else None
        res = {"ts": time.time(), "points": pts, "spin": spin, "max_rpm": max((r or 0 for _, r in pts), default=0)}
        self.cfg["fans"].setdefault(fid, {})["calib"] = res
        self.save()
        self._event("info", L(f"{self.title(fid)} gemessen: ", f"{self.title(fid)} measured: ") + (
            L(f"dreht ab {spin} %, maximal {res['max_rpm']} U/min", f"spins from {spin} %, max {res['max_rpm']} RPM") if spin else
            L("keine Drehzahl messbar (Lüfter an diesem Anschluss? Drehzahl an anderem Kanal?)",
              "no RPM measurable (is a fan on this header? RPM on another channel?)")))
        self._build_state()
        return res

    # ------------------------------------------------------------------ Anzeige
    def autofan(self) -> bool:
        txt = read(str(Path(S.boot_config) / "plugins/dynamix.system.autofan/fan.cfg")) or ""
        return 'service="1"' in txt

    def driver_hint(self) -> dict:
        """Welcher Sensor-Treiber passt? Den Super-I/O-Chip kann der Container nicht sicher abfragen, daher nach Hersteller."""
        root = Path(S.sys)
        vendor = (read(root / "class/dmi/id/board_vendor") or "").strip()
        board = (read(root / "class/dmi/id/board_name") or "").strip()
        loaded = [m for m in ("nct6775", "nct6683", "it87") if (root / "module" / m).exists()]
        if self.demo:
            vendor, board, loaded = "ASUSTeK COMPUTER INC.", "PRIME Z690-P", []
        drv = "it87" if re.search(r"gigabyte", vendor, re.I) else "nct6775"
        from .hoststore import host_kind
        unraid = bool(self.demo) or host_kind() == "unraid"
        return {"vendor": vendor, "board": board, "driver": drv, "loaded": loaded, "unraid": unraid,
                "cmd": f"modprobe {drv}" if unraid else f"sudo modprobe {drv}",
                "persist": f"grep -q 'modprobe {drv}' /boot/config/go || echo 'modprobe {drv}' >> /boot/config/go" if unraid
                else f"echo {drv} | sudo tee /etc/modules-load.d/nas-pulse.conf"}

    def _build_state(self) -> None:
        fans = []
        for ch in self.channels:
            pwm, en, rpm = self.read_ch(ch)
            fc = self.fcfg(ch["id"])
            ours = ch["id"] in self.cfg.get("orig", {}) and bool(self.cfg["enabled"] or self._man)
            tgt = self.info.get(ch["id"]) if ours else None
            mkey = "np" if ours else MODE_KEY.get(en, "unknown")
            fans.append({"id": ch["id"], "label": ch["label"], "chip": ch["chip"], "idx": ch["idx"], "name": fc["name"],
                         "managed": fc["managed"], "min_pct": fc["min_pct"], "base_pct": fc["base_pct"], "calib": fc["calib"],
                         "writable": ch["writable"], "has_rpm": bool(ch["fan_path"]), "rpm": rpm,
                         "pct": round(pwm / 2.55) if pwm is not None else None,
                         "mode_key": mkey, "mode": MODE_LABEL[mkey],
                         "target": tgt[0] if tgt else None, "why": tgt[1] if tgt else None,
                         "error": self.errors.get(ch["id"]), "calibrating": self.calibrating == ch["id"]})
        writable = any(c["writable"] for c in self.channels)
        reason = None
        if not self.channels:
            reason = "nochip"
        elif not writable:
            reason = "readonly"
        self._state = {"available": bool(self.channels), "writable": writable, "reason": reason, "enabled": self.cfg["enabled"],
                      "driver": self.driver_hint() if reason == "nochip" else None,
                      "autofan": False if self.demo else self.autofan(), "emergency": self.emergency, "fans": fans,
                      "manual": {**self._man, "left": max(0, round(self._man_end - time.monotonic())) if self._man_end else None}
                      if self._man else None,
                      "limits": {"disk": S.t_disk_temp, "nvme": S.t_nvme_temp, "cpu": S.t_cpu_temp}}

    def patch_sensors(self, sens: dict) -> None:
        """Demo: die simulierten Drehzahlen auch in den Sensorwerten zeigen."""
        if not self.demo:
            return
        by = {f["label"]: f for f in self.state.get("fans", [])}
        for f in sens.get("fans", []):
            if f["label"] in by and by[f["label"]]["rpm"] is not None:
                f["rpm"] = by[f["label"]]["rpm"]
