# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
"""Prozesse -> Verbraucher-Gruppen (Container, VMs, Unraid-Dienste, Kernel),
Erklärungen ("Warum braucht das gerade so viel?") und Restzeit-Schätzung über Dateifortschritt."""
from __future__ import annotations

import os
import re
import stat
import sys
import time
from collections import deque

import psutil

from .hoststore import host_kind
from .i18n import L, Txt
from .util import Rate, read

CID_RX = re.compile(r"([0-9a-f]{64})")
VM_RX = re.compile(r"-name\s+(?:guest=)?([^,\s]+)")

UNRAID_SYSTEM = {
    "emhttpd", "shfs", "nginx", "php-fpm", "php", "smbd", "nmbd", "winbindd", "wsdd2", "wsdd", "nfsd", "rpc.mountd",
    "rpcbind", "sshd", "crond", "rsyslogd", "avahi-daemon", "acpid", "agetty", "udevd", "elogind-daemon",
    "dbus-daemon", "ntpd", "chronyd", "dockerd", "containerd", "containerd-shim", "containerd-shim-runc-v2",
    "docker-proxy", "libvirtd", "virtlogd", "apcupsd", "upsd", "upsmon", "mover", "move", "unraid-api",
    "monitor_nchan", "inotifywait", "ttyd", "unbalanced", "rc.docker", "sh", "bash", "sleep",
}

# ppid ist unter Linux billig (/proc/PID/stat), unter Windows extrem langsam -> nur unter Linux
PROC_ATTRS = ["pid", "name", "cmdline", "create_time", "memory_info", "nice"] + (["ppid"] if sys.platform.startswith("linux") else [])

MINERS = re.compile(r"^(xmrig|minerd|cpuminer|kdevtmpfsi|kinsing|ethminer|nbminer|t-rex|lolminer|phoenixminer|xmr-stak|ccminer|srbminer)", re.I)


# --------------------------------------------------------------------------- Wissensbasis
def _r(name=None, cmd=None, group=None, title="", detail="", tip="", sev="info", cat="load"):
    return {"name": re.compile(name, re.I) if name else None, "cmd": re.compile(cmd, re.I) if cmd else None,
            "group": re.compile(group, re.I) if group else None,
            "title": title, "detail": detail, "tip": tip, "sev": sev, "cat": cat}


RULES = [
    _r(name=MINERS.pattern, sev="crit", cat="security",
       title=Txt("Krypto-Miner erkannt: {proc}", "Crypto miner detected: {proc}"),
       detail=Txt("Der Prozessname gehört zu bekannter Mining-Software. Häufig ein Zeichen für einen kompromittierten Container.",
                  "The process name belongs to known mining software. Often a sign of a compromised container."),
       tip=Txt("Container sofort stoppen, Image-Herkunft prüfen, Passwörter ändern, offene Ports kontrollieren.",
               "Stop the container immediately, check where the image came from, change passwords, check open ports.")),
    _r(name=r"^Plex Transcoder$", title=Txt("Plex transkodiert ein Video", "Plex is transcoding a video"),
       detail=Txt("Ein Client kann das Original (Codec, Bitrate oder Untertitel) nicht direkt abspielen, also rechnet Plex das Video live um.",
                  "A client can't play the original directly (codec, bitrate or subtitles), so Plex is transcoding the video on the fly."),
       tip=Txt("Hardware-Transcoding aktivieren (Plex Pass + /dev/dri durchreichen), am Client 'Originalqualität' wählen, Untertitel als SRT statt PGS nutzen.",
               "Enable hardware transcoding (Plex Pass + pass through /dev/dri), choose 'Original' quality on the client, use SRT subtitles instead of PGS.")),
    _r(name=r"^Plex Media Scanner$", title=Txt("Plex durchsucht die Mediathek", "Plex is scanning the library"),
       detail=Txt("Neue oder geänderte Dateien werden eingelesen und Metadaten geladen.",
                  "New or changed files are being read in and metadata is being fetched."),
       tip=Txt("Bei Dauerlast: 'Bibliothek bei Änderungen automatisch scannen' deaktivieren oder Scans nachts planen.",
               "If the load persists: turn off 'Scan my library automatically' or schedule scans at night.")),
    _r(name=r"^Plex Media Server$", title=Txt("Plex Media Server arbeitet", "Plex Media Server is busy"),
       detail=Txt("Typisch: Vorschau-Thumbnails, Intro-/Abspann-Erkennung, Medienanalyse oder viele gleichzeitige Clients.",
                  "Typically: preview thumbnails, intro/credits detection, media analysis or many simultaneous clients."),
       tip=Txt("Plex → Einstellungen → Geplante Aufgaben: Thumbnails & Intro-Erkennung ins Wartungsfenster legen.",
               "Plex → Settings → Scheduled Tasks: move thumbnails & intro detection into the maintenance window.")),
    _r(name=r"ffmpeg", group=r"jellyfin|emby", title=Txt("{group} wandelt ein Video um (ffmpeg)", "{group} is transcoding a video (ffmpeg)"),
       detail=Txt("Transkodierung für einen Client oder Hintergrundaufgaben wie Trickplay-Bilder/Kapitelbilder.",
                  "Transcoding for a client, or background tasks like trickplay images/chapter images."),
       tip=Txt("Hardware-Beschleunigung (QSV/VAAPI/NVENC) in den Wiedergabe-Einstellungen aktivieren; Trickplay-Aufgabe nachts planen.",
               "Enable hardware acceleration (QSV/VAAPI/NVENC) in the playback settings; schedule the trickplay task at night.")),
    _r(name=r"ffmpeg|Tdarr_Node|Tdarr_Server", group=r"tdarr", title=Txt("Tdarr konvertiert Videos", "Tdarr is transcoding videos"),
       detail=Txt("Tdarr kodiert die Mediathek nach deinen Regeln um (z. B. nach H.265).",
                  "Tdarr re-encodes your library according to your rules (e.g. to H.265)."),
       tip=Txt("Anzahl CPU-Worker in Tdarr reduzieren oder GPU-Worker nutzen; Zeitplan auf die Nacht legen.",
               "Reduce the number of CPU workers in Tdarr or use GPU workers; schedule it for the night.")),
    _r(name=r"ffmpeg|HandBrakeCLI|ghb", title=Txt("Video wird umgewandelt ({proc})", "Video is being transcoded ({proc})"),
       detail=Txt("Ein Programm kodiert Video oder Audio um – sehr CPU-intensiv.",
                  "A program is re-encoding video or audio – very CPU-intensive."),
       tip=Txt("Hardware-Encoder verwenden oder die Aufgabe drosseln (Button 'Drosseln').",
               "Use a hardware encoder or throttle the task ('Throttle' button).")),
    _r(name=r"^(mover|move)$", cmd=None, cat="io",
       title=Txt("Unraid-Mover verschiebt Dateien vom Cache ins Array", "Unraid mover is moving files from the cache to the array"),
       detail=Txt("Beim Schreiben aufs Array wird jedes Mal die Parität mitberechnet – das ist langsam und erzeugt IO-Wait.",
                  "Every write to the array also updates parity – that's slow and causes IO wait."),
       tip=Txt("Normal. Zeitplan unter Einstellungen → Scheduler auf ruhige Zeiten legen; das Plugin 'Mover Tuning' kann die Priorität senken.",
               "Normal. Schedule it for quiet hours under Settings → Scheduler; the 'Mover Tuning' plugin can lower its priority.")),
    _r(name=r"^shfs$", cat="io", title=Txt("Unraid-Freigaben (shfs) unter Last", "Unraid shares (shfs) under load"),
       detail=Txt("Alle Zugriffe auf /mnt/user laufen durch shfs (FUSE). Viel Last = viele Dateizugriffe von Containern, PCs oder dem Mover.",
                  "All access to /mnt/user goes through shfs (FUSE). High load = lots of file access from containers, PCs or the mover."),
       tip=Txt("Container-Pfade auf /mnt/cache/… bzw. Exclusive Shares (Unraid 6.12+) umstellen – umgeht FUSE und spart CPU.",
               "Switch container paths to /mnt/cache/… or use exclusive shares (Unraid 6.12+) – bypasses FUSE and saves CPU.")),
    _r(name=r"^smbd$", cat="io", title=Txt("Dateiübertragung über SMB (Netzwerkfreigabe)", "File transfer over SMB (network share)"),
       detail=Txt("Ein PC/Mac greift auf Freigaben zu.", "A PC/Mac is accessing shares."),
       tip=Txt("Normal beim Kopieren. Ohne bewusste Übertragung: Indexdienste/Thumbnail-Erzeugung auf den Clients prüfen.",
               "Normal while copying. If you're not transferring anything: check indexing services/thumbnail generation on the clients.")),
    _r(name=r"^nfsd", cat="io", title=Txt("Dateiübertragung über NFS", "File transfer over NFS"),
       detail=Txt("Ein NFS-Client liest oder schreibt.", "An NFS client is reading or writing.")),
    _r(name=r"^rsync$", cat="io", title=Txt("rsync synchronisiert Dateien", "rsync is syncing files"),
       detail=Txt("Backup oder Kopierauftrag (z. B. Skript, Backup-Container, anderer Server).",
                  "Backup or copy job (e.g. a script, a backup container, another server)."),
       tip=Txt("Mit 'Drosseln' wird rsync auf niedrigste CPU- und IO-Priorität gesetzt, ohne es abzubrechen.",
               "'Throttle' sets rsync to the lowest CPU and IO priority without stopping it.")),
    _r(name=r"^rclone$", cat="io", title=Txt("rclone synchronisiert mit Cloud/Remote", "rclone is syncing with cloud/remote"),
       detail=Txt("Upload/Download zu einem Cloud-Speicher.", "Upload/download to cloud storage."),
       tip=Txt("--bwlimit und --transfers in der rclone-Konfiguration senken.", "Lower --bwlimit and --transfers in the rclone configuration.")),
    _r(name=r"^(borg|restic|kopia|duplicacy|duplicity|urbackup.*|Duplicati.*)$|Duplicati", cat="io",
       title=Txt("Backup läuft ({proc})", "Backup running ({proc})"),
       detail=Txt("Daten werden gelesen, komprimiert, verschlüsselt und übertragen.", "Data is being read, compressed, encrypted and transferred."),
       tip=Txt("Backups auf die Nacht legen; Kompression reduzieren.", "Schedule backups at night; reduce compression.")),
    _r(name=r"^(par2|unrar|7z|7za|7zz|unzip|unpack)$", cat="io",
       title=Txt("Download wird repariert/entpackt ({proc})", "Download is being repaired/unpacked ({proc})"),
       detail=Txt("Nach einem Usenet-/Torrent-Download werden Archive geprüft und entpackt.",
                  "After a Usenet/torrent download, archives are verified and unpacked."),
       tip=Txt("Normal nach Downloads. In SABnzbd/NZBGet Nice-/IONice-Parameter setzen.",
               "Normal after downloads. Set nice/ionice parameters in SABnzbd/NZBGet.")),
    _r(name=r"^(qbittorrent-nox|qbittorrent|transmission-daemon|deluged|rtorrent)$", cat="net",
       title=Txt("Torrent-Client aktiv", "Torrent client active"),
       detail=Txt("Down-/Upload oder Hash-Prüfung (Recheck) großer Dateien.", "Downloading/uploading or hash-checking (recheck) large files."),
       tip=Txt("Hash-Prüfung ist einmalig; Upload-Limits setzen.", "Hash checking is a one-off; set upload limits.")),
    _r(cmd=r"SABnzbd\.py|nzbget", cat="net", title=Txt("Usenet-Downloader arbeitet", "Usenet downloader is busy"),
       detail=Txt("Download, Reparatur oder Entpacken.", "Downloading, repairing or unpacking.")),
    _r(name=r"^qemu-system", title=Txt("Virtuelle Maschine '{vm}' arbeitet", "Virtual machine '{vm}' is busy"),
       detail=Txt("Die Last entsteht im Gast-Betriebssystem der VM.", "The load comes from the VM's guest operating system."),
       tip=Txt("Im Gast den Task-Manager prüfen. CPU-Pinning/Isolierung schützt Host und Container.",
               "Check the task manager inside the guest. CPU pinning/isolation protects the host and containers.")),
    _r(name=r"^kswapd", sev="warn", cat="mem", title=Txt("Arbeitsspeicher knapp – Kernel lagert aus", "Memory is low – kernel is swapping"),
       detail=Txt("kswapd versucht Speicher freizuräumen. Das bremst das ganze System.",
                  "kswapd is trying to free up memory. This slows down the whole system."),
       tip=Txt("Speicherhungrige Container begrenzen (--memory) oder RAM aufrüsten.",
               "Limit memory-hungry containers (--memory) or add more RAM.")),
    _r(name=r"^(unraidd|mdrecoveryd)", cat="io", title=Txt("Unraid-Array-Treiber berechnet Parität", "Unraid array driver is computing parity"),
       detail=Txt("Schreibzugriffe aufs Array, Paritätsprüfung oder Rebuild.", "Writes to the array, a parity check or a rebuild.")),
    _r(name=r"^(btrfs|xfsaild|z_wr|z_rd|txg_sync|zvol|arc_|dbu_evict|z_)", cat="io",
       title=Txt("Dateisystem arbeitet ({proc})", "File system is busy ({proc})"),
       detail=Txt("Btrfs/XFS/ZFS schreibt Daten weg, räumt auf oder prüft (Scrub).",
                  "Btrfs/XFS/ZFS is writing data, cleaning up or checking (scrub)."),
       tip=Txt("Bei Dauerlast laufende Scrubs/Balances prüfen.", "If the load persists, check for running scrubs/balances.")),
    _r(cmd=r"btrfs (scrub|balance)", cat="io", title=Txt("Btrfs-Scrub/Balance läuft", "Btrfs scrub/balance running"),
       detail=Txt("Alle Daten des Pools werden gelesen und geprüft.", "All data in the pool is being read and verified.")),
    _r(name=r"^kworker", cat="io", title=Txt("Kernel-Hintergrundarbeit", "Kernel background work"),
       detail=Txt("Meist Festplatten-, Dateisystem- oder Netzwerk-I/O.", "Mostly disk, file system or network I/O.")),
    _r(name=r"^(smartctl|hdparm)$", title=Txt("Festplatten werden abgefragt ({proc})", "Disks are being queried ({proc})"),
       detail=Txt("SMART-Werte oder Standby-Status werden gelesen.", "SMART values or standby status are being read.")),
    _r(name=r"^(find|updatedb|du|locate|cache_dirs)$", cat="io",
       title=Txt("Dateisystem wird durchsucht ({proc})", "File system is being scanned ({proc})"),
       detail=Txt("Z. B. Cache-Dirs-Plugin, Indexierung oder Größenberechnung.", "E.g. the Cache Dirs plugin, indexing or size calculation."),
       tip=Txt("Dynamix Cache Directories: große Ordner ausschließen.", "Dynamix Cache Directories: exclude large folders.")),
    _r(name=r"^(b3sum|sha256sum|md5sum|sha1sum|bunker|blake2|blake3)$", cat="io",
       title=Txt("Dateiintegrität wird geprüft", "File integrity is being checked"),
       detail=Txt("Prüfsummen werden berechnet (z. B. File-Integrity-Plugin).", "Checksums are being calculated (e.g. File Integrity plugin).")),
    _r(name=r"^(clamscan|clamd|freshclam)$", title=Txt("Virenscan läuft (ClamAV)", "Virus scan running (ClamAV)"),
       detail=Txt("Dateien werden auf Schadsoftware geprüft.", "Files are being checked for malware.")),
    _r(cmd=r"occ\s+preview|preview:generate", title=Txt("Nextcloud erzeugt Vorschaubilder", "Nextcloud is generating previews"),
       detail=Txt("Previews für Fotos/Videos werden berechnet.", "Previews for photos/videos are being generated.")),
    _r(cmd=r"cron\.php", group=r"nextcloud", title=Txt("Nextcloud-Hintergrundjobs (cron.php)", "Nextcloud background jobs (cron.php)"),
       detail=Txt("Dateiscan, Aufräumen, Benachrichtigungen.", "File scan, cleanup, notifications.")),
    _r(name=r"^(mariadbd|mysqld|postgres|redis-server|mongod)$", title=Txt("Datenbank arbeitet ({proc})", "Database is busy ({proc})"),
       detail=Txt("Viele Abfragen einer App (z. B. Nextcloud, Immich, Home Assistant Recorder).",
                  "Lots of queries from an app (e.g. Nextcloud, Immich, Home Assistant Recorder).")),
    _r(cmd=r"immich|machine.learning", group=r"immich", title=Txt("Immich analysiert Fotos", "Immich is analyzing photos"),
       detail=Txt("Gesichtserkennung, Smart-Search (CLIP), Thumbnails oder Video-Transkodierung nach einem Upload.",
                  "Face recognition, smart search (CLIP), thumbnails or video transcoding after an upload."),
       tip=Txt("Immich → Administration → Jobs: Parallelität senken; Hardware-Beschleunigung aktivieren.",
               "Immich → Administration → Jobs: lower the concurrency; enable hardware acceleration.")),
    _r(cmd=r"frigate|go2rtc", title=Txt("Frigate analysiert Kamerastreams", "Frigate is analyzing camera streams"),
       detail=Txt("Bewegungs-/Objekterkennung auf Videostreams.", "Motion/object detection on video streams."),
       tip=Txt("Coral-TPU/OpenVINO und Hardware-Decoding (preset-vaapi/qsv) nutzen.",
               "Use a Coral TPU/OpenVINO and hardware decoding (preset-vaapi/qsv).")),
    _r(name=r"^(ollama|ollama_llama_server|llama-server|text-generation)", title=Txt("KI-Modell rechnet (LLM)", "AI model is computing (LLM)"),
       detail=Txt("Ein Sprachmodell beantwortet gerade eine Anfrage.", "A language model is answering a request.")),
    _r(cmd=r"homeassistant", title=Txt("Home Assistant arbeitet", "Home Assistant is busy"),
       detail=Txt("Automationen, Integrationen oder Recorder-Datenbank.", "Automations, integrations or the recorder database.")),
    _r(name=r"^(syncthing)$", cat="io", title=Txt("Syncthing synchronisiert/scannt", "Syncthing is syncing/scanning"),
       detail=Txt("Ordner werden verglichen und abgeglichen.", "Folders are being compared and synced.")),
    _r(name=r"^(tesseract|ocrmypdf)$", title=Txt("Texterkennung (OCR) läuft", "Text recognition (OCR) running"),
       detail=Txt("Z. B. Paperless-ngx verarbeitet Dokumente.", "E.g. Paperless-ngx is processing documents.")),
    _r(cmd=r"(Radarr|Sonarr|Lidarr|Readarr|Prowlarr|Bazarr|Whisparr)", title=Txt("*arr-Dienst arbeitet", "*arr service is busy"),
       detail=Txt("Suche, Import oder Neuscan der Mediathek.", "Searching, importing or rescanning the library."),
       tip=Txt("'Ordner bei Aktualisierung neu scannen' auf 'nie/manuell' stellen.",
               "Set 'Rescan … Folder after Refresh' to 'Never' or 'After Manual Refresh'.")),
    _r(name=r"^(dockerd|containerd)$", title=Txt("Docker-Engine arbeitet", "Docker engine is busy"),
       detail=Txt("Image-Download/-Entpacken, Container-Start oder sehr viel Log-Ausgabe eines Containers.",
                  "Pulling/extracting images, starting containers or a container writing lots of log output."),
       tip=Txt("Container mit extrem vielen Logs finden; Log-Rotation (--log-opt max-size=50m) setzen.",
               "Find containers with extremely verbose logs; set up log rotation (--log-opt max-size=50m).")),
    _r(name=r"^docker-proxy$", cat="net", title=Txt("Docker-Portweiterleitung unter Last", "Docker port forwarding under load"),
       detail=Txt("Viel Traffic über einen veröffentlichten Container-Port.", "Lots of traffic through a published container port.")),
    _r(name=r"^(tar|gzip|pigz|zstd|xz|bzip2|pbzip2|lz4)$", cat="io",
       title=Txt("Archiv wird erstellt/entpackt ({proc})", "Archive is being created/unpacked ({proc})"),
       detail=Txt("Häufig ein Appdata-/Flash-Backup.", "Often an appdata/flash backup."),
       tip=Txt("Backup-Zeitplan prüfen; Kompressionsstufe senken.", "Check the backup schedule; lower the compression level.")),
    _r(name=r"^java$", title=Txt("Java-Anwendung arbeitet ({group})", "Java application is busy ({group})"),
       detail=Txt("Z. B. Minecraft-Server, UniFi-Controller, Jenkins.", "E.g. a Minecraft server, UniFi controller, Jenkins.")),
    _r(name=r"^(emhttpd|nginx|php-fpm)$", group=r"unraid", title=Txt("Unraid-Weboberfläche arbeitet", "Unraid web UI is busy"),
       detail=Txt("Viele offene WebGUI-Tabs oder Dashboard-Plugins erzeugen Last.", "Many open WebGUI tabs or dashboard plugins cause load."),
       tip=Txt("Nicht benötigte WebGUI-Tabs schließen.", "Close WebGUI tabs you don't need.")),
    _r(name=r"^(tailscaled|wireguard|openvpn)$", cat="net", title=Txt("VPN überträgt Daten", "VPN is transferring data"),
       detail=Txt("Verschlüsselung von Netzwerkverkehr kostet CPU.", "Encrypting network traffic costs CPU.")),
]


def match_rules(proc: dict, group: dict) -> list[dict]:
    out = []
    for r in RULES:
        if r["name"] and not r["name"].search(proc["name"] or ""):
            continue
        if r["cmd"] and not r["cmd"].search(proc["cmd"] or ""):
            continue
        if r["group"] and not r["group"].search(group["name"] or ""):
            continue
        fmt = {"proc": proc["name"], "group": group["name"], "vm": group["name"]}
        out.append({"title": str(r["title"]).format(**fmt), "detail": str(r["detail"]).format(**fmt),
                    "tip": str(r["tip"]).format(**fmt), "sev": r["sev"], "cat": r["cat"]})
        break  # erste (spezifischste) Regel gewinnt
    return out


# --------------------------------------------------------------------------- Restzeit
class EtaTracker:
    """Schätzt Fortschritt anhand der Leseposition in der größten geöffneten Datei (/proc/PID/fdinfo)."""

    MIN_SIZE = 20 * 1024 * 1024

    def __init__(self) -> None:
        self.hist: dict = {}
        self.cache: dict = {}

    def probe(self, pid: int, ctime: float) -> dict | None:
        now = time.monotonic()
        best = None
        gpu = False
        writes = None
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except Exception:
            return None
        for fd in fds[:1024]:
            try:
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if target.startswith(("/dev/dri/", "/dev/nvidia")):
                gpu = True
                continue
            if not target.startswith("/") or target.startswith(("/dev/", "/proc/", "/sys/")) or target.endswith("(deleted)"):
                continue
            try:
                st = os.stat(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode) or st.st_size < self.MIN_SIZE:
                continue
            info = read(f"/proc/{pid}/fdinfo/{fd}") or ""
            m_pos = re.search(r"pos:\s*(\d+)", info)
            m_fl = re.search(r"flags:\s*([0-7]+)", info)
            if not m_pos or not m_fl:
                continue
            pos, mode = int(m_pos.group(1)), int(m_fl.group(1), 8) & 3
            if mode != 0:
                if writes is None or st.st_size > writes[1]:
                    writes = (target, st.st_size)
                continue
            if 0 < pos <= st.st_size and (best is None or st.st_size > best[1]):
                best = (target, st.st_size, pos)
        res: dict = {"gpu": gpu}
        if writes:
            res["writing"] = {"file": os.path.basename(writes[0]), "size": writes[1]}
        if best:
            target, size, pos = best
            key = (pid, ctime, target)
            h = self.hist.setdefault(key, deque(maxlen=60))
            h.append((now, pos))
            rate = None
            if len(h) >= 2 and h[-1][0] - h[0][0] >= 4:
                dpos = h[-1][1] - h[0][1]
                rate = dpos / (h[-1][0] - h[0][0]) if dpos > 0 else 0.0
            res.update({"file": os.path.basename(target), "path": target, "size": size, "pos": pos,
                        "progress": round(pos / size * 100, 1), "rate_bps": round(rate) if rate is not None else None,
                        "eta_s": round((size - pos) / rate) if rate else None})
        self.cache[(pid, ctime)] = (now, res)
        return res

    def cached(self, pid: int, ctime: float, max_age: float = 15) -> dict | None:
        c = self.cache.get((pid, ctime))
        return c[1] if c and time.monotonic() - c[0] < max_age else None

    def prune(self, alive: set) -> None:
        for k in list(self.hist):
            if (k[0], k[1]) not in alive:
                del self.hist[k]
        for k in list(self.cache):
            if k not in alive:
                del self.cache[k]


# --------------------------------------------------------------------------- Sammler
class ProcCollector:
    def __init__(self) -> None:
        self.ncpu = psutil.cpu_count() or 1
        self.rate = Rate()
        self.cg_cache: dict = {}
        self.eta = EtaTracker()
        self.container_names: dict[str, str] = {}  # cid -> Name (vom Docker-Monitor)
        self.pid_container: dict[int, str] = {}     # Fallback über 'docker top'
        self.self_pid = os.getpid()
        self._last_eta = 0.0
        self.pid_names: dict[int, str] = {}

    def _container_of(self, pid: int, key) -> str | None:
        cid = self.cg_cache.get(key)
        if cid is None:
            txt = read(f"/proc/{pid}/cgroup") or ""
            m = CID_RX.search(txt)
            cid = m.group(1) if m else ""
            self.cg_cache[key] = cid
        return cid or self.pid_container.get(pid)

    def _group_key(self, p: dict) -> tuple[str, str]:
        if p["kthread"]:
            return "kernel", re.sub(r"\d+$", "", p["name"].split("/")[0]) or p["name"]
        if p["cid"]:
            return "container", p["cid"]
        if p["name"].startswith("qemu-system"):
            m = VM_RX.search(p["cmd"])
            return "vm", (m.group(1) if m else "VM")
        if p["name"] in UNRAID_SYSTEM or "/usr/local/emhttp" in p["cmd"] or "/usr/local/sbin/" in p["cmd"]:
            return "system", p["name"]
        return "host", p["name"]

    def collect(self) -> dict:
        now = time.monotonic()
        procs, alive = [], set()
        for proc in psutil.process_iter(PROC_ATTRS):
            try:
                i = proc.info
                cpu = proc.cpu_percent(None)
                try:
                    io = proc.io_counters()
                except Exception:
                    io = None
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            pid = i["pid"]
            if pid == 0:  # Windows "System Idle Process" / Linux-Scheduler
                continue
            ctime = i.get("create_time") or 0
            key = (pid, ctime)
            alive.add(key)
            name = i.get("name") or "?"
            cmd = " ".join(i.get("cmdline") or [])[:400]
            rb = self.rate((key, "r"), io.read_bytes, now) if io else 0.0
            wb = self.rate((key, "w"), io.write_bytes, now) if io else 0.0
            kthread = (i.get("ppid") == 2 or pid == 2) and not cmd
            p = {
                "pid": pid, "ppid": i.get("ppid"), "name": name, "cmd": cmd or f"[{name}]",
                "ctime": ctime, "cpu": round(cpu, 1),
                "mem": i["memory_info"].rss if i.get("memory_info") else 0,
                "nice": i.get("nice"),
                "read_bps": round(rb), "write_bps": round(wb), "kthread": kthread,
                "cid": None if kthread else self._container_of(pid, key),
                "self": pid == self.self_pid,
            }
            procs.append(p)
        self.rate.prune({(k, d) for k in alive for d in ("r", "w")})
        for k in list(self.cg_cache):
            if k not in alive:
                del self.cg_cache[k]
        self.pid_names = {p["pid"]: p["name"] for p in procs}

        # Restzeit nur für die "aktiven" Prozesse (teuer), max. alle 4 s
        do_eta = now - self._last_eta >= 4
        if do_eta:
            self._last_eta = now
            busy = sorted(procs, key=lambda p: -(p["cpu"] + (p["read_bps"] + p["write_bps"]) / 2e6))[:12]
            for p in busy:
                if not p["kthread"] and (p["cpu"] >= 5 or p["read_bps"] + p["write_bps"] > 1e6):
                    self.eta.probe(p["pid"], p["ctime"])
            self.eta.prune(alive)

        groups: dict = {}
        for p in procs:
            kind, gid = self._group_key(p)
            g = groups.get((kind, gid))
            if not g:
                name = self.container_names.get(gid, gid[:12]) if kind == "container" else gid
                if kind == "system" and gid in ("emhttpd", "nginx", "php-fpm") and host_kind() == "unraid":
                    name = "Unraid WebGUI"
                g = groups[(kind, gid)] = {"key": f"{kind}:{gid}", "kind": kind, "id": gid, "name": name, "cpu_raw": 0.0, "mem": 0,
                                           "read_bps": 0, "write_bps": 0, "nprocs": 0, "procs": [], "explanations": [], "gpu": False}
            g["cpu_raw"] += p["cpu"]
            g["mem"] += p["mem"]
            g["read_bps"] += p["read_bps"]
            g["write_bps"] += p["write_bps"]
            g["nprocs"] += 1
            g["procs"].append(p)
            p["group"] = g["key"]
            p["group_name"] = g["name"]

        for g in groups.values():
            g["procs"].sort(key=lambda p: -(p["cpu"] + (p["read_bps"] + p["write_bps"]) / 5e6))
            g["cpu"] = round(g["cpu_raw"] / self.ncpu, 2)
            g["cpu_cores"] = round(g["cpu_raw"] / 100, 2)
            seen = set()
            for p in g["procs"][:8]:
                eta = self.eta.cached(p["pid"], p["ctime"])
                if eta:
                    p["eta"] = eta
                    g["gpu"] = g["gpu"] or eta.get("gpu", False)
                busy = p["cpu"] >= 15 or p["read_bps"] + p["write_bps"] > 5e6
                always = re.match(r"^(mover|move|rsync|par2|unrar|qemu-system|kswapd)", p["name"]) and p["cpu"] >= 1
                if MINERS.match(p["name"]) or busy or always:
                    for e in match_rules(p, g):
                        if e["title"] in seen:
                            continue
                        seen.add(e["title"])
                        if eta and eta.get("progress") is not None:
                            e["progress"] = eta["progress"]
                            e["eta_s"] = eta.get("eta_s")
                            e["file"] = eta.get("file")
                        if eta and eta.get("gpu"):
                            e["gpu"] = True
                        e["proc"] = p["name"]
                        e["pid"] = p["pid"]
                        e["ctime"] = p["ctime"]
                        g["explanations"].append(e)
                    if not g["explanations"] and p["cpu"] >= 50 and not p["self"]:
                        e = {"title": L(f"{p['name']} nutzt viel CPU", f"{p['name']} is using a lot of CPU"), "sev": "info", "cat": "load",
                             "detail": L("Für diesen Prozess ist keine typische Ursache hinterlegt. Unten siehst du Befehlszeile und Laufzeit.",
                                         "No typical cause is known for this process. Below you can see its command line and runtime."),
                             "tip": "", "proc": p["name"], "pid": p["pid"], "ctime": p["ctime"]}
                        if eta and eta.get("progress") is not None:
                            e.update(progress=eta["progress"], eta_s=eta.get("eta_s"), file=eta.get("file"))
                        g["explanations"].append(e)
                        seen.add(e["title"])
            del g["cpu_raw"]
        glist = sorted(groups.values(), key=lambda g: -(g["cpu"] + (g["read_bps"] + g["write_bps"]) / 4e7))
        return {"groups": glist, "procs": procs, "nprocs": len(procs)}
