# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Sicherheits- und Gesundheits-Check für Unraid + Docker.
Jeder Befund: severity (crit/warn/info/ok), category (security/health), title, detail, fix."""
from __future__ import annotations

import glob
import os
import re
import time

from .config import S
from .procs import MINERS
from .util import is_private_ip, parse_ini, read, tail_lines

RISKY_PORTS = {
    21: ("crit", "FTP (unverschlüsselt)", "Passwörter gehen im Klartext übers Netz. FTP in Unraid deaktivieren (Einstellungen → FTP-Server) und SFTP nutzen."),
    23: ("crit", "Telnet (unverschlüsselt)", "Einstellungen → Verwaltungszugriff → Telnet deaktivieren."),
    2375: ("crit", "Docker-API ohne TLS", "Wer diesen Port erreicht, hat Root auf dem Server. Sofort schließen."),
    2376: ("warn", "Docker-API (TLS)", "Nur offen lassen, wenn bewusst eingerichtet."),
    3306: ("warn", "MySQL/MariaDB", "Datenbank auf allen Schnittstellen erreichbar – Port-Mapping entfernen, wenn nur Container darauf zugreifen."),
    5432: ("warn", "PostgreSQL", "Datenbank auf allen Schnittstellen erreichbar – Port-Mapping entfernen, wenn nicht nötig."),
    6379: ("warn", "Redis", "Redis hat meist kein Passwort. Port-Mapping entfernen."),
    27017: ("warn", "MongoDB", "Datenbank auf allen Schnittstellen erreichbar."),
    9200: ("warn", "Elasticsearch", "Oft ohne Authentifizierung."),
    3389: ("warn", "RDP", "Remote-Desktop niemals ins Internet weiterleiten."),
    5900: ("warn", "VNC", "VNC ist oft schwach geschützt – nur im LAN/VPN nutzen."),
    111: ("info", "rpcbind (NFS)", "Wird für NFS gebraucht. Wenn du kein NFS nutzt: Einstellungen → NFS deaktivieren."),
    445: ("info", "SMB", "Normal für Freigaben – aber niemals per Portweiterleitung ins Internet öffnen."),
    1900: ("info", "UPnP/SSDP", "Wird von DLNA/Plex genutzt; kann Geräte im Netz sichtbar machen."),
}


def _f(sev, cat, title, detail="", fix="", fid=None):
    return {"id": fid or re.sub(r"\W+", "-", title.lower())[:60], "severity": sev, "category": cat,
            "title": title, "detail": detail, "fix": fix}


def check_ports(listen: list[dict], containers: list[dict]) -> list[dict]:
    out = []
    public = [l for l in listen if l["ip"] in ("0.0.0.0", "::", "*")]
    seen = set()
    for l in public:
        port = l["port"]
        if port in RISKY_PORTS and port not in seen:
            seen.add(port)
            sev, name, fix = RISKY_PORTS[port]
            owner = l.get("proc") or "unbekannt"
            out.append(_f(sev, "security", f"Port {port} offen: {name}", f"Lauscht auf allen Netzwerkschnittstellen (Prozess: {owner}).", fix, f"port-{port}"))
    n = len({(l["proto"], l["port"]) for l in public})
    out.append(_f("info", "security", f"{n} offene Ports auf allen Schnittstellen",
                  "Diese Dienste sind von jedem Gerät im LAN erreichbar. Details unter Netzwerk → Offene Ports.",
                  "Im Router prüfen, dass KEINE Portweiterleitungen auf den Server zeigen – Zugriff von außen nur per VPN (WireGuard/Tailscale).",
                  "ports-total"))
    return out


def check_unraid() -> list[dict]:
    from .hoststore import host_kind
    if host_kind() != "unraid":
        return []  # Telnet, Freigaben usw. stehen nur bei Unraid an einem bekannten Ort
    out = []
    ident = parse_ini(f"{S.boot_config}/ident.cfg")
    if not ident:
        return [_f("info", "security", "Unraid-Konfiguration nicht lesbar",
                   "/boot/config ist nicht in den Container gemountet – Unraid-spezifische Prüfungen übersprungen.",
                   "Pfad /boot/config → /host/boot-config (nur lesend) im Template hinzufügen.", "no-bootcfg")]
    if ident.get("USE_TELNET", "no") == "yes":
        out.append(_f("crit", "security", "Telnet ist aktiviert", "Telnet überträgt Root-Passwörter unverschlüsselt.",
                      "Einstellungen → Verwaltungszugriff → Telnet: Nein"))
    if ident.get("USE_SSL", "no") in ("no", ""):
        out.append(_f("warn", "security", "WebGUI ohne HTTPS", "Das Root-Passwort wird beim Login unverschlüsselt übertragen.",
                      "Einstellungen → Verwaltungszugriff → SSL/TLS verwenden: Ja (bzw. 'Strict')."))
    if ident.get("USE_UPNP", "no") == "yes":
        out.append(_f("warn", "security", "UPnP ist aktiviert", "Dienste können selbstständig Ports im Router öffnen.",
                      "Einstellungen → Verwaltungszugriff → UPnP verwenden: Nein (außer du brauchst es bewusst)."))
    if ident.get("USE_SSH", "no") == "yes":
        sshd = read(f"{S.boot_config}/ssh/sshd_config") or ""
        pw_auth = not re.search(r"^\s*PasswordAuthentication\s+no", sshd, re.M | re.I)
        out.append(_f("info" if not pw_auth else "warn", "security", "SSH ist aktiviert" + (" (mit Passwort-Login)" if pw_auth else ""),
                      "SSH ist ok im LAN. Passwort-Logins sind anfällig für Brute-Force.",
                      "SSH-Schlüssel einrichten und PasswordAuthentication no setzen – oder SSH deaktivieren, wenn ungenutzt."))
    shadow = read(f"{S.boot_config}/shadow")
    if shadow:
        for ln in shadow.splitlines():
            p = ln.split(":")
            if p[0] == "root" and len(p) > 1 and p[1] in ("", "!", "*"):
                out.append(_f("crit", "security", "root hat kein Passwort", "Jeder im Netz kann sich als Administrator anmelden.",
                              "Benutzer → root → Passwort setzen.", "root-nopw"))
    pub = []
    for cfg in glob.glob(f"{S.boot_config}/shares/*.cfg"):
        sh = parse_ini(cfg)
        name = os.path.basename(cfg)[:-4]
        if sh.get("shareExport", "-") != "-" and sh.get("shareSecurity") == "public":
            pub.append(name)
        if sh.get("shareExportNFS", "-") != "-" and sh.get("shareSecurityNFS", "public") == "public":
            pub.append(f"{name} (NFS)")
    if pub:
        out.append(_f("warn", "security", f"{len(pub)} öffentliche Freigabe(n)", "Jeder im Netz darf lesen UND schreiben: " + ", ".join(sorted(pub)),
                      "Freigaben → Name → SMB-Sicherheit: 'Secure' oder 'Private' mit Benutzerkonten.", "public-shares"))
    return out


_FAIL_SSH = re.compile(r"sshd\[\d+\]: (?:Failed password|Invalid user|Connection closed by authenticating user).*?from ([0-9a-fA-F:.]+)")
_FAIL_GUI = re.compile(r"webGUI: Unsuccessful login user (\S+) from ([0-9a-fA-F:.]+)")
_OK_GUI = re.compile(r"webGUI: Successful login user (\S+) from ([0-9a-fA-F:.]+)")
_OK_SSH = re.compile(r"sshd\[\d+\]: Accepted \S+ for (\S+) from ([0-9a-fA-F:.]+)")


def check_logins() -> tuple[list[dict], dict]:
    out = []
    lines = []
    for name in ("syslog.1", "syslog"):
        lines += tail_lines(f"{S.host_log}/{name}", 3_000_000)
    if not lines:
        return [_f("info", "security", "Systemlog nicht lesbar", "/var/log ist nicht gemountet – Login-Prüfung übersprungen.",
                   "Pfad /var/log → /host/log (nur lesend) im Template hinzufügen.", "no-log")], {}
    fails: dict[str, int] = {}
    oks: dict[str, int] = {}
    for ln in lines:
        m = _FAIL_SSH.search(ln) or _FAIL_GUI.search(ln)
        if m:
            ip = m.groups()[-1]
            fails[ip] = fails.get(ip, 0) + 1
            continue
        m = _OK_GUI.search(ln) or _OK_SSH.search(ln)
        if m:
            ip = m.group(2)
            oks[ip] = oks.get(ip, 0) + 1
    ext_fail = {ip: n for ip, n in fails.items() if not is_private_ip(ip)}
    ext_ok = {ip: n for ip, n in oks.items() if not is_private_ip(ip)}
    if ext_ok:
        out.append(_f("crit", "security", "Erfolgreiche Logins aus dem Internet!",
                      "Anmeldungen von öffentlichen IP-Adressen: " + ", ".join(f"{ip} ({n}×)" for ip, n in ext_ok.items()),
                      "Wenn du das nicht warst: sofort root-Passwort ändern, Portweiterleitungen im Router entfernen, SSH-Schlüssel prüfen.", "ext-login-ok"))
    if ext_fail:
        tot = sum(ext_fail.values())
        out.append(_f("crit", "security", f"{tot} fehlgeschlagene Logins aus dem Internet",
                      "Dein Server wird von außen angegriffen – ein Port ist offenbar weitergeleitet. Top-Angreifer: " +
                      ", ".join(f"{ip} ({n}×)" for ip, n in sorted(ext_fail.items(), key=lambda x: -x[1])[:5]),
                      "Portweiterleitungen (22, 80, 443) im Router entfernen und Zugriff nur per VPN erlauben.", "ext-login-fail"))
    lan_fail = sum(n for ip, n in fails.items() if is_private_ip(ip))
    if lan_fail >= 5:
        out.append(_f("warn", "security", f"{lan_fail} fehlgeschlagene Logins aus dem LAN",
                      "Von: " + ", ".join(f"{ip} ({n}×)" for ip, n in fails.items() if is_private_ip(ip)),
                      "Prüfen, welches Gerät das ist (vertipptes Passwort, altes Skript – oder ein infiziertes Gerät).", "lan-login-fail"))
    if not fails:
        out.append(_f("ok", "security", "Keine fehlgeschlagenen Logins im Log", "", "", "logins-ok"))
    return out, {"failed": fails, "success": oks}


def check_containers(containers: list[dict], procs: list[dict]) -> list[dict]:
    out = []
    priv = [c["name"] for c in containers if c["privileged"] and not c["self"]]
    if priv:
        out.append(_f("warn", "security", f"{len(priv)} Container mit 'Privileged'-Modus",
                      "Diese Container haben vollen Zugriff auf den Host: " + ", ".join(priv),
                      "Nur dort aktiv lassen, wo nötig (z. B. für Hardwarezugriff). Oft reicht ein einzelnes Gerät (--device=/dev/dri).", "privileged"))
    sock = [c["name"] for c in containers if c["docker_sock"] and not c["self"]]
    if sock:
        out.append(_f("warn", "security", f"{len(sock)} Container mit Zugriff auf docker.sock",
                      "Zugriff auf den Docker-Socket = Root auf dem Server: " + ", ".join(sock),
                      "Nur vertrauenswürdige Images. Alternative: docker-socket-proxy mit eingeschränkten Rechten.", "docker-sock"))
    loops = [f"{c['name']} ({c['restart_count']}×)" for c in containers if (c.get("restart_count") or 0) >= 5]
    if loops:
        out.append(_f("warn", "health", "Container in Neustart-Schleife", ", ".join(loops), "Logs des Containers prüfen.", "restart-loop"))
    unh = [c["name"] for c in containers if c.get("health") == "unhealthy"]
    if unh:
        out.append(_f("warn", "health", "Container 'unhealthy'", ", ".join(unh), "Logs prüfen bzw. Container neu starten.", "unhealthy"))
    oom = [c["name"] for c in containers if c.get("oom_killed")]
    if oom:
        out.append(_f("warn", "health", "Container wegen Speichermangel beendet (OOM)", ", ".join(oom),
                      "Speicherlimit erhöhen oder Speicherverbrauch der Anwendung reduzieren.", "oom"))
    now = time.time()
    old = [f"{c['name']} ({int((now - c['image_created']) / 86400)} Tage)" for c in containers
           if c.get("image_created") and now - c["image_created"] > 365 * 86400]
    if old:
        out.append(_f("info", "security", f"{len(old)} Container-Images älter als 1 Jahr",
                      "Alte Images enthalten oft bekannte Sicherheitslücken: " + ", ".join(old[:10]) + (" …" if len(old) > 10 else ""),
                      "Docker → 'Nach Updates suchen' oder das Projekt ist evtl. nicht mehr gepflegt.", "old-images"))
    miners = sorted({f"{p['name']} (PID {p['pid']}{', ' + p['group_name'] if p.get('group_name') else ''})" for p in procs if MINERS.match(p["name"])})
    if miners:
        out.append(_f("crit", "security", "Krypto-Miner-Prozess gefunden!", ", ".join(miners),
                      "Betroffenen Container stoppen und löschen, Image-Quelle prüfen, Passwörter ändern.", "miner"))
    return out


def check_health(snap: dict) -> list[dict]:
    out = []
    ur = (snap.get("disks") or {}).get("unraid")
    if ur:
        p = ur["parity"]
        if ur["num_disabled"] or ur["num_invalid"] or ur["num_missing"]:
            out.append(_f("crit", "health", "Array-Problem: Platte deaktiviert/fehlt",
                          f"Deaktiviert: {ur['num_disabled']}, ungültig: {ur['num_invalid']}, fehlend: {ur['num_missing']}",
                          "Main-Seite in Unraid prüfen – Daten sind ohne Parität ungeschützt!", "array-disabled"))
        for d in ur["devices"]:
            if d["errors"] > 0:
                out.append(_f("crit", "health", f"Lese-/Schreibfehler auf {d['name']}", f"{d['errors']} Fehler ({d['id'] or d['device']})",
                              "SMART-Bericht prüfen, Kabel tauschen; Platte ggf. ersetzen.", f"disk-err-{d['name']}"))
            if d["status"] and d["status"] not in ("DISK_OK", "DISK_NP", "DISK_NP_DSBL", "DISK_OK_NP"):
                out.append(_f("crit", "health", f"Platte {d['name']}: Status {d['status']}", d["id"] or "", "Main-Seite in Unraid prüfen.", f"disk-st-{d['name']}"))
            lim = S.t_disk_temp if d["rotational"] else S.t_nvme_temp
            if d["temp"] and d["temp"] >= lim:
                out.append(_f("warn", "health", f"{d['name']} ist heiß: {d['temp']:.0f} °C", f"Grenzwert {lim:.0f} °C",
                              "Gehäuselüftung prüfen; Platten über 50 °C altern deutlich schneller.", f"disk-hot-{d['name']}"))
        if p.get("last_check_ts") and not p["active"]:
            age = (time.time() - p["last_check_ts"]) / 86400
            if age > 95:
                out.append(_f("warn", "health", f"Letzte Paritätsprüfung vor {age:.0f} Tagen",
                              "Regelmäßige Prüfungen finden stille Fehler, bevor eine Platte ausfällt.",
                              "Einstellungen → Scheduler → Paritätsprüfung monatlich/vierteljährlich.", "parity-old"))
            if p.get("last_errors"):
                out.append(_f("warn", "health", f"Letzte Paritätsprüfung fand {p['last_errors']} Fehler", "",
                              "Nach unsauberem Herunterfahren normal – sonst Platten/Kabel/RAM prüfen.", "parity-errors"))
    cpu = snap.get("cpu") or {}
    sens = snap.get("sensors") or {}
    if sens.get("cpu_temp") and sens["cpu_temp"] >= (sens.get("cpu_crit") or 100) - 3:
        out.append(_f("crit", "health", f"CPU an der Temperaturgrenze ({sens['cpu_temp']:.0f} °C)",
                      "Die CPU drosselt ihren Takt, um sich zu schützen – Leistung geht verloren.",
                      "Kühler/Wärmeleitpaste prüfen, Power-Limits (PL1/PL2) im BIOS senken, Dauerlast-Verursacher drosseln.", "cpu-hot"))
    if cpu.get("throttle_total"):
        out.append(_f("warn", "health", f"CPU hat {cpu['throttle_total']}× thermisch gedrosselt (seit Start von NAS Pulse)", "",
                      "Kühlung verbessern oder Power-Limits senken.", "throttle"))
    mem = snap.get("mem") or {}
    if mem.get("swap_total") and mem.get("swap_percent", 0) > 50:
        out.append(_f("warn", "health", "Swap stark genutzt", f"{mem['swap_percent']:.0f} % Swap belegt – RAM reicht nicht.", "Speicherhungrige Container begrenzen.", "swap"))
    logdir = S.host_log
    if os.path.isdir(logdir):
        try:
            st = os.statvfs(logdir)
            used = 100 - st.f_bavail / st.f_blocks * 100 if st.f_blocks else 0
            if used > 80:
                out.append(_f("warn", "health", f"Log-Speicher zu {used:.0f} % voll", "/var/log liegt im RAM und ist klein. Ist er voll, funktionieren Docker/WebGUI nicht mehr richtig.",
                              "Ursache im Log suchen (meist ein Fehler, der sich wiederholt); Server neu starten leert /var/log.", "log-full"))
        except (OSError, AttributeError):
            pass
    return out


def run_all(snap: dict, containers: list[dict], procs: list[dict]) -> dict:
    findings: list[dict] = []
    conns = (snap.get("net") or {}).get("connections") or {}
    findings += check_ports(conns.get("listen", []), containers)
    findings += check_unraid()
    lf, logins = check_logins()
    findings += lf
    findings += check_containers(containers, procs)
    findings += check_health(snap)
    for ip in conns.get("ssh_sessions", []):
        findings.append(_f("warn" if not is_private_ip(ip) else "info", "security", f"Aktive SSH-Sitzung von {ip}", "",
                           "Wenn du das nicht bist: Verbindung prüfen.", f"ssh-{ip}"))
    weights = {"crit": 25, "warn": 8, "info": 0, "ok": 0}
    score = max(0, 100 - sum(weights[f["severity"]] for f in findings if f["category"] == "security"))
    health = max(0, 100 - sum(weights[f["severity"]] for f in findings if f["category"] == "health"))
    order = {"crit": 0, "warn": 1, "info": 2, "ok": 3}
    findings.sort(key=lambda f: (order[f["severity"]], f["category"]))
    return {"score": score, "health_score": health, "checked_ts": time.time(), "findings": findings, "logins": logins}
