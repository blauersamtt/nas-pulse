# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Zentrale Einstellungen.

Startwerte kommen aus Umgebungsvariablen (Unraid-Template). Die meisten lassen sich zusätzlich
in der Oberfläche ändern; diese Werte liegen in /config/settings.json und haben Vorrang.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
from pathlib import Path

from .i18n import _DE_TZ, Txt, norm, tr

log = logging.getLogger("naspulse")


def _env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def _first_existing(*paths: str) -> str:
    for p in paths:
        if p and os.path.exists(p):
            return p
    return paths[0]


def _err(de: str, en: str) -> ValueError:
    """Fehler mit Text in beiden Sprachen. str(e) löst ihn erst bei der Ausgabe auf – beim Laden der
    Einstellungen gibt es S noch nicht, L() ginge dort nicht."""
    return ValueError(Txt(de, en))


def _url(v: str) -> str:
    if v and not v.startswith(("http://", "https://")):
        raise _err("muss mit http:// oder https:// beginnen", "must start with http:// or https://")
    return v


def mask(v: str) -> str:
    """Gespeicherter Schlüssel → Platzhalter für die Oberfläche (letzte 4 Zeichen sichtbar)."""
    return f"••••••••{v[-4:]}" if v else ""


def _hostport(v: str) -> str:
    if v and (":" not in v or not v.rsplit(":", 1)[1].isdigit()):
        raise _err("Format Host:Port, z. B. 127.0.0.1:3551", "format host:port, e.g. 127.0.0.1:3551")
    return v


# In der Oberfläche änderbare Einstellungen. Alles hier wird bei jeder Verwendung frisch gelesen,
# Änderungen wirken also sofort. Pfade, Port und Demo-Modus bleiben dem Container vorbehalten.
FIELDS: list[dict] = [
    {"key": "lang", "env": "NP_LANG", "group": "ui", "label": Txt("Sprache", "Language"), "type": "select",
     "options": [["", Txt("Automatisch (Browser)", "Automatic (browser)")], ["de", "Deutsch"], ["en", "English"]],
     "help": Txt("Automatisch: Sprache des Browsers. Meldungen und Benachrichtigungen kommen in der Sprache, mit der NAS Pulse zuletzt geöffnet wurde",
                 "Automatic: the browser's language. Alerts and notifications use the language NAS Pulse was last opened in")},
    {"key": "price_kwh", "env": "NP_PRICE_KWH", "group": "strom", "label": Txt("Fester Strompreis pro kWh", "Fixed electricity price per kWh"),
     "type": "float", "min": 0, "max": 5, "step": 0.001,
     "help": Txt("Gilt, solange keine Gemeinde gewählt ist. Mit Punkt oder Komma, z. B. 0.27",
                 "Applies as long as no municipality is selected. Dot or comma, e.g. 0.27")},
    {"key": "currency", "env": "NP_CURRENCY", "group": "strom", "label": Txt("Währung", "Currency"), "type": "select",
     "options": [["", Txt("Automatisch", "Automatic")], ["CHF", "CHF"], ["€", "€ (Euro)"]],
     "help": Txt("Automatisch: CHF, sobald eine Gemeinde gewählt ist, sonst €", "Automatic: CHF once a municipality is selected, otherwise €")},
    {"key": "vat", "env": "NP_VAT", "group": "strom", "label": Txt("MWST auf den ElCom-Tarif", "VAT on the ElCom tariff"),
     "type": "float", "min": 0, "max": 30, "step": 0.1, "unit": "%",
     "help": Txt("Die ElCom veröffentlicht die Tarife ohne MWST. Schweiz seit 2024: 8,1 %",
                 "ElCom publishes its tariffs excluding VAT. Switzerland since 2024: 8.1%")},
    {"key": "power_extra_w", "env": "NP_POWER_EXTRA_W", "group": "strom", "label": Txt("Restlicher Verbrauch (ohne USV)", "Remaining consumption (without UPS)"),
     "type": "float", "min": 0, "max": 1000, "step": 1, "unit": "W",
     "help": Txt("Ohne USV misst NAS Pulse nur den Prozessor. Trag hier den Rest ein (Platten, Mainboard, Netzteil – typisch 20–60 W), dann stimmen Verbrauch und Kosten besser. Mit USV unwichtig",
                 "Without a UPS, NAS Pulse only measures the processor. Enter the rest here (disks, mainboard, power supply – typically 20–60 W) for more accurate consumption and costs. Irrelevant with a UPS")},
    {"key": "plug_url", "env": "NP_PLUG_URL", "group": "strom", "label": Txt("Messsteckdose (Shelly / Tasmota)", "Smart plug (Shelly / Tasmota)"), "type": "url",
     "help": Txt("Misst den echten Verbrauch an der Steckdose, z. B. http://192.168.1.50. Gilt, wenn keine USV misst. Leer = aus",
                 "Measures the actual consumption at the outlet, e.g. http://192.168.1.50. Used when no UPS is measuring. Empty = off")},
    {"key": "notify_url", "env": "NP_NOTIFY_URL", "group": "notify", "label": Txt("Benachrichtigungs-Adresse", "Notification URL"), "type": "url", "secret": True,
     "help": Txt("ntfy (https://ntfy.sh/geheimes-thema), Gotify (https://host/message?token=…) oder Discord-Webhook. Leer = aus",
                 "ntfy (https://ntfy.sh/secret-topic), Gotify (https://host/message?token=…) or Discord webhook. Empty = off")},
    {"key": "weekly_report", "env": "NP_WEEKLY_REPORT", "group": "notify", "label": Txt("Wochenbericht", "Weekly report"), "type": "bool",
     "help": Txt("Jeden Montag um 8 Uhr: Strom und Kosten, Ausfälle, Spitzenlast, Plattentemperaturen, Speicher, Backups, Updates",
                 "Every Monday at 8 am: power and costs, outages, peak load, disk temperatures, storage, backups, updates")},
    {"key": "morning_report", "env": "NP_MORNING_REPORT", "group": "notify", "label": Txt("Morgen-Bericht", "Morning report"), "type": "bool",
     "help": Txt("Jeden Morgen kurz der Vortag: Spitzen bei CPU, RAM und Strom mit Uhrzeit, wer am meisten gebraucht hat, Daten, Ausfälle und Meldungen",
                 "Every morning a short summary of the previous day: CPU, RAM and power peaks with their time, the biggest consumers, data, outages and alerts")},
    {"key": "morning_hour", "env": "NP_MORNING_HOUR", "group": "notify", "label": Txt("Morgen-Bericht um", "Send morning report at"),
     "type": "int", "min": 0, "max": 23, "unit": Txt("Uhr", "o'clock"),
     "help": Txt("Stunde (0–23) in der Zeitzone des Servers", "Hour (0–23) in the server's time zone")},
    {"key": "backup_max_days", "env": "NP_BACKUP_MAX_DAYS", "group": "backup", "label": Txt("Warnen, wenn kein Backup seit", "Warn if no backup for"),
     "type": "float", "min": 0.5, "max": 60, "step": 0.5, "unit": Txt("Tagen", "days"),
     "help": Txt("Gilt für alle Backups, die beim Melden keinen eigenen Wert (?days=7) mitschicken",
                 "Applies to all backups that don't send their own value (?days=7) when reporting")},
    {"key": "t_cpu_temp", "env": "NP_ALERT_CPU_TEMP", "group": "alerts", "label": Txt("CPU-Temperatur", "CPU temperature"), "type": "float", "min": 50, "max": 110, "unit": "°C",
     "help": Txt("Warnung, wenn die CPU 30 Sekunden lang so heiss ist", "Warn when the CPU stays this hot for 30 seconds")},
    {"key": "t_cpu_load", "env": "NP_ALERT_CPU_LOAD", "group": "alerts", "label": Txt("CPU-Auslastung", "CPU load"), "type": "float", "min": 10, "max": 100, "unit": "%",
     "help": Txt("Warnung nach 5 Minuten Dauerlast", "Warn after 5 minutes of sustained load")},
    {"key": "t_mem", "env": "NP_ALERT_MEM", "group": "alerts", "label": Txt("Arbeitsspeicher", "Memory (RAM)"), "type": "float", "min": 10, "max": 100, "unit": "%"},
    {"key": "t_disk_temp", "env": "NP_ALERT_DISK_TEMP", "group": "alerts", "label": Txt("Festplatten-Temperatur", "Hard disk temperature"),
     "type": "float", "min": 30, "max": 80, "unit": "°C",
     "help": Txt("Notbremse der Lüfter und Alarm auf anderen Linux-Servern. Auf Unraid warnt NAS Pulse nach Unraids eigenen Grenzen (Settings → Disk Settings, auch pro Platte).",
                 "Fan emergency brake and alert on other Linux servers. On Unraid, NAS Pulse warns using Unraid's own limits (Settings → Disk Settings, also per disk).")},
    {"key": "t_nvme_temp", "env": "NP_ALERT_NVME_TEMP", "group": "alerts", "label": Txt("SSD/NVMe-Temperatur", "SSD/NVMe temperature"),
     "type": "float", "min": 30, "max": 100, "unit": "°C"},
    {"key": "allow_actions", "env": "NP_ALLOW_ACTIONS", "group": "actions", "label": Txt("Eingriffe erlauben", "Allow actions"), "type": "bool",
     "help": Txt("Container und Prozesse aus NAS Pulse heraus stoppen, neu starten oder beenden",
                 "Stop, restart or end containers and processes from within NAS Pulse")},
    {"key": "history_days", "env": "NP_HISTORY_DAYS", "group": "history", "label": Txt("Verlauf aufbewahren", "Keep history for"),
     "type": "int", "min": 1, "max": 365, "unit": Txt("Tage", "days"),
     "help": Txt("Ältere Messwerte werden gelöscht. Pro Tag etwa 1–2 MB", "Older readings are deleted. About 1–2 MB per day")},
    {"key": "history_every", "env": "NP_HISTORY_EVERY", "group": "history", "label": Txt("Messwert speichern alle", "Save a reading every"),
     "type": "int", "min": 5, "max": 300, "unit": Txt("Sekunden", "seconds")},
    {"key": "interval", "env": "NP_INTERVAL", "group": "history", "label": Txt("Live-Aktualisierung alle", "Live update every"),
     "type": "float", "min": 1, "max": 30, "step": 0.5, "unit": Txt("Sekunden", "seconds"),
     "help": Txt("Kürzer = flüssiger, braucht aber etwas mehr CPU", "Shorter = smoother, but uses a bit more CPU")},
    {"key": "ping_targets", "env": "NP_PING_TARGETS", "group": "internet", "label": Txt("Ping-Ziele", "Ping targets"), "type": "list",
     "help": Txt("Mit Komma getrennt. Ist keines erreichbar, gilt das Internet als ausgefallen",
                 "Comma-separated. If none of them is reachable, the internet counts as down")},
    {"key": "dns_test", "env": "NP_DNS_TEST", "group": "internet", "label": Txt("DNS-Test mit", "DNS test with"), "type": "str"},
    {"key": "public_ip_url", "env": "NP_PUBLIC_IP_URL", "group": "internet", "label": Txt("Dienst für die öffentliche IP", "Public IP service"), "type": "url",
     "help": Txt("Leer = nicht abfragen", "Empty = don't query")},
    {"key": "speedtest_url", "env": "NP_SPEEDTEST_URL", "group": "internet", "label": Txt("Speedtest-Server", "Speedtest server"), "type": "url"},
    {"key": "apcupsd", "env": "NP_APCUPSD", "group": "ups", "label": Txt("apcupsd (Unraid-USV)", "apcupsd (Unraid UPS)"), "type": "hostport",
     "help": Txt("In Unraid unter Settings → UPS Settings eingebaut. Standard 127.0.0.1:3551",
                 "Built into Unraid under Settings → UPS Settings. Default 127.0.0.1:3551")},
    {"key": "nut", "env": "NP_NUT", "group": "ups", "label": Txt("NUT-Server", "NUT server"), "type": "hostport",
     "help": Txt("Nur bei NUT-Plugin, z. B. 127.0.0.1:3493. Leer = aus", "Only with the NUT plugin, e.g. 127.0.0.1:3493. Empty = off")},
    {"key": "modem_url", "env": "NP_MODEM_URL", "group": "modem", "label": Txt("Adresse des Modems", "Modem address"), "type": "url",
     "help": Txt("Sagemcom-Glasfasermodem (z. B. Fiber Box), meist http://192.168.1.1. NAS Pulse liest nur, was auch die Login-Seite zeigt – ohne Passwort. Leer = aus",
                 "Sagemcom fiber modem (e.g. Fiber Box), usually http://192.168.1.1. NAS Pulse only reads what the login page shows – no password. Empty = off")},
    {"key": "unifi_url", "env": "NP_UNIFI_URL", "group": "unifi", "label": Txt("Adresse der UniFi-Konsole", "UniFi console address"), "type": "url",
     "help": Txt("UDM/UCG/Cloud Key: deren eigene IP, z. B. https://192.168.1.1. UniFi OS Server (Windows/Linux): https://IP-des-Rechners:11443. Leer = aus",
                 "UDM/UCG/Cloud Key: its own IP, e.g. https://192.168.1.1. UniFi OS Server (Windows/Linux): https://computer-IP:11443. Empty = off")},
    {"key": "unifi_key", "env": "NP_UNIFI_KEY", "group": "unifi", "label": Txt("API-Key", "API key"), "type": "key", "mask": True,
     "help": Txt("In UniFi Network: Einstellungen → Control Plane → Integrations → API-Key erstellen. NAS Pulse liest nur, es ändert nichts",
                 "In UniFi Network: Settings → Control Plane → Integrations → Create API Key. NAS Pulse only reads, it changes nothing")},
    {"key": "unifi_site", "env": "NP_UNIFI_SITE", "group": "unifi", "label": "Site", "type": "opt",
     "help": Txt("Leer = die erste (bei einer UDM gibt es meist nur eine)", "Empty = the first one (a UDM usually has only one)")},
    {"key": "unifi_tls_verify", "env": "NP_UNIFI_TLS_VERIFY", "group": "unifi", "label": Txt("Zertifikat prüfen", "Verify certificate"), "type": "bool",
     "help": Txt("Aus lassen, solange die Konsole ihr eigenes Zertifikat nutzt (Standard)",
                 "Leave off as long as the console uses its own certificate (default)")},
]
FIELD = {f["key"]: f for f in FIELDS}


class Settings:
    def __init__(self) -> None:
        self.port = int(_env("NP_PORT", "8765"))
        self.lang = (_env("NP_LANG", "") or "").strip().lower()  # leer = Browser
        self.demo = _env("NP_DEMO", "0") == "1"
        self.interval = max(1.0, float(_env("NP_INTERVAL", "2")))
        self.history_every = max(5, int(_env("NP_HISTORY_EVERY", "10")))
        self.history_days = max(1, int(_env("NP_HISTORY_DAYS", "7")))

        # Host-Pfade (im Container gemountet). Fallbacks erlauben den Start ohne Mounts.
        self.sys = _first_existing(_env("NP_SYS", "/host/sys"), "/sys")
        self.proc = "/proc"  # mit --pid=host sieht der Container die Host-Prozesse
        self.emhttp = _env("NP_EMHTTP", "/host/emhttp")  # /var/local/emhttp
        self.boot_config = _env("NP_BOOT_CONFIG", "/host/boot-config")  # /boot/config
        self.host_log = _env("NP_LOG", "/host/log")  # /var/log
        self.rootfs = _env("NP_ROOTFS", "/host/root")  # / des Hosts, nur lesend (andere Linux-Server: Dateisysteme)
        self.docker_sock = _env("NP_DOCKER_SOCK", "/var/run/docker.sock")
        self.data_dir = Path(_env("NP_DATA", "/config"))

        # Strom: USV über apcupsd (in Unraid eingebaut) oder NUT
        self.apcupsd = _env("NP_APCUPSD", "127.0.0.1:3551")
        self.nut = _env("NP_NUT", "")  # z.B. 127.0.0.1:3493
        self.price_kwh = float(_env("NP_PRICE_KWH", "0.30"))
        # Strompreis automatisch aus ElCom-Daten (Schweiz): Gemeinde als Name, PLZ oder BFS-Nummer
        self.gemeinde = (_env("NP_GEMEINDE", "") or "").strip()
        self.tariff_category = (_env("NP_TARIFF_CATEGORY", "H4") or "H4").upper()
        self.vat = float(_env("NP_VAT", "8.1"))  # ElCom-Tarife sind ohne MWST
        self.power_extra_w = float(_env("NP_POWER_EXTRA_W", "0"))  # Platten, Board, Netzteil, wenn keine USV misst
        self.currency = (_env("NP_CURRENCY", "") or "").strip()  # leer = CHF mit Gemeinde, sonst €
        self.lindas_url = _env("NP_LINDAS_URL", "https://lindas.admin.ch/query")

        # Internet
        self.ping_targets = [t.strip() for t in (_env("NP_PING_TARGETS", "1.1.1.1,8.8.8.8,9.9.9.9") or "").split(",") if t.strip()]
        self.dns_test = _env("NP_DNS_TEST", "cloudflare.com")
        self.public_ip_url = _env("NP_PUBLIC_IP_URL", "https://api.ipify.org")
        self.speedtest_url = _env("NP_SPEEDTEST_URL", "https://speed.cloudflare.com")

        # Glasfasermodem (Sagemcom, Werte der Login-Seite)
        self.modem_url = _env("NP_MODEM_URL", "")

        # UniFi-Konsole (nur lesend, offizielle Network-API mit API-Key)
        self.unifi_url = _env("NP_UNIFI_URL", "")
        self.unifi_key = _env("NP_UNIFI_KEY", "")
        self.unifi_site = _env("NP_UNIFI_SITE", "")
        self.unifi_tls_verify = _env("NP_UNIFI_TLS_VERIFY", "0") == "1"

        # Benachrichtigung (ntfy, Gotify, Discord) und Wochenbericht
        self.notify_url = _env("NP_NOTIFY_URL", "")
        self.weekly_report = _env("NP_WEEKLY_REPORT", "1") == "1"
        self.morning_report = _env("NP_MORNING_REPORT", "0") == "1"
        self.morning_hour = max(0, min(23, int(float(_env("NP_MORNING_HOUR", "7") or 7))))

        # Messsteckdose (Shelly/Tasmota) als Strommessung ohne USV; Backup-Wächter
        self.plug_url = _env("NP_PLUG_URL", "")
        self.backup_max_days = float(_env("NP_BACKUP_MAX_DAYS", "2"))

        # Eingriffe
        self.allow_actions = _env("NP_ALLOW_ACTIONS", "1") == "1"

        # Schwellwerte
        self.t_cpu_temp = float(_env("NP_ALERT_CPU_TEMP", "90"))
        self.t_cpu_load = float(_env("NP_ALERT_CPU_LOAD", "90"))
        self.t_mem = float(_env("NP_ALERT_MEM", "90"))
        self.t_disk_temp = float(_env("NP_ALERT_DISK_TEMP", "55"))
        self.t_nvme_temp = float(_env("NP_ALERT_NVME_TEMP", "70"))

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.secret = self._load_secret()
        self.password, self.password_generated = self._load_password()
        self.pw_file = self.data_dir / "password.json"
        if self.pw_file.exists():  # in der Oberfläche gesetztes Passwort gilt vor NP_PASSWORD
            self.password_generated = False

        # Werte aus dem Container merken, dann die in der Oberfläche gesetzten darüberlegen
        self.env_values = {f["key"]: getattr(self, f["key"]) for f in FIELDS}
        self.settings_file = self.data_dir / "settings.json"
        self.overrides: dict = {}
        try:
            saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        for k, v in saved.items():
            try:
                self._set(k, v)
            except (KeyError, ValueError, TypeError) as e:
                en = self._boot_lang() == "en"
                msg = e.args[0][en] if e.args and isinstance(e.args[0], Txt) else e
                log.warning("Setting %s ignored: %s" if en else "Einstellung %s ignoriert: %s", k, msg)

    def _boot_lang(self) -> str:
        """Sprache für Meldungen beim Start, solange L() noch nicht geht (wie i18n.server_lang)."""
        v = norm(self.lang)
        if not v:
            try:
                v = norm((self.data_dir / "ui_lang").read_text(encoding="utf-8"))
            except OSError:
                v = ""
        return v or ("de" if os.environ.get("TZ", "") in _DE_TZ else "en")

    # ------------------------------------------------------------ Oberfläche
    def locked(self, key: str) -> Txt | None:
        """Grund, warum die Einstellung gesperrt ist (Txt: wird auch beim Start geprüft, ohne L())."""
        if key == "allow_actions" and os.environ.get("NP_ALLOW_ACTIONS") == "0":
            return Txt("Im Container-Template mit NP_ALLOW_ACTIONS=0 gesperrt", "Locked by NP_ALLOW_ACTIONS=0 in the container template")
        return None

    @staticmethod
    def coerce(key: str, v):
        f = FIELD[key]
        t = f["type"]
        if t == "bool":
            if isinstance(v, str):
                v = v.lower() in ("1", "true", "ja", "on")
            return bool(v)
        if t in ("float", "int"):
            v = float(str(v).replace(",", ".").strip())
            if v != v or not (f.get("min", -1e9) <= v <= f.get("max", 1e9)):
                raise _err(f"erlaubt: {f.get('min')} bis {f.get('max')}", f"allowed: {f.get('min')} to {f.get('max')}")
            return int(round(v)) if t == "int" else v
        if t == "list":
            items = v if isinstance(v, list) else str(v).split(",")
            items = [str(x).strip() for x in items if str(x).strip()]
            if not items or len(items) > 10 or any(len(x) > 100 or " " in x for x in items):
                raise _err("1–10 Adressen, mit Komma getrennt", "1–10 addresses, comma-separated")
            return items
        v = str(v).strip()
        if len(v) > 500:
            raise _err("zu lang", "too long")
        if t == "select" and v not in [o[0] for o in f["options"]]:
            raise _err("ungültige Auswahl", "invalid choice")
        if t == "url":
            return _url(v)
        if t == "key":
            if any(ch.isspace() for ch in v) or not v.isascii() or len(v) > 200:
                raise _err("nur Buchstaben, Ziffern und Zeichen ohne Leerzeichen, höchstens 200",
                           "only letters, digits and characters without spaces, at most 200")
            return v
        if t == "hostport":
            return _hostport(v)
        if t == "str" and not v:
            raise _err("darf nicht leer sein", "must not be empty")
        return v

    def _set(self, key: str, v) -> None:
        if self.locked(key):
            return
        val = self.coerce(key, v)
        setattr(self, key, val)
        self.overrides[key] = val

    def update(self, changes: dict) -> dict[str, str]:
        """Änderungen prüfen und übernehmen. None = auf den Container-Wert zurücksetzen. Gibt Fehler je Feld zurück."""
        errors: dict[str, str] = {}
        for k, v in changes.items():
            if k not in FIELD:
                errors[k] = str(Txt("unbekannte Einstellung", "unknown setting"))
                continue
            if self.locked(k):
                errors[k] = str(self.locked(k))
                continue
            if v is None:
                self.overrides.pop(k, None)
                setattr(self, k, self.env_values[k])
                continue
            if FIELD[k].get("mask") and v == mask(getattr(self, k)):
                continue  # Platzhalter unverändert zurückgeschickt
            try:
                self._set(k, v)
            except (ValueError, TypeError) as e:
                errors[k] = str(e)
        tmp = self.settings_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.overrides, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.settings_file)
        return errors

    def describe(self) -> list[dict]:
        out = []
        for f in FIELDS:
            k = f["key"]
            val, cont = getattr(self, k), self.env_values[k]
            if f.get("mask"):  # Schlüssel nie an den Browser geben
                val, cont = mask(val), mask(cont)
            out.append(tr({**f, "value": val, "container": cont, "custom": k in self.overrides, "locked": self.locked(k)}))
        return out

    # ------------------------------------------------------------ Passwort
    @staticmethod
    def _hash(pw: str, salt: bytes) -> str:
        return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000).hex()

    def _pw_record(self) -> dict | None:
        try:
            return json.loads(self.pw_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def check_password(self, pw: str) -> bool:
        rec = self._pw_record()
        if rec:
            return hmac.compare_digest(self._hash(pw, bytes.fromhex(rec["salt"])), rec["hash"])
        return hmac.compare_digest(pw.encode(), self.password.encode())

    def password_tag(self) -> str:
        """Ändert sich mit dem Passwort, dadurch werden alte Anmeldungen ungültig."""
        rec = self._pw_record()
        return (rec["hash"] if rec else hashlib.sha256(self.password.encode()).hexdigest())[:16]

    def set_password(self, pw: str) -> None:
        salt = secrets.token_bytes(16)
        self.pw_file.write_text(json.dumps({"salt": salt.hex(), "hash": self._hash(pw, salt)}), encoding="utf-8")
        try:
            os.chmod(self.pw_file, 0o600)
        except OSError:
            pass
        self.password_generated = False

    @property
    def password_source(self) -> str:
        return "ui" if self.pw_file.exists() else ("generated" if self.password_generated else "env")

    def _load_secret(self) -> bytes:
        f = self.data_dir / "secret.key"
        if f.exists():
            return f.read_bytes()
        key = secrets.token_bytes(32)
        f.write_bytes(key)
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
        return key

    def _load_password(self) -> tuple[str, bool]:
        pw = _env("NP_PASSWORD")
        if pw:
            return pw, False
        f = self.data_dir / "initial_password.txt"
        if f.exists():
            return f.read_text().strip(), True
        pw = secrets.token_urlsafe(12)
        f.write_text(pw + "\n")
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
        return pw, True


S = Settings()
