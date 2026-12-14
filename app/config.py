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

log = logging.getLogger("naspulse")


def _env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def _first_existing(*paths: str) -> str:
    for p in paths:
        if p and os.path.exists(p):
            return p
    return paths[0]


def _url(v: str) -> str:
    if v and not v.startswith(("http://", "https://")):
        raise ValueError("muss mit http:// oder https:// beginnen")
    return v


def mask(v: str) -> str:
    """Gespeicherter Schlüssel → Platzhalter für die Oberfläche (letzte 4 Zeichen sichtbar)."""
    return f"••••••••{v[-4:]}" if v else ""


def _hostport(v: str) -> str:
    if v and (":" not in v or not v.rsplit(":", 1)[1].isdigit()):
        raise ValueError("Format Host:Port, z. B. 127.0.0.1:3551")
    return v


# In der Oberfläche änderbare Einstellungen. Alles hier wird bei jeder Verwendung frisch gelesen,
# Änderungen wirken also sofort. Pfade, Port und Demo-Modus bleiben dem Container vorbehalten.
FIELDS: list[dict] = [
    {"key": "price_kwh", "env": "NP_PRICE_KWH", "group": "strom", "label": "Fester Strompreis pro kWh", "type": "float", "min": 0, "max": 5, "step": 0.001,
     "help": "Gilt, solange keine Gemeinde gewählt ist. Mit Punkt oder Komma, z. B. 0.27"},
    {"key": "currency", "env": "NP_CURRENCY", "group": "strom", "label": "Währung", "type": "select",
     "options": [["", "Automatisch"], ["CHF", "CHF"], ["€", "€ (Euro)"]],
     "help": "Automatisch: CHF, sobald eine Gemeinde gewählt ist, sonst €"},
    {"key": "vat", "env": "NP_VAT", "group": "strom", "label": "MWST auf den ElCom-Tarif", "type": "float", "min": 0, "max": 30, "step": 0.1, "unit": "%",
     "help": "Die ElCom veröffentlicht die Tarife ohne MWST. Schweiz seit 2024: 8,1 %"},
    {"key": "power_extra_w", "env": "NP_POWER_EXTRA_W", "group": "strom", "label": "Restlicher Verbrauch (ohne USV)", "type": "float", "min": 0, "max": 1000, "step": 1, "unit": "W",
     "help": "Ohne USV misst NAS Pulse nur den Prozessor. Trag hier den Rest ein (Platten, Mainboard, Netzteil – typisch 20–60 W), dann stimmen Verbrauch und Kosten besser. Mit USV unwichtig"},
    {"key": "plug_url", "env": "NP_PLUG_URL", "group": "strom", "label": "Messsteckdose (Shelly / Tasmota)", "type": "url",
     "help": "Misst den echten Verbrauch an der Steckdose, z. B. http://192.168.1.50. Gilt, wenn keine USV misst. Leer = aus"},
    {"key": "notify_url", "env": "NP_NOTIFY_URL", "group": "notify", "label": "Benachrichtigungs-Adresse", "type": "url", "secret": True,
     "help": "ntfy (https://ntfy.sh/geheimes-thema), Gotify (https://host/message?token=…) oder Discord-Webhook. Leer = aus"},
    {"key": "weekly_report", "env": "NP_WEEKLY_REPORT", "group": "notify", "label": "Wochenbericht", "type": "bool",
     "help": "Jeden Montag um 8 Uhr: Strom und Kosten, Ausfälle, Spitzenlast, Plattentemperaturen, Speicher, Backups, Updates"},
    {"key": "backup_max_days", "env": "NP_BACKUP_MAX_DAYS", "group": "backup", "label": "Warnen, wenn kein Backup seit", "type": "float", "min": 0.5, "max": 60, "step": 0.5, "unit": "Tagen",
     "help": "Gilt für alle Backups, die beim Melden keinen eigenen Wert (?days=7) mitschicken"},
    {"key": "t_cpu_temp", "env": "NP_ALERT_CPU_TEMP", "group": "alerts", "label": "CPU-Temperatur", "type": "float", "min": 50, "max": 110, "unit": "°C",
     "help": "Warnung, wenn die CPU 30 Sekunden lang so heiss ist"},
    {"key": "t_cpu_load", "env": "NP_ALERT_CPU_LOAD", "group": "alerts", "label": "CPU-Auslastung", "type": "float", "min": 10, "max": 100, "unit": "%",
     "help": "Warnung nach 5 Minuten Dauerlast"},
    {"key": "t_mem", "env": "NP_ALERT_MEM", "group": "alerts", "label": "Arbeitsspeicher", "type": "float", "min": 10, "max": 100, "unit": "%"},
    {"key": "t_disk_temp", "env": "NP_ALERT_DISK_TEMP", "group": "alerts", "label": "Festplatten-Temperatur", "type": "float", "min": 30, "max": 80, "unit": "°C"},
    {"key": "t_nvme_temp", "env": "NP_ALERT_NVME_TEMP", "group": "alerts", "label": "SSD/NVMe-Temperatur", "type": "float", "min": 30, "max": 100, "unit": "°C"},
    {"key": "allow_actions", "env": "NP_ALLOW_ACTIONS", "group": "actions", "label": "Eingriffe erlauben", "type": "bool",
     "help": "Container und Prozesse aus NAS Pulse heraus stoppen, neu starten oder beenden"},
    {"key": "history_days", "env": "NP_HISTORY_DAYS", "group": "history", "label": "Verlauf aufbewahren", "type": "int", "min": 1, "max": 365, "unit": "Tage",
     "help": "Ältere Messwerte werden gelöscht. Pro Tag etwa 1–2 MB"},
    {"key": "history_every", "env": "NP_HISTORY_EVERY", "group": "history", "label": "Messwert speichern alle", "type": "int", "min": 5, "max": 300, "unit": "Sekunden"},
    {"key": "interval", "env": "NP_INTERVAL", "group": "history", "label": "Live-Aktualisierung alle", "type": "float", "min": 1, "max": 30, "step": 0.5, "unit": "Sekunden",
     "help": "Kürzer = flüssiger, braucht aber etwas mehr CPU"},
    {"key": "ping_targets", "env": "NP_PING_TARGETS", "group": "internet", "label": "Ping-Ziele", "type": "list",
     "help": "Mit Komma getrennt. Ist keines erreichbar, gilt das Internet als ausgefallen"},
    {"key": "dns_test", "env": "NP_DNS_TEST", "group": "internet", "label": "DNS-Test mit", "type": "str"},
    {"key": "public_ip_url", "env": "NP_PUBLIC_IP_URL", "group": "internet", "label": "Dienst für die öffentliche IP", "type": "url", "help": "Leer = nicht abfragen"},
    {"key": "speedtest_url", "env": "NP_SPEEDTEST_URL", "group": "internet", "label": "Speedtest-Server", "type": "url"},
    {"key": "apcupsd", "env": "NP_APCUPSD", "group": "ups", "label": "apcupsd (Unraid-USV)", "type": "hostport",
     "help": "In Unraid unter Settings → UPS Settings eingebaut. Standard 127.0.0.1:3551"},
    {"key": "nut", "env": "NP_NUT", "group": "ups", "label": "NUT-Server", "type": "hostport", "help": "Nur bei NUT-Plugin, z. B. 127.0.0.1:3493. Leer = aus"},
    {"key": "modem_url", "env": "NP_MODEM_URL", "group": "modem", "label": "Adresse des Modems", "type": "url",
     "help": "Sagemcom-Glasfasermodem (z. B. Fiber Box), meist http://192.168.1.1. NAS Pulse liest nur, was auch die Login-Seite zeigt – ohne Passwort. Leer = aus"},
    {"key": "unifi_url", "env": "NP_UNIFI_URL", "group": "unifi", "label": "Adresse der UniFi-Konsole", "type": "url",
     "help": "UDM/UCG/Cloud Key: deren eigene IP, z. B. https://192.168.1.1. UniFi OS Server (Windows/Linux): https://IP-des-Rechners:11443. Leer = aus"},
    {"key": "unifi_key", "env": "NP_UNIFI_KEY", "group": "unifi", "label": "API-Key", "type": "key", "mask": True,
     "help": "In UniFi Network: Einstellungen → Control Plane → Integrations → API-Key erstellen. NAS Pulse liest nur, es ändert nichts"},
    {"key": "unifi_site", "env": "NP_UNIFI_SITE", "group": "unifi", "label": "Site", "type": "opt", "help": "Leer = die erste (bei einer UDM gibt es meist nur eine)"},
    {"key": "unifi_tls_verify", "env": "NP_UNIFI_TLS_VERIFY", "group": "unifi", "label": "Zertifikat prüfen", "type": "bool",
     "help": "Aus lassen, solange die Konsole ihr eigenes Zertifikat nutzt (Standard)"},
]
FIELD = {f["key"]: f for f in FIELDS}


class Settings:
    def __init__(self) -> None:
        self.port = int(_env("NP_PORT", "8765"))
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
                log.warning("Einstellung %s ignoriert: %s", k, e)

    # ------------------------------------------------------------ Oberfläche
    def locked(self, key: str) -> str | None:
        if key == "allow_actions" and os.environ.get("NP_ALLOW_ACTIONS") == "0":
            return "Im Container-Template mit NP_ALLOW_ACTIONS=0 gesperrt"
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
                raise ValueError(f"erlaubt: {f.get('min')} bis {f.get('max')}")
            return int(round(v)) if t == "int" else v
        if t == "list":
            items = v if isinstance(v, list) else str(v).split(",")
            items = [str(x).strip() for x in items if str(x).strip()]
            if not items or len(items) > 10 or any(len(x) > 100 or " " in x for x in items):
                raise ValueError("1–10 Adressen, mit Komma getrennt")
            return items
        v = str(v).strip()
        if len(v) > 500:
            raise ValueError("zu lang")
        if t == "select" and v not in [o[0] for o in f["options"]]:
            raise ValueError("ungültige Auswahl")
        if t == "url":
            return _url(v)
        if t == "key":
            if any(ch.isspace() for ch in v) or not v.isascii() or len(v) > 200:
                raise ValueError("nur Buchstaben, Ziffern und Zeichen ohne Leerzeichen, höchstens 200")
            return v
        if t == "hostport":
            return _hostport(v)
        if t == "str" and not v:
            raise ValueError("darf nicht leer sein")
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
                errors[k] = "unbekannte Einstellung"
                continue
            if self.locked(k):
                errors[k] = self.locked(k)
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
            out.append({**f, "value": val, "container": cont, "custom": k in self.overrides, "locked": self.locked(k)})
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
