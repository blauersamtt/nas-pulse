[English](README.md) · **Deutsch**

# NAS Pulse

<img src="app/static/icon.png" width="72" align="right" alt="">

*Made with ♥ by zerokool · AGPL-3.0 · Monitoring dashboard for Unraid and any Linux server running Docker (UI in German and English).*

**Projektseite mit Anleitung:** [zerokool.ch/projekte/nas-pulse](https://zerokool.ch/projekte/nas-pulse/)


Monitoring-Container für Unraid und andere Linux-Server mit Docker (Debian, Ubuntu, Proxmox, OpenMediaVault, TrueNAS SCALE …). Läuft auf Intel/AMD (amd64) und ARM (arm64, z. B. Raspberry Pi 4/5). Eine Weboberfläche, die zeigt:

- **CPU** – Gesamtlast, jeder Kern (P-Kerne mit HT-Paaren, E-Kerne wie im Unraid-Dashboard), Takt, Temperatur pro Kern, Drosselung (Thermal Throttling)
- **RAM** – eigene Seite wie bei der CPU: belegt, verfügbar, Datei-Cache, ZFS-ARC, gemeinsam/tmpfs, Swap, wer wie viel belegt (Docker, VMs, Prozesse), die letzten 24 Stunden mit Spitze und Uhrzeit
- **Strom** – CPU-Paket per Intel RAPL, Gesamtverbrauch über USV (apcupsd oder NUT) oder CPU + eingestellter Rest, Kosten heute/Woche/Monat/Jahr mit Hochrechnung, *geschätzter* Verbrauch pro Container/Dienst
- **Temperaturen & Lüfter** – alle Sensoren (coretemp, NVMe, Mainboard, GPU), Plattentemperaturen aus Unraid bzw. hwmon
- **Netzwerk** – jede Schnittstelle mit Auslastung, wer verbunden ist (SMB/NFS/SSH), offene Ports, Traffic je Container
- **Mehrere Server** – weitere Server (z. B. offsite über Tailscale) einbinden und oben links beim Namen umschalten; Warnung, wenn einer nicht mehr antwortet
- **Lüfter & Regeln** – Drehzahlen mit Verlauf; Lüfter nach Plattentemperatur steuern (Kurve oder fester Wert), Lüfter ausmessen; eigene Wenn-dann-sonst-Regeln, die auch Nachrichten senden oder Container pausieren. Mit Notbremse und Rückgabe ans BIOS
- **Plattengesundheit** – SMART-Werte (wiederzugewiesene, schwebende, unlesbare Sektoren, CRC, SSD-Abnutzung) mit Warnung, sobald eine Platte schlechter wird; liest Unraids eigene Prüfung bzw. auf anderen Servern smartctl (mit `--smart`), weckt keine Platte. Auf Unraid folgen Hitzewarnungen und „SMART-Fehler“ genau dem Unraid-Dashboard: dieselben Temperaturgrenzen (auch pro Platte), dieselben überwachten Attribute, in Unraid quittierte Fehler bleiben still, bis sie schlechter werden
- **Speicher-Prognose** – Zuwachs pro Monat und „voll in ca. …“ für Array und Pools bzw. jedes Dateisystem, aus dem Belegungsverlauf
- **Schlafen & Aufwachen** (Unraid) – wie lange die Platten geschlafen haben, wie oft sie aufgewacht sind und wer sie vermutlich geweckt hat
- **Backup-Wächter** – Backups melden sich per geheimer Adresse; Warnung, wenn eines ausbleibt oder fehlschlägt
- **Container-Updates** – prüft alle 6 h, ob es neuere Images gibt (Docker Hub, ghcr.io, lscr.io …); Hinweis mit Link zu Unraid
- **Wochenbericht** – jeden Montag per ntfy/Gotify/Discord: Strom und Kosten, Ausfälle, Spitzenlast, Plattentemperaturen, Speicher, Backups, Updates
- **Morgen-Bericht** – wahlweise jeden Morgen kurz der Vortag: Spitzen bei CPU, RAM und Strom mit Uhrzeit, die grössten CPU- und RAM-Verbraucher, Datenmenge, Internet-Ausfälle, Meldungen
- **Messsteckdose** – Shelly (Gen1–3) oder Tasmota misst den echten Gesamtverbrauch, wenn keine USV da ist
- **Glasfaser-Modem** – Sagemcom-Boxen (z. B. Fiber Box X6): Empfangs- und Sendepegel der Faser mit 24-h-Verlauf, Modultemperatur, Firmware, WAN-IP, IPv6-Präfix; Meldung bei schwachem Signal, Ausfall oder neuer IP. Ohne Passwort – nur was auch die Login-Seite zeigt
- **UniFi** – UDM, UDM Pro/SE, UCG oder Cloud Key: alle Geräte mit Status, CPU, RAM, Firmware-Updates, Clients je Access Point und Switch, Internet-Durchsatz, Latenz, Anbieter, Clients nach Datenverkehr; Meldung, wenn ein Gerät ausfällt. Nur lesend, über den offiziellen API-Key
- **Internet** – Online-Status, Latenz, Paketverlust, DNS, öffentliche IP, Ausfälle, Speedtest
- **Speicher** – Unraid: Array-Status, jede Platte (Temperatur, Fehler, Belegung), Paritätsprüfung mit Restzeit. Andere Server: Dateisysteme mit Belegung, Platten mit Modell, Grösse und Temperatur. Überall Live-Lese-/Schreibraten
- **Wer verbraucht was** – jeder Prozess wird seinem Docker-Container, seiner VM oder dem System-Dienst zugeordnet
- **Warum** – eine Wissensbasis erklärt typische Lastverursacher (Plex-Transcode, Tdarr, Mover, Parität, shfs, SMB, Backups, Miner …) auf Deutsch
- **Wie lange noch** – Paritätsprüfung aus Unraid; bei Prozessen, die eine große Datei lesen (ffmpeg, Transcoder, Kopien), aus der Leseposition in der Datei
- **Eingreifen** – Container starten/stoppen/neu starten/pausieren, CPU und RAM begrenzen, Logs; Prozesse drosseln (niedrigste Priorität), beenden, abschießen – als Symbol-Knöpfe mit Tooltip
- **Sicherheit** – riskante offene Ports, Telnet/SSH/HTTPS/UPnP, Root-Passwort, öffentliche Freigaben, fehlgeschlagene Logins aus dem Internet, privilegierte Container, Neustart-Schleifen, alte Images, Krypto-Miner
- **Auswertung** – Tag, Woche, Monat, Jahr: Kosten, Energie, Ø Leistung, CPU, Temperatur, Datenmenge, Internet-Ausfälle, Verbraucher, Vergleich mit dem Zeitraum davor, CSV-Export. Stundenwerte bleiben 5 Jahre erhalten, auch wenn der Rohverlauf kürzer aufbewahrt wird
- **Verlauf & Alarme** – 7 Tage Verlauf in voller Auflösung, Top-Verbraucher im Zeitraum, Ereignisprotokoll (inkl. aller Eingriffe), Benachrichtigungen per ntfy/Gotify/Discord
- **Ruhige Tabellen** – Listen sortieren sich nur alle 10 Sekunden neu und halten still, solange die Maus darauf ist
- **Sprache** – Oberfläche auf Deutsch und Englisch – folgt dem Browser, fest einstellbar unter Einstellungen → Sprache oder mit `NP_LANG=de|en`

## Installation auf Unraid

Das fertige Image liegt auf `ghcr.io/blauersamtt/nas-pulse` (amd64 und arm64) – nichts selbst bauen nötig.
Anderer Linux-Server? → [weiter unten](#installation-auf-anderen-linux-servern).

### Am schnellsten: ein Befehl

Im Unraid-Terminal (oben rechts `>_`):

```bash
bash <(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)
```

Legt den Container genau wie das Template an (mit Eintrag unter *Docker → Edit* und Updates wie gewohnt), übernimmt die Zeitzone von Unraid, schaltet die Lüftersteuerung frei und zeigt am Ende Adresse, Passwort und einen **Verbindungscode** für einen zweiten Server. Ist NAS Pulse schon installiert, zeigt der Befehl nur den Code und schaltet auf Wunsch die Lüftersteuerung frei. Optionen: `--nur-lesen` bzw. `--read-only` (Lüfter nicht steuern), `--port 8766`, `--help`. Der Installer spricht Deutsch oder Englisch – je nach Spracheinstellung bzw. Zeitzone des Servers, fest mit `NP_LANG=de` vor `bash`.

### Oder von Hand: 1. Template holen

Im Unraid-Terminal (oben rechts `>_`):

```bash
wget -O /boot/config/plugins/dockerMan/templates-user/my-NAS-Pulse.xml \
  https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/nas-pulse.xml
```

### 2. Container anlegen

**Docker → Add Container → Template: NAS-Pulse** wählen, Passwort eintragen, **Apply**.
Name, Logo und alle Einstellungen sind schon ausgefüllt. Updates gibt es danach wie bei jedem
anderen Container über *Check for Updates*.

### Selbst bauen (optional)

```bash
git clone https://github.com/blauersamtt/nas-pulse && docker build -t nas-pulse nas-pulse
```

Dann im Template bei *Repository* `nas-pulse` statt `ghcr.io/blauersamtt/nas-pulse:latest` eintragen.

## Installation auf anderen Linux-Servern

Voraussetzung: Docker läuft. Getestet ist NAS Pulse vor allem auf Unraid – auf anderen Systemen
läuft alles ausser den Unraid-Teilen (Array, Parität, Schlafen der Platten, Unraid-Sicherheitsprüfungen).
Synology und QNAP sind ungetestet.

### Ein Befehl

Als root bzw. mit `sudo`:

```bash
sudo bash -c "$(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)"
```

Legt den Container `nas-pulse` an (Daten unter `/opt/nas-pulse`, Zeitzone des Servers, Lüftersteuerung frei)
und zeigt Adresse, Passwort und Verbindungscode. Optionen hinten anhängen, z. B. `… install.sh)" -- --smart`: `--smart` (SMART-Werte, Container läuft dafür
privilegiert), `--nur-lesen` bzw. `--read-only`, `--port 8766`. **Update:** denselben Befehl nochmals ausführen – er lädt die
neue Version und erstellt den Container neu; Einstellungen und Verlauf bleiben.

### Oder mit Docker Compose

```bash
mkdir nas-pulse && cd nas-pulse
wget https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/docker-compose.yml
docker compose up -d
docker logs nas-pulse   # zeigt das erzeugte Passwort
```

Update: `docker compose pull && docker compose up -d`. Die Datei erklärt jede Zeile; für Lüftersteuerung
bei `/sys` das `:ro` weglassen, für SMART `privileged: true` einkommentieren.

**Plattentemperaturen** liefert Linux für NVMe von selbst, für HDD und SATA-SSD mit dem Kernelmodul
`drivetemp` (`modprobe drivetemp`, dauerhaft: `echo drivetemp > /etc/modules-load.d/drivetemp.conf`).

## Android-App

Die APK steht unter [Releases](https://github.com/blauersamtt/nas-pulse/releases). Lokale IP oder
Tailscale-Adresse eintragen – die jeweils andere füllt die App selbst aus.

## Öffnen

`http://<IP-des-Servers>:8765` – Passwort wie eingetragen. Wurde keins gesetzt, steht ein
zufälliges im Container-Log und in `initial_password.txt` im Datenordner
(Unraid: `/mnt/user/appdata/nas-pulse`, sonst `/opt/nas-pulse` bzw. `./data`).

In der dunklen Leiste links (auf dem Handy unten, seitlich wischbar): Mond/Sonne schaltet Hell/Dunkel um, die Palette wählt die
Farben (Schwarz-Weiß, Pastell, Ozean, Salbei). Beides merkt sich der Browser. Die Kacheln oben
sind anklickbar und führen zur passenden Detailseite.

## Update

Unraid → **Docker** → **Check for Updates** → bei NAS Pulse **Apply Update**. Einstellungen und Verlauf bleiben erhalten (`/mnt/user/appdata/nas-pulse`).
Andere Linux-Server: siehe [oben](#installation-auf-anderen-linux-servern).

## Einstellungen

Fast alles lässt sich direkt in NAS Pulse unter **Einstellungen** (Schieberegler-Symbol im Dock)
ändern: Strompreis und Gemeinde, Benachrichtigungen samt Testnachricht, Warnschwellen, Eingriffe
an/aus, Verlauf, Internet-Prüfung, USV, die Sprache und das Passwort. Änderungen gelten sofort, ohne Neustart,
und liegen in `/config/settings.json` bzw. `/config/password.json` – sie überstehen also Updates.

- Ein in der Oberfläche gesetzter Wert hat Vorrang vor dem Template. „zurücksetzen" holt den
  Template-Wert zurück.
- `NP_ALLOW_ACTIONS=0` im Template ist eine harte Sperre: Eingriffe lassen sich dann auch in der
  Oberfläche nicht einschalten.
- Passwort vergessen? `/mnt/user/appdata/nas-pulse/password.json` löschen und den Container neu
  starten, dann gilt wieder `NP_PASSWORD`.
- Port, Pfade und Demo-Modus gibt es nur im Template.
- Oberfläche auf Deutsch und Englisch – folgt dem Browser, fest einstellbar unter Einstellungen → Sprache oder mit `NP_LANG=de|en`.

### Umgebungsvariablen (Startwerte)

| Variable | Standard | Bedeutung |
|---|---|---|
| `NP_PASSWORD` | – | Login-Passwort. Leer = zufällig erzeugt |
| `NP_PORT` | `8765` | Port der Weboberfläche |
| `NP_LANG` | – | Sprache der Oberfläche: `de` oder `en`. Leer = folgt dem Browser (auch unter Einstellungen → Sprache) |
| `NP_GEMEINDE` | – | **Schweiz:** Gemeinde, PLZ oder BFS-Nummer → Strompreis automatisch von der ElCom (geht auch in der Oberfläche) |
| `NP_PRICE_KWH` | `0.30` | Fester Strompreis pro kWh, gilt ohne Gemeinde |
| `NP_POWER_EXTRA_W` | `0` | Restlicher Verbrauch in Watt (Platten, Mainboard, Netzteil), wird ohne USV zur CPU-Messung addiert |
| `NP_TARIFF_CATEGORY` | `H4` | ElCom-Verbrauchsprofil H1–H8 |
| `NP_VAT` | `8.1` | MWST in %, wird auf den ElCom-Tarif aufgeschlagen |
| `NP_CURRENCY` | – | Leer = CHF mit Gemeinde, sonst €; oder fest `CHF`/`EUR` |
| `NP_PLUG_URL` | – | Shelly-/Tasmota-Steckdose für den Gesamtverbrauch, z. B. `http://192.168.1.50` |
| `NP_WEEKLY_REPORT` | `1` | Wochenbericht montags um 8 Uhr (braucht `NP_NOTIFY_URL`) |
| `NP_MORNING_REPORT` | `0` | Morgen-Bericht über den Vortag (braucht `NP_NOTIFY_URL`) |
| `NP_MORNING_HOUR` | `7` | Stunde für den Morgen-Bericht (0–23, Zeitzone des Servers) |
| `NP_BACKUP_MAX_DAYS` | `2` | Warnen, wenn ein Backup so viele Tage ausbleibt |
| `NP_MODEM_URL` | – | Sagemcom-Glasfasermodem, z. B. `http://192.168.1.1` (geht auch in der Oberfläche) |
| `NP_UNIFI_URL` | – | Adresse der UniFi-Konsole, z. B. `https://192.168.1.1` (geht auch in der Oberfläche) |
| `NP_UNIFI_KEY` | – | API-Key aus UniFi Network → Control Plane → Integrations |
| `NP_UNIFI_SITE` | – | Site-Name, leer = die erste |
| `NP_UNIFI_TLS_VERIFY` | `0` | `1` = Zertifikat der Konsole prüfen |
| `NP_ALLOW_ACTIONS` | `1` | `0` = nur anzeigen, keine Eingriffe |
| `NP_NOTIFY_URL` | – | ntfy (`https://ntfy.sh/thema`), Gotify (`https://host/message?token=…`) oder Discord-Webhook |
| `NP_ALERT_CPU_TEMP` | `90` | Alarm ab CPU-Temperatur (°C) |
| `NP_ALERT_CPU_LOAD` | `90` | Alarm bei CPU-Last (%) länger als 5 min |
| `NP_ALERT_MEM` | `90` | Alarm bei RAM-Belegung (%) |
| `NP_ALERT_DISK_TEMP` | `55` | Alarm ab Plattentemperatur (°C) |
| `NP_ALERT_NVME_TEMP` | `70` | Alarm ab NVMe-Temperatur (°C) |
| `NP_APCUPSD` | `127.0.0.1:3551` | apcupsd (Unraid-Standard-USV-Dienst) |
| `NP_NUT` | – | NUT-Server, z. B. `127.0.0.1:3493` |
| `NP_PING_TARGETS` | `1.1.1.1,8.8.8.8,9.9.9.9` | Ziele für Internet-Latenz |
| `NP_HISTORY_DAYS` | `7` | Aufbewahrung des Verlaufs |
| `NP_INTERVAL` | `2` | Aktualisierung in Sekunden |
| `NP_DEMO` | `0` | `1` = Demo-Daten (zum Ausprobieren ohne Unraid) |

## Mehrere Server (z. B. Offsite-Server über Tailscale)

Auf jedem Server läuft ein eigenes NAS Pulse. Eines davon ist die Hauptinstanz, über die du alle anschaust:

1. Auf dem zweiten Server im Unraid-Terminal den Einrichtungsbefehl von oben ausführen. Er gibt am Ende einen **Verbindungscode** aus (enthält Tailscale-Adresse und Schlüssel).
2. In der Hauptinstanz unter **Einstellungen → Server** den Code ins Feld „Verbindungscode oder Schlüssel“ einfügen → **Verbinden**. (Von Hand geht auch: Adresse `http://100.x.y.z:8765` plus Schlüssel aus *Einstellungen → Server* des anderen NAS Pulse.)
3. Oben links auf den Servernamen klicken und umschalten. Alle Seiten zeigen dann den gewählten Server – Live-Daten, Verlauf, Lüfter, Backups, Einstellungen.

Nur die Hauptinstanz muss den anderen Server erreichen (der Browser nicht). Antwortet ein Server 3 Minuten lang nicht, warnt die Hauptinstanz. Der Schlüssel gibt vollen Zugriff – wie ein Passwort behandeln; „Neu erzeugen“ macht den alten ungültig.

## Lüfter steuern & Regeln

Unter **Lüfter & Regeln** stehen alle Lüfteranschlüsse des Mainboards mit Drehzahl. Zum Steuern braucht es:

1. Den Treiber des Mainboard-Chips. Ohne Plugin im Unraid-Terminal (andere Server: mit `sudo`): `modprobe nct6775` (Gigabyte meist `modprobe it87`); NAS Pulse zeigt den passenden Befehl samt Zeile für `/boot/config/go` an, damit er Neustarts übersteht. Alternativ Plugin **Dynamix System Temperature** → „Detect“ → „Load drivers“. Im BIOS die Anschlüsse auf **PWM** stellen.
2. Schreibzugriff: Docker → NAS Pulse → Edit → „Show more settings“ → Pfad **sys** → Access Mode **Read/Write** (Compose: bei `/sys` das `:ro` weglassen; der Ein-Befehl-Installer macht das von selbst).
3. In NAS Pulse die Steuerung einschalten, bei den gewünschten Lüftern „NAS Pulse steuert“ wählen, Minimum und Grundwert setzen, speichern. „Messen“ zeigt, ab wie viel Prozent ein Lüfter dreht.

**Leistung von Hand:** Regler auf 30–100 % stellen und „Übernehmen“ – alle Lüfter bleiben auf diesem Wert, bis du auf „Beenden“ klickst (auch nach einem Neustart), oder auf Wunsch nur 15 min, 1 h oder 4 h. „Volle Leistung“ setzt direkt 100 %. Das geht auch mit nicht ausgewählten Lüftern und bei ausgeschalteter Steuerung; Lüfter-Regeln ruhen so lange, Notbremse und Minimum gelten weiter. Hängt eine Pumpe an einem Anschluss, dort das Minimum auf 100 % setzen.

Regeln lesen sich wie Sätze, z. B. *Wenn heisseste Festplatte über 40 °C, dann Platten-Lüfter auf 80 %* oder *Wenn Paritätsprüfung läuft, dann alle auf 70 %*. Als Aktion gehen: Lüfter fest, Lüfter nach Kurve, Nachricht senden, Container pausieren/fortsetzen/stoppen/starten. Für denselben Lüfter gewinnt der höchste Wert.

Sicherheitsnetz: Ab der Alarmgrenze (Einstellungen → Alarme) laufen alle gesteuerten Lüfter mit 100 %. Steht ein gesteuerter Lüfter, gibt es eine Meldung. Beim Ausschalten oder Beenden des Containers bekommt das BIOS die Lüfter zurück. Hängt ein Lüfter danach auf „volle Drehzahl“ oder „manuell“, bringt ihn der Knopf **Ans BIOS** zurück auf die BIOS-Kurve. Nicht gleichzeitig mit *Dynamix Auto Fan Control* dieselben Lüfter steuern.

## Backups überwachen

Unter **Speicher → Backups → Einrichten** steht eine geheime Adresse. Jedes Backup ruft sie nach dem Lauf auf, `NAME` ersetzt du durch einen eigenen Namen:

```sh
curl -fsS -m 10 "http://SERVER:8765/api/hb/GEHEIM/appdata"
```

- **User Scripts**: die Zeile ans Ende des Backup-Skripts.
- **Appdata Backup (Plugin)**: die Zeile in ein kleines Skript schreiben und als „Post-run script“ eintragen.
- **Duplicacy (Web)**: Option „Send report after completion“ einschalten, Adresse mit dem Namen `duplicacy` eintragen (`…/api/hb/<token>/duplicacy`). NAS Pulse liest Erfolg/Fehler, Dateien, Grösse und Dauer aus dem Bericht und legt pro Ordner und Speicher einen Eintrag an.
- **Duplicati**: `send-http-url` = Adresse, `send-http-level` = `Success`.
- Fehler melden: `?status=fail&msg=Text`. Seltene Backups: `?days=7` (sonst gilt Einstellungen → Backups, Standard 2 Tage).

## Messsteckdose (Shelly / Tasmota)

Ohne USV misst NAS Pulse nur den Prozessor. Hängt der Server an einer Shelly- oder Tasmota-Steckdose, unter **Einstellungen → Strompreis → Messsteckdose** ihre Adresse eintragen (z. B. `http://192.168.1.50`), **Steckdose testen**, **Speichern**. Die Steckdose darf für das lokale Netz kein Passwort verlangen. Eine USV hat Vorrang.

## Modem einbinden (Sagemcom, z. B. Fiber Box)

In NAS Pulse unter **Einstellungen → Modem** die Adresse eintragen (meist `http://192.168.1.1`), **Verbindung testen**, **Speichern**. Die Werte erscheinen auf der Seite **Netzwerk**. NAS Pulse liest dafür über den eingebauten Gast-Zugang genau die Werte, die das Modem auf seiner Login-Seite allen zeigt; dein Modem-Passwort wird nicht gebraucht. Traffic, Laufzeit und angeschlossene Geräte gibt das Modem ohne Admin-Anmeldung nicht heraus.

Empfangspegel: −8 bis −25 dBm ist gut, darunter wird es knapp, unter −27 dBm drohen Abbrüche.

## UniFi einbinden

1. In UniFi Network: **Einstellungen → Control Plane → Integrations → API-Key erstellen** und kopieren.
2. In NAS Pulse: **Einstellungen → UniFi** die Adresse der Konsole eintragen und den Schlüssel einfügen. UDM/UCG/Cloud Key: deren IP, z. B. `https://192.168.1.1`. **UniFi OS Server** (Windows/Linux): `https://IP-des-Rechners:11443`.
3. **Verbindung testen**, dann **Speichern**. Die Seite **UniFi-Netz** zeigt Geräte, Clients und Internet.

NAS Pulse nutzt die offizielle Network-Schnittstelle (UniFi Network ab Version 9) und liest nur. Der Schlüssel liegt in `settings.json` im Datenordner und wird nie an den Browser geschickt. Datenraten je Client, Latenz und Anbieter kommen aus der älteren Schnittstelle der Konsole; gibt sie die mit dem API-Key nicht heraus, fehlen nur diese Werte. Die UDM nutzt ein selbst ausgestelltes Zertifikat, darum ist „Zertifikat prüfen“ standardmässig aus.

## Strompreis automatisch (Schweiz)

Unter **Strom & Sensoren → Strompreis** die Gemeinde oder PLZ eingeben. NAS Pulse holt den
Tarif des Netzbetreibers aus den offenen Daten der Eidgenössischen Elektrizitätskommission
(ElCom, über lindas.admin.ch), schlägt die MWST auf und rechnet ab dann alle Kosten in CHF.

- Gibt es in der Gemeinde mehrere Netzbetreiber, wählt man seinen aus (steht auf der Stromrechnung).
- Den Tarif fürs nächste Jahr veröffentlicht die ElCom jeweils Anfang September. NAS Pulse zeigt
  ihn als Vorschau an und wechselt am 1. Januar automatisch.
- Fällt die Verbindung aus, gilt der zuletzt geladene Tarif weiter.
- Übertragen wird nur die Gemeinde-Abfrage an die Bundesplattform LINDAS, sonst nichts.

## Warum der Container so viele Rechte braucht

| Einstellung | Wofür |
|---|---|
| `--network=host` | echte Netzwerkschnittstellen, offene Ports, USV-Dienst auf 127.0.0.1 |
| `--pid=host` | alle Prozesse des Servers sehen → „wer verbraucht was“ |
| `--cap-add=SYS_PTRACE` | Lese-/Schreibraten und Dateiposition fremder Prozesse (für die Restzeit) |
| `/var/run/docker.sock` | Container-Statistiken und -Steuerung |
| `/sys` | Sensoren, Strom, Platten; beschreibbar nur für die Lüftersteuerung |
| `/var/local/emhttp`, `/boot/config` (Unraid, nur lesend) | Array, Parität, SMART, Unraid-Sicherheitsprüfung |
| `/` als `/host/root` (andere Linux-Server, nur lesend) | Dateisysteme und ihre Belegung |
| `/var/log` (nur lesend) | fehlgeschlagene Logins |
| `--privileged` (nur mit `--smart`) | SMART-Werte über smartctl |

> **Wichtig:** Wer den Docker-Socket hat, hat praktisch Root auf dem Server. Deshalb:
> starkes Passwort setzen, Port **8765 niemals im Router freigeben**. Für Zugriff von
> unterwegs WireGuard (in Unraid eingebaut) oder Tailscale nutzen.
> Mit `NP_ALLOW_ACTIONS=0` sind alle Eingriffe abgeschaltet.

Geschützt ist außerdem: NAS Pulse stoppt/pausiert/begrenzt sich nicht selbst, und kritische
Systemprozesse (init, emhttpd, shfs, dockerd, sshd, nginx, …) lassen sich nicht beenden –
nur drosseln.

## Grenzen (ehrlich)

- **Strom pro Container ist eine Schätzung**: CPU-Paketleistung über der Grundlast, aufgeteilt nach CPU-Anteil. Platten, Mainboard und Netzteilverluste stecken nicht drin.
- **Gesamtverbrauch der Steckdose** gibt es nur mit USV (oder einer anderen Messquelle). Ohne USV wird nur die CPU (RAPL) gemessen; unter Einstellungen → Strompreis lässt sich der restliche Verbrauch (Platten, Mainboard, Netzteil) als fester Wert ergänzen. Bei AMD-CPUs liefert RAPL je nach Kernel keine Werte.
- **Netzwerk pro Prozess** misst Linux nicht. Pro Container geht es nur für Container mit eigenem Netzwerk (Bridge); Container im Host-Netz laufen unter „Host-Netz“.
- **Restzeit** gibt es nur, wo sie sich ehrlich bestimmen lässt: Parität/Rebuild, und Prozesse, die eine große Datei sequentiell lesen. Für Downloads, Datenbanken usw. gibt es keine.
- **Name und Logo:** kommen aus dem Template (Logo von GitHub). Docker-Namen dürfen keine Leerzeichen enthalten, darum heisst der Container `NAS-Pulse`.
- **CPU- und RAM-Begrenzung** (`docker update`) gehen verloren, wenn Unraid den Container neu erstellt (z. B. nach Template-Änderung oder Update).
- Fehlen Temperatursensoren: im Unraid-Plugin **Dynamix System Temperature** die Sensor-Treiber erkennen und laden lassen; auf anderen Servern `sensors-detect` (Paket lm-sensors).
- **Andere Linux-Server:** ob eine Platte schläft, ist ohne Unraid nicht feststellbar, ohne sie anzufassen – dieser Teil fehlt dort. Ebenso Array, Parität und die Unraid-Sicherheitsprüfungen.

## Lokal ausprobieren (Demo mit Beispieldaten)

```bash
pip install -r requirements.txt
NP_DEMO=1 NP_PASSWORD=demo NP_DATA=./data python -m app.main
```

Mit `NP_DEMO_KIND=linux` zeigt die Demo einen gewöhnlichen Linux-Server statt Unraid.

Dann `http://localhost:8765` öffnen (Passwort `demo`).

## Lizenz

NAS Pulse – made with ♥ by zerokool.

Copyright (C) 2026 zerokool. Freie Software unter der **GNU Affero General Public License v3.0** (`AGPL-3.0-only`), Volltext in [LICENSE](LICENSE).
Du darfst NAS Pulse nutzen, ändern und weitergeben. Wer eine geänderte Fassung anderen zur Verfügung stellt – auch nur übers Netz –, muss deren Quellcode unter derselben Lizenz offenlegen.
Jede laufende Instanz liefert ihren eigenen Quellcode unter `/source` und den Lizenztext unter `/license` aus (Links in der Fusszeile).

