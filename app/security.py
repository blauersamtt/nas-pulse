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
from .i18n import L, Txt
from .procs import MINERS
from .util import is_private_ip, parse_ini, read, tail_lines

RISKY_PORTS = {
    21: ("crit", Txt("FTP (unverschlüsselt)", "FTP (unencrypted)"),
         Txt("Passwörter gehen im Klartext übers Netz. FTP in Unraid deaktivieren (Einstellungen → FTP-Server) und SFTP nutzen.",
             "Passwords travel over the network in plain text. Disable FTP in Unraid (Settings → FTP Server) and use SFTP instead.")),
    23: ("crit", Txt("Telnet (unverschlüsselt)", "Telnet (unencrypted)"),
         Txt("Einstellungen → Verwaltungszugriff → Telnet deaktivieren.", "Settings → Management Access → disable Telnet.")),
    2375: ("crit", Txt("Docker-API ohne TLS", "Docker API without TLS"),
           Txt("Wer diesen Port erreicht, hat Root auf dem Server. Sofort schließen.",
               "Anyone who can reach this port has root on the server. Close it immediately.")),
    2376: ("warn", Txt("Docker-API (TLS)", "Docker API (TLS)"),
           Txt("Nur offen lassen, wenn bewusst eingerichtet.", "Only leave it open if you set it up on purpose.")),
    3306: ("warn", "MySQL/MariaDB", Txt("Datenbank auf allen Schnittstellen erreichbar – Port-Mapping entfernen, wenn nur Container darauf zugreifen.",
                                        "Database reachable on all interfaces – remove the port mapping if only containers access it.")),
    5432: ("warn", "PostgreSQL", Txt("Datenbank auf allen Schnittstellen erreichbar – Port-Mapping entfernen, wenn nicht nötig.",
                                     "Database reachable on all interfaces – remove the port mapping if you don't need it.")),
    6379: ("warn", "Redis", Txt("Redis hat meist kein Passwort. Port-Mapping entfernen.", "Redis usually has no password. Remove the port mapping.")),
    27017: ("warn", "MongoDB", Txt("Datenbank auf allen Schnittstellen erreichbar.", "Database reachable on all interfaces.")),
    9200: ("warn", "Elasticsearch", Txt("Oft ohne Authentifizierung.", "Often has no authentication.")),
    3389: ("warn", "RDP", Txt("Remote-Desktop niemals ins Internet weiterleiten.", "Never forward Remote Desktop to the internet.")),
    5900: ("warn", "VNC", Txt("VNC ist oft schwach geschützt – nur im LAN/VPN nutzen.", "VNC is often weakly protected – only use it on the LAN/VPN.")),
    111: ("info", "rpcbind (NFS)", Txt("Wird für NFS gebraucht. Wenn du kein NFS nutzt: Einstellungen → NFS deaktivieren.",
                                       "Needed for NFS. If you don't use NFS: disable it under Settings → NFS.")),
    445: ("info", "SMB", Txt("Normal für Freigaben – aber niemals per Portweiterleitung ins Internet öffnen.",
                             "Normal for shares – but never open it to the internet via port forwarding.")),
    1900: ("info", "UPnP/SSDP", Txt("Wird von DLNA/Plex genutzt; kann Geräte im Netz sichtbar machen.",
                                    "Used by DLNA/Plex; can make devices on the network visible.")),
}


def _f(sev, cat, title, detail="", fix="", fid=None):
    # id aus dem deutschen Titel, damit sie unabhängig von der Sprache gleich bleibt
    de = title[0] if isinstance(title, Txt) else title
    return {"id": fid or re.sub(r"\W+", "-", de.lower())[:60], "severity": sev, "category": cat,
            "title": str(title), "detail": str(detail), "fix": str(fix)}


def check_ports(listen: list[dict], containers: list[dict]) -> list[dict]:
    out = []
    public = [l for l in listen if l["ip"] in ("0.0.0.0", "::", "*")]
    seen = set()
    for l in public:
        port = l["port"]
        if port in RISKY_PORTS and port not in seen:
            seen.add(port)
            sev, name, fix = RISKY_PORTS[port]
            owner = l.get("proc") or L("unbekannt", "unknown")
            out.append(_f(sev, "security", L(f"Port {port} offen: {name}", f"Port {port} open: {name}"),
                          L(f"Lauscht auf allen Netzwerkschnittstellen (Prozess: {owner}).", f"Listening on all network interfaces (process: {owner})."),
                          fix, f"port-{port}"))
    n = len({(l["proto"], l["port"]) for l in public})
    out.append(_f("info", "security", L(f"{n} offene Ports auf allen Schnittstellen", f"{n} open ports on all interfaces"),
                  L("Diese Dienste sind von jedem Gerät im LAN erreichbar. Details unter Netzwerk → Offene Ports.",
                    "These services can be reached by any device on the LAN. Details under Network → Open ports."),
                  L("Im Router prüfen, dass KEINE Portweiterleitungen auf den Server zeigen – Zugriff von außen nur per VPN (WireGuard/Tailscale).",
                    "Check in your router that NO port forwards point to the server – allow access from outside only via VPN (WireGuard/Tailscale)."),
                  "ports-total"))
    return out


def check_unraid() -> list[dict]:
    from .hoststore import host_kind
    if host_kind() != "unraid":
        return []  # Telnet, Freigaben usw. stehen nur bei Unraid an einem bekannten Ort
    out = []
    ident = parse_ini(f"{S.boot_config}/ident.cfg")
    if not ident:
        return [_f("info", "security", L("Unraid-Konfiguration nicht lesbar", "Unraid configuration not readable"),
                   L("/boot/config ist nicht in den Container gemountet – Unraid-spezifische Prüfungen übersprungen.",
                     "/boot/config is not mounted into the container – Unraid-specific checks skipped."),
                   L("Pfad /boot/config → /host/boot-config (nur lesend) im Template hinzufügen.",
                     "Add the path /boot/config → /host/boot-config (read-only) to the template."), "no-bootcfg")]
    if ident.get("USE_TELNET", "no") == "yes":
        out.append(_f("crit", "security", Txt("Telnet ist aktiviert", "Telnet is enabled"),
                      L("Telnet überträgt Root-Passwörter unverschlüsselt.", "Telnet sends root passwords unencrypted."),
                      L("Einstellungen → Verwaltungszugriff → Telnet: Nein", "Settings → Management Access → Use TELNET: No")))
    if ident.get("USE_SSL", "no") in ("no", ""):
        out.append(_f("warn", "security", Txt("WebGUI ohne HTTPS", "WebGUI without HTTPS"),
                      L("Das Root-Passwort wird beim Login unverschlüsselt übertragen.", "The root password is sent unencrypted when you log in."),
                      L("Einstellungen → Verwaltungszugriff → SSL/TLS verwenden: Ja (bzw. 'Strict').",
                        "Settings → Management Access → Use SSL/TLS: Yes (or 'Strict').")))
    if ident.get("USE_UPNP", "no") == "yes":
        out.append(_f("warn", "security", Txt("UPnP ist aktiviert", "UPnP is enabled"),
                      L("Dienste können selbstständig Ports im Router öffnen.", "Services can open ports in your router on their own."),
                      L("Einstellungen → Verwaltungszugriff → UPnP verwenden: Nein (außer du brauchst es bewusst).",
                        "Settings → Management Access → Use UPnP: No (unless you really need it).")))
    if ident.get("USE_SSH", "no") == "yes":
        sshd = read(f"{S.boot_config}/ssh/sshd_config") or ""
        pw_auth = not re.search(r"^\s*PasswordAuthentication\s+no", sshd, re.M | re.I)
        out.append(_f("info" if not pw_auth else "warn", "security",
                      Txt("SSH ist aktiviert" + (" (mit Passwort-Login)" if pw_auth else ""),
                          "SSH is enabled" + (" (with password login)" if pw_auth else "")),
                      L("SSH ist ok im LAN. Passwort-Logins sind anfällig für Brute-Force.",
                        "SSH is fine on the LAN. Password logins are vulnerable to brute force."),
                      L("SSH-Schlüssel einrichten und PasswordAuthentication no setzen – oder SSH deaktivieren, wenn ungenutzt.",
                        "Set up SSH keys and set PasswordAuthentication no – or disable SSH if you don't use it.")))
    shadow = read(f"{S.boot_config}/shadow")
    if shadow:
        for ln in shadow.splitlines():
            p = ln.split(":")
            if p[0] == "root" and len(p) > 1 and p[1] in ("", "!", "*"):
                out.append(_f("crit", "security", L("root hat kein Passwort", "root has no password"),
                              L("Jeder im Netz kann sich als Administrator anmelden.", "Anyone on the network can log in as administrator."),
                              L("Benutzer → root → Passwort setzen.", "Users → root → set a password."), "root-nopw"))
    pub = []
    for cfg in glob.glob(f"{S.boot_config}/shares/*.cfg"):
        sh = parse_ini(cfg)
        name = os.path.basename(cfg)[:-4]
        if sh.get("shareExport", "-") != "-" and sh.get("shareSecurity") == "public":
            pub.append(name)
        if sh.get("shareExportNFS", "-") != "-" and sh.get("shareSecurityNFS", "public") == "public":
            pub.append(f"{name} (NFS)")
    if pub:
        out.append(_f("warn", "security", L(f"{len(pub)} öffentliche Freigabe(n)", f"{len(pub)} public share(s)"),
                      L("Jeder im Netz darf lesen UND schreiben: ", "Anyone on the network can read AND write: ") + ", ".join(sorted(pub)),
                      L("Freigaben → Name → SMB-Sicherheit: 'Secure' oder 'Private' mit Benutzerkonten.",
                        "Shares → share name → SMB Security: 'Secure' or 'Private' with user accounts."), "public-shares"))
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
        return [_f("info", "security", L("Systemlog nicht lesbar", "System log not readable"),
                   L("/var/log ist nicht gemountet – Login-Prüfung übersprungen.", "/var/log is not mounted – login check skipped."),
                   L("Pfad /var/log → /host/log (nur lesend) im Template hinzufügen.",
                     "Add the path /var/log → /host/log (read-only) to the template."), "no-log")], {}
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
        out.append(_f("crit", "security", L("Erfolgreiche Logins aus dem Internet!", "Successful logins from the internet!"),
                      L("Anmeldungen von öffentlichen IP-Adressen: ", "Logins from public IP addresses: ")
                      + ", ".join(f"{ip} ({n}×)" for ip, n in ext_ok.items()),
                      L("Wenn du das nicht warst: sofort root-Passwort ändern, Portweiterleitungen im Router entfernen, SSH-Schlüssel prüfen.",
                        "If that wasn't you: change the root password right away, remove port forwards in your router, check SSH keys."),
                      "ext-login-ok"))
    if ext_fail:
        tot = sum(ext_fail.values())
        out.append(_f("crit", "security", L(f"{tot} fehlgeschlagene Logins aus dem Internet", f"{tot} failed logins from the internet"),
                      L("Dein Server wird von außen angegriffen – ein Port ist offenbar weitergeleitet. Top-Angreifer: ",
                        "Your server is being attacked from outside – a port is apparently being forwarded. Top attackers: ") +
                      ", ".join(f"{ip} ({n}×)" for ip, n in sorted(ext_fail.items(), key=lambda x: -x[1])[:5]),
                      L("Portweiterleitungen (22, 80, 443) im Router entfernen und Zugriff nur per VPN erlauben.",
                        "Remove port forwards (22, 80, 443) in your router and allow access only via VPN."), "ext-login-fail"))
    lan_fail = sum(n for ip, n in fails.items() if is_private_ip(ip))
    if lan_fail >= 5:
        out.append(_f("warn", "security", L(f"{lan_fail} fehlgeschlagene Logins aus dem LAN", f"{lan_fail} failed logins from the LAN"),
                      L("Von: ", "From: ") + ", ".join(f"{ip} ({n}×)" for ip, n in fails.items() if is_private_ip(ip)),
                      L("Prüfen, welches Gerät das ist (vertipptes Passwort, altes Skript – oder ein infiziertes Gerät).",
                        "Check which device this is (mistyped password, old script – or an infected device)."), "lan-login-fail"))
    if not fails:
        out.append(_f("ok", "security", L("Keine fehlgeschlagenen Logins im Log", "No failed logins in the log"), "", "", "logins-ok"))
    return out, {"failed": fails, "success": oks}


def check_containers(containers: list[dict], procs: list[dict]) -> list[dict]:
    out = []
    priv = [c["name"] for c in containers if c["privileged"] and not c["self"]]
    if priv:
        out.append(_f("warn", "security", L(f"{len(priv)} Container mit 'Privileged'-Modus", f"{len(priv)} container(s) in 'Privileged' mode"),
                      L("Diese Container haben vollen Zugriff auf den Host: ", "These containers have full access to the host: ") + ", ".join(priv),
                      L("Nur dort aktiv lassen, wo nötig (z. B. für Hardwarezugriff). Oft reicht ein einzelnes Gerät (--device=/dev/dri).",
                        "Only keep it on where needed (e.g. for hardware access). Often a single device is enough (--device=/dev/dri)."), "privileged"))
    sock = [c["name"] for c in containers if c["docker_sock"] and not c["self"]]
    if sock:
        out.append(_f("warn", "security", L(f"{len(sock)} Container mit Zugriff auf docker.sock", f"{len(sock)} container(s) with access to docker.sock"),
                      L("Zugriff auf den Docker-Socket = Root auf dem Server: ", "Access to the Docker socket = root on the server: ") + ", ".join(sock),
                      L("Nur vertrauenswürdige Images. Alternative: docker-socket-proxy mit eingeschränkten Rechten.",
                        "Only use trusted images. Alternative: docker-socket-proxy with restricted permissions."), "docker-sock"))
    loops = [f"{c['name']} ({c['restart_count']}×)" for c in containers if (c.get("restart_count") or 0) >= 5]
    if loops:
        out.append(_f("warn", "health", L("Container in Neustart-Schleife", "Container in a restart loop"), ", ".join(loops),
                      L("Logs des Containers prüfen.", "Check the container's logs."), "restart-loop"))
    unh = [c["name"] for c in containers if c.get("health") == "unhealthy"]
    if unh:
        out.append(_f("warn", "health", L("Container 'unhealthy'", "Container 'unhealthy'"), ", ".join(unh),
                      L("Logs prüfen bzw. Container neu starten.", "Check the logs or restart the container."), "unhealthy"))
    oom = [c["name"] for c in containers if c.get("oom_killed")]
    if oom:
        out.append(_f("warn", "health", L("Container wegen Speichermangel beendet (OOM)", "Container killed for running out of memory (OOM)"), ", ".join(oom),
                      L("Speicherlimit erhöhen oder Speicherverbrauch der Anwendung reduzieren.",
                        "Raise the memory limit or reduce the application's memory usage."), "oom"))
    now = time.time()
    old = [L(f"{c['name']} ({int((now - c['image_created']) / 86400)} Tage)", f"{c['name']} ({int((now - c['image_created']) / 86400)} days)")
           for c in containers
           if c.get("image_created") and now - c["image_created"] > 365 * 86400]
    if old:
        out.append(_f("info", "security", L(f"{len(old)} Container-Images älter als 1 Jahr", f"{len(old)} container image(s) older than 1 year"),
                      L("Alte Images enthalten oft bekannte Sicherheitslücken: ", "Old images often contain known security vulnerabilities: ")
                      + ", ".join(old[:10]) + (" …" if len(old) > 10 else ""),
                      L("Docker → 'Nach Updates suchen' oder das Projekt ist evtl. nicht mehr gepflegt.",
                        "Docker → 'Check for Updates' – or the project may no longer be maintained."), "old-images"))
    miners = sorted({f"{p['name']} (PID {p['pid']}{', ' + p['group_name'] if p.get('group_name') else ''})" for p in procs if MINERS.match(p["name"])})
    if miners:
        out.append(_f("crit", "security", L("Krypto-Miner-Prozess gefunden!", "Crypto miner process found!"), ", ".join(miners),
                      L("Betroffenen Container stoppen und löschen, Image-Quelle prüfen, Passwörter ändern.",
                        "Stop and delete the affected container, check where the image came from, change passwords."), "miner"))
    return out


def check_smart(smart: list[dict] | None) -> list[dict]:
    """SMART-Urteil wie in der Unraid-Spalte SMART (siehe disks.smart_verdict)."""
    from .disks import ID_KEY, flag_text
    out = []
    for r in smart or []:
        v = r.get("verdict") or {}
        if v.get("state") == "failed":
            out.append(_f("crit", "health", L(f"{r['name']}: SMART-Selbsttest FAILED", f"{r['name']}: SMART self-test FAILED"), r.get("id") or "",
                          L("Die Platte erwartet selbst ihren Ausfall: Backup prüfen und Platte ersetzen.",
                            "The disk itself expects to fail: check your backup and replace the disk."), f"smart-fail-{r['name']}"))
        elif v.get("state") == "error":
            flags = v.get("flags") or []
            only_crc = all(ID_KEY.get(f["id"]) == "crc" for f in flags)
            out.append(_f("warn", "health", L(f"SMART-Fehler auf {r['name']}", f"SMART error on {r['name']}"),
                          ", ".join(flag_text(f) for f in flags) + (f" · {r['id']}" if r.get("id") else ""),
                          L("Übertragungsfehler kommen fast immer vom SATA-Kabel oder Stecker: Kabel tauschen bzw. fest einstecken. "
                            "Steigt der Wert danach nicht mehr, ist die Platte in Ordnung. In Unraid lässt sich der Fehler quittieren (Klick auf den Daumen).",
                            "Transfer errors almost always come from the SATA cable or connector: replace or reseat the cable. "
                            "If the value stops rising, the disk is fine. In Unraid you can acknowledge the error (click the thumb).") if only_crc else
                          L("Backup prüfen und beobachten, ob der Wert steigt – dann Ersatz bestellen. In Unraid lässt sich der Fehler quittieren (Klick auf den Daumen); "
                            "NAS Pulse meldet sich wieder, sobald es schlechter wird.",
                            "Check your backup and watch whether the value rises – if it does, order a replacement. In Unraid you can acknowledge the error (click the thumb); "
                            "NAS Pulse alerts again as soon as it gets worse."), f"smart-err-{r['name']}"))
    return out


def check_health(snap: dict, smart: list[dict] | None = None) -> list[dict]:
    out = check_smart(smart)
    ur = (snap.get("disks") or {}).get("unraid")
    if ur:
        p = ur["parity"]
        if ur["num_disabled"] or ur["num_invalid"] or ur["num_missing"]:
            out.append(_f("crit", "health", L("Array-Problem: Platte deaktiviert/fehlt", "Array problem: disk disabled/missing"),
                          L(f"Deaktiviert: {ur['num_disabled']}, ungültig: {ur['num_invalid']}, fehlend: {ur['num_missing']}",
                            f"Disabled: {ur['num_disabled']}, invalid: {ur['num_invalid']}, missing: {ur['num_missing']}"),
                          L("Main-Seite in Unraid prüfen – Daten sind ohne Parität ungeschützt!",
                            "Check the Main page in Unraid – your data is unprotected without parity!"), "array-disabled"))
        for d in ur["devices"]:
            if d["errors"] > 0:
                out.append(_f("crit", "health", L(f"Lese-/Schreibfehler auf {d['name']}", f"Read/write errors on {d['name']}"),
                              L(f"{d['errors']} Fehler ({d['id'] or d['device']})", f"{d['errors']} errors ({d['id'] or d['device']})"),
                              L("SMART-Bericht prüfen, Kabel tauschen; Platte ggf. ersetzen.",
                                "Check the SMART report, swap cables; replace the disk if needed."), f"disk-err-{d['name']}"))
            if d["status"] and d["status"] not in ("DISK_OK", "DISK_NP", "DISK_NP_DSBL", "DISK_OK_NP"):
                out.append(_f("crit", "health", L(f"Platte {d['name']}: Status {d['status']}", f"Disk {d['name']}: status {d['status']}"), d["id"] or "",
                              L("Main-Seite in Unraid prüfen.", "Check the Main page in Unraid."), f"disk-st-{d['name']}"))
            if d.get("temp_state") in ("warn", "crit") and not d.get("spun_down"):  # Unraids eigene Grenzen
                crit = d["temp_state"] == "crit"
                out.append(_f("crit" if crit else "warn", "health",
                              L(f"{d['name']} {'überhitzt' if crit else 'ist heiss'}: {d['temp']:.0f} °C",
                                f"{d['name']} {'overheated' if crit else 'is hot'}: {d['temp']:.0f} °C"),
                              L(f"Unraid warnt ab {d['temp_hot'] + 1:.0f} °C, Alarm ab {d['temp_max'] + 1:.0f} °C (Settings → Disk Settings, auch pro Platte).",
                                f"Unraid warns from {d['temp_hot'] + 1:.0f} °C, alarm from {d['temp_max'] + 1:.0f} °C (Settings → Disk Settings, also per disk)."),
                              L("Gehäuselüftung prüfen; Platten über 50 °C altern deutlich schneller. Lüfter nach Plattentemperatur steuern: Seite Lüfter & Regeln.",
                                "Check the case airflow; disks above 50 °C age much faster. Control fans by disk temperature: Fans & rules page."),
                              f"disk-hot-{d['name']}"))
            elif d.get("temp_hot") is None and d["temp"] and d["temp"] >= (lim := S.t_disk_temp if d["rotational"] else S.t_nvme_temp):
                out.append(_f("warn", "health", L(f"{d['name']} ist heiss: {d['temp']:.0f} °C", f"{d['name']} is hot: {d['temp']:.0f} °C"),
                              L(f"Grenzwert {lim:.0f} °C", f"Limit {lim:.0f} °C"),
                              L("Gehäuselüftung prüfen; Platten über 50 °C altern deutlich schneller.",
                                "Check the case airflow; disks above 50 °C age much faster."), f"disk-hot-{d['name']}"))
        if p.get("last_check_ts") and not p["active"]:
            age = (time.time() - p["last_check_ts"]) / 86400
            if age > 95:
                out.append(_f("warn", "health", L(f"Letzte Paritätsprüfung vor {age:.0f} Tagen", f"Last parity check {age:.0f} days ago"),
                              L("Regelmäßige Prüfungen finden stille Fehler, bevor eine Platte ausfällt.",
                                "Regular checks find silent errors before a disk fails."),
                              L("Einstellungen → Scheduler → Paritätsprüfung monatlich/vierteljährlich.",
                                "Settings → Scheduler → Parity Check: monthly/quarterly."), "parity-old"))
            if p.get("last_errors"):
                out.append(_f("warn", "health", L(f"Letzte Paritätsprüfung fand {p['last_errors']} Fehler",
                                                  f"Last parity check found {p['last_errors']} errors"), "",
                              L("Nach unsauberem Herunterfahren normal – sonst Platten/Kabel/RAM prüfen.",
                                "Normal after an unclean shutdown – otherwise check disks/cables/RAM."), "parity-errors"))
    cpu = snap.get("cpu") or {}
    sens = snap.get("sensors") or {}
    if sens.get("cpu_temp") and sens["cpu_temp"] >= (sens.get("cpu_crit") or 100) - 3:
        out.append(_f("crit", "health", L(f"CPU an der Temperaturgrenze ({sens['cpu_temp']:.0f} °C)",
                                          f"CPU at its temperature limit ({sens['cpu_temp']:.0f} °C)"),
                      L("Die CPU drosselt ihren Takt, um sich zu schützen – Leistung geht verloren.",
                        "The CPU is lowering its clock speed to protect itself – you're losing performance."),
                      L("Kühler/Wärmeleitpaste prüfen, Power-Limits (PL1/PL2) im BIOS senken, Dauerlast-Verursacher drosseln.",
                        "Check the cooler/thermal paste, lower the power limits (PL1/PL2) in the BIOS, throttle sources of sustained load."), "cpu-hot"))
    if cpu.get("throttle_total"):
        out.append(_f("warn", "health", L(f"CPU hat {cpu['throttle_total']}× thermisch gedrosselt (seit Start von NAS Pulse)",
                                          f"CPU has thermally throttled {cpu['throttle_total']}× (since NAS Pulse started)"), "",
                      L("Kühlung verbessern oder Power-Limits senken.", "Improve cooling or lower the power limits."), "throttle"))
    mem = snap.get("mem") or {}
    if mem.get("swap_total") and mem.get("swap_percent", 0) > 50:
        out.append(_f("warn", "health", L("Swap stark genutzt", "Heavy swap usage"),
                      L(f"{mem['swap_percent']:.0f} % Swap belegt – RAM reicht nicht.", f"{mem['swap_percent']:.0f} % of swap in use – not enough RAM."),
                      L("Speicherhungrige Container begrenzen.", "Limit memory-hungry containers."), "swap"))
    logdir = S.host_log
    if os.path.isdir(logdir):
        try:
            st = os.statvfs(logdir)
            used = 100 - st.f_bavail / st.f_blocks * 100 if st.f_blocks else 0
            if used > 80:
                out.append(_f("warn", "health", L(f"Log-Speicher zu {used:.0f} % voll", f"Log storage {used:.0f} % full"),
                              L("/var/log liegt im RAM und ist klein. Ist er voll, funktionieren Docker/WebGUI nicht mehr richtig.",
                                "/var/log lives in RAM and is small. When it's full, Docker/WebGUI stop working properly."),
                              L("Ursache im Log suchen (meist ein Fehler, der sich wiederholt); Server neu starten leert /var/log.",
                                "Look for the cause in the log (usually a repeating error); rebooting the server clears /var/log."), "log-full"))
        except (OSError, AttributeError):
            pass
    return out


def run_all(snap: dict, containers: list[dict], procs: list[dict], smart: list[dict] | None = None) -> dict:
    findings: list[dict] = []
    conns = (snap.get("net") or {}).get("connections") or {}
    findings += check_ports(conns.get("listen", []), containers)
    findings += check_unraid()
    lf, logins = check_logins()
    findings += lf
    findings += check_containers(containers, procs)
    findings += check_health(snap, smart)
    for ip in conns.get("ssh_sessions", []):
        findings.append(_f("warn" if not is_private_ip(ip) else "info", "security", L(f"Aktive SSH-Sitzung von {ip}", f"Active SSH session from {ip}"), "",
                           L("Wenn du das nicht bist: Verbindung prüfen.", "If that's not you: check the connection."), f"ssh-{ip}"))
    weights = {"crit": 25, "warn": 8, "info": 0, "ok": 0}
    score = max(0, 100 - sum(weights[f["severity"]] for f in findings if f["category"] == "security"))
    health = max(0, 100 - sum(weights[f["severity"]] for f in findings if f["category"] == "health"))
    order = {"crit": 0, "warn": 1, "info": 2, "ok": 3}
    findings.sort(key=lambda f: (order[f["severity"]], f["category"]))
    return {"score": score, "health_score": health, "checked_ts": time.time(), "findings": findings, "logins": logins}
