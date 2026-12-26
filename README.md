**English** · [Deutsch](README.de.md)

# NAS Pulse

<img src="app/static/icon.png" width="72" align="right" alt="">

*Made with ♥ by zerokool · AGPL-3.0 · Monitoring dashboard for Unraid and any Linux server running Docker (UI in English and German).*

**Project page with guide:** [zerokool.ch/projekte/nas-pulse](https://zerokool.ch/projekte/nas-pulse/)


A monitoring container for Unraid and other Linux servers with Docker (Debian, Ubuntu, Proxmox, OpenMediaVault, TrueNAS SCALE …). Runs on Intel/AMD (amd64) and ARM (arm64, e.g. Raspberry Pi 4/5). One web interface that shows:

- **CPU** – total load, every core (P-cores with their HT pairs, E-cores, just like the Unraid dashboard), clock speed, temperature per core, thermal throttling
- **RAM** – its own page like the CPU: used, available, file cache, ZFS ARC, shared/tmpfs, swap, who is using how much (Docker, VMs, processes), the last 24 hours with the peak and its time
- **Power** – CPU package via Intel RAPL, total draw from a UPS (apcupsd or NUT) or CPU plus a fixed remainder you set, cost for today/week/month/year with projection, *estimated* consumption per container/service
- **Temperatures & fans** – all sensors (coretemp, NVMe, motherboard, GPU), disk temperatures from Unraid or hwmon
- **Network** – every interface with its utilization, who is connected (SMB/NFS/SSH), open ports, traffic per container
- **Multiple servers** – add more servers (e.g. offsite via Tailscale) and switch between them by clicking the name in the top left; warning when one stops responding
- **Fans & rules** – fan speeds with history; control fans by disk temperature (curve or fixed value), measure your fans; your own if-then-else rules that can also send messages or pause containers. With an emergency brake and hand-back to the BIOS
- **Disk health** – SMART values (reallocated, pending and uncorrectable sectors, CRC, SSD wear) with a warning as soon as a disk gets worse; reads Unraid's own check, or smartctl on other servers (with `--smart`), never wakes a disk. On Unraid, heat warnings and "SMART error" follow the Unraid dashboard exactly: same temperature limits (also per disk), same monitored attributes, errors acknowledged in Unraid stay quiet until they get worse
- **Storage forecast** – growth per month and “full in about …” for the array and pools or for each file system, based on the usage history
- **Sleep & wake-ups** (Unraid) – how long the disks slept, how often they woke up and who probably woke them
- **Backup watch** – backups check in via a secret address; warning when one is missing or fails
- **Container updates** – checks every 6 h whether newer images exist (Docker Hub, ghcr.io, lscr.io …); notice with a link to Unraid
- **Weekly report** – every Monday via ntfy/Gotify/Discord: power and cost, outages, peak load, disk temperatures, storage, backups, updates
- **Morning report** – optional, every morning a short summary of the previous day: CPU, RAM and power peaks with their time, the biggest CPU and RAM consumers, data, internet outages, alerts
- **Smart plug** – a Shelly (Gen1–3) or Tasmota plug measures the real total consumption when there is no UPS
- **Fiber modem** – Sagemcom boxes (e.g. Fiber Box X6): fiber receive and transmit levels with 24 h history, module temperature, firmware, WAN IP, IPv6 prefix; notification on weak signal, outage or a new IP. No password needed – only what the login page shows anyway
- **UniFi** – UDM, UDM Pro/SE, UCG or Cloud Key: all devices with status, CPU, RAM, firmware updates, clients per access point and switch, internet throughput, latency, ISP, clients by traffic; notification when a device goes down. Read-only, via the official API key
- **Internet** – online status, latency, packet loss, DNS, public IP, outages, speed test
- **Storage** – Unraid: array status, every disk (temperature, errors, usage), parity check with time remaining. Other servers: file systems with usage, disks with model, size and temperature. Live read/write rates everywhere
- **Who uses what** – every process is assigned to its Docker container, its VM or the system service
- **Why** – a knowledge base explains typical sources of load (Plex transcode, Tdarr, mover, parity, shfs, SMB, backups, miners …)
- **How much longer** – parity check from Unraid; for processes reading a large file (ffmpeg, transcoders, copies), from the read position in the file
- **Take action** – start/stop/restart/pause containers, limit CPU and RAM, logs; throttle processes (lowest priority), terminate, kill – as icon buttons with tooltips
- **Security** – risky open ports, Telnet/SSH/HTTPS/UPnP, root password, public shares, failed logins from the internet, privileged containers, restart loops, old images, crypto miners
- **Reports** – day, week, month, year: cost, energy, average power, CPU, temperature, data volume, internet outages, top consumers, comparison with the previous period, CSV export. Hourly values are kept for 5 years, even if the raw history is kept for a shorter time
- **History & alerts** – 7 days of history at full resolution, top consumers in the period, event log (including all actions), notifications via ntfy/Gotify/Discord
- **Calm tables** – lists only re-sort every 10 seconds and hold still while the mouse is over them
- **Language** – UI in English and German – follows the browser, can be set under Settings → Language or with `NP_LANG=de|en`

## Installing on Unraid

The ready-made image is at `ghcr.io/blauersamtt/nas-pulse` (amd64 and arm64) – no need to build anything yourself.
Another Linux server? → [see below](#installing-on-other-linux-servers).

### Quickest: one command

In the Unraid terminal (top right `>_`):

```bash
bash <(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)
```

Creates the container exactly like the template does (with an entry under *Docker → Edit* and updates as usual), takes over Unraid's time zone, enables fan control and at the end shows the address, the password and a **connection code** for a second server. If NAS Pulse is already installed, the command only shows the code and enables fan control if you want. Options: `--read-only` or `--nur-lesen` (don't control fans), `--port 8766`, `--help`. The installer speaks English or German depending on the server's language setting or time zone; to force a language put `NP_LANG=en` in front of `bash`.

### Or by hand: 1. Get the template

In the Unraid terminal (top right `>_`):

```bash
wget -O /boot/config/plugins/dockerMan/templates-user/my-NAS-Pulse.xml \
  https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/nas-pulse.xml
```

### 2. Create the container

Choose **Docker → Add Container → Template: NAS-Pulse**, enter a password, **Apply**.
Name, logo and all settings are already filled in. After that you get updates through *Check for Updates*,
just like for any other container.

### Build it yourself (optional)

```bash
git clone https://github.com/blauersamtt/nas-pulse && docker build -t nas-pulse nas-pulse
```

Then enter `nas-pulse` under *Repository* in the template instead of `ghcr.io/blauersamtt/nas-pulse:latest`.

## Installing on other Linux servers

Requirement: Docker is running. NAS Pulse has mostly been tested on Unraid – on other systems
everything works except the Unraid parts (array, parity, disk sleep, Unraid security checks).
Synology and QNAP are untested.

### One command

As root or with `sudo`:

```bash
sudo bash -c "$(wget -qO- https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/unraid/install.sh)"
```

Creates the container `nas-pulse` (data under `/opt/nas-pulse`, the server's time zone, fan control enabled)
and shows the address, password and connection code. Add options at the end, e.g. `… install.sh)" -- --smart`: `--smart` (SMART values, the container runs
privileged for this), `--read-only` or `--nur-lesen`, `--port 8766`. **Update:** run the same command again – it downloads the
new version and recreates the container; settings and history are kept.

### Or with Docker Compose

```bash
mkdir nas-pulse && cd nas-pulse
wget https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/docker-compose.yml
docker compose up -d
docker logs nas-pulse   # shows the generated password
```

Update: `docker compose pull && docker compose up -d`. The file explains every line; for fan control
remove the `:ro` from `/sys`, for SMART uncomment `privileged: true`.

**Disk temperatures**: Linux provides them for NVMe out of the box, for HDDs and SATA SSDs with the kernel module
`drivetemp` (`modprobe drivetemp`, permanently: `echo drivetemp > /etc/modules-load.d/drivetemp.conf`).

## Android app

The APK is available under [Releases](https://github.com/blauersamtt/nas-pulse/releases). Enter the local IP or the
Tailscale address – the app fills in the other one by itself.

## Opening it

`http://<server-IP>:8765` – password as entered. If none was set, a random one is in the
container log and in `initial_password.txt` in the data folder
(Unraid: `/mnt/user/appdata/nas-pulse`, otherwise `/opt/nas-pulse` or `./data`).

In the dark bar on the left (on phones at the bottom, swipe sideways): the moon/sun switches between light and dark, the palette picks the
colors (black & white, pastel, ocean, sage). The browser remembers both. The tiles at the top
are clickable and take you to the matching detail page.

## Update

Unraid → **Docker** → **Check for Updates** → **Apply Update** for NAS Pulse. Settings and history are kept (`/mnt/user/appdata/nas-pulse`).
Other Linux servers: see [above](#installing-on-other-linux-servers).

## Settings

Almost everything can be changed right in NAS Pulse under **Settings** (slider icon in the dock):
electricity price and municipality, notifications including a test message, alert thresholds, actions
on/off, history, internet check, UPS, the language and the password. Changes apply immediately, without a restart,
and are stored in `/config/settings.json` and `/config/password.json` – so they survive updates.

- A value set in the UI takes precedence over the template. “reset” brings back the
  template value.
- `NP_ALLOW_ACTIONS=0` in the template is a hard lock: actions can then not be switched on
  in the UI either.
- Forgot your password? Delete `/mnt/user/appdata/nas-pulse/password.json` and restart the
  container, then `NP_PASSWORD` applies again.
- Port, paths and demo mode only exist in the template.
- UI in English and German – follows the browser, can be set under Settings → Language or with `NP_LANG=de|en`.

### Environment variables (initial values)

| Variable | Default | Meaning |
|---|---|---|
| `NP_PASSWORD` | – | Login password. Empty = randomly generated |
| `NP_PORT` | `8765` | Port of the web interface |
| `NP_LANG` | – | UI language: `de` or `en`. Empty = follows the browser (also under Settings → Language) |
| `NP_GEMEINDE` | – | **Switzerland:** municipality, postal code or BFS number → electricity price automatically from ElCom (also possible in the UI) |
| `NP_PRICE_KWH` | `0.30` | Fixed electricity price per kWh, applies without a municipality |
| `NP_POWER_EXTRA_W` | `0` | Remaining consumption in watts (disks, motherboard, power supply), added to the CPU measurement when there is no UPS |
| `NP_TARIFF_CATEGORY` | `H4` | ElCom consumption profile H1–H8 |
| `NP_VAT` | `8.1` | VAT in %, added on top of the ElCom tariff |
| `NP_CURRENCY` | – | Empty = CHF with a municipality, otherwise €; or fixed `CHF`/`EUR` |
| `NP_PLUG_URL` | – | Shelly/Tasmota plug for the total consumption, e.g. `http://192.168.1.50` |
| `NP_WEEKLY_REPORT` | `1` | Weekly report on Mondays at 8 a.m. (needs `NP_NOTIFY_URL`) |
| `NP_MORNING_REPORT` | `0` | Morning report about the previous day (needs `NP_NOTIFY_URL`) |
| `NP_MORNING_HOUR` | `7` | Hour for the morning report (0–23, server time zone) |
| `NP_BACKUP_MAX_DAYS` | `2` | Warn when a backup has been missing for this many days |
| `NP_MODEM_URL` | – | Sagemcom fiber modem, e.g. `http://192.168.1.1` (also possible in the UI) |
| `NP_UNIFI_URL` | – | Address of the UniFi console, e.g. `https://192.168.1.1` (also possible in the UI) |
| `NP_UNIFI_KEY` | – | API key from UniFi Network → Control Plane → Integrations |
| `NP_UNIFI_SITE` | – | Site name, empty = the first one |
| `NP_UNIFI_TLS_VERIFY` | `0` | `1` = verify the console's certificate |
| `NP_ALLOW_ACTIONS` | `1` | `0` = display only, no actions |
| `NP_NOTIFY_URL` | – | ntfy (`https://ntfy.sh/topic`), Gotify (`https://host/message?token=…`) or Discord webhook |
| `NP_ALERT_CPU_TEMP` | `90` | Alert from this CPU temperature (°C) |
| `NP_ALERT_CPU_LOAD` | `90` | Alert when CPU load (%) stays above this for more than 5 min |
| `NP_ALERT_MEM` | `90` | Alert at this RAM usage (%) |
| `NP_ALERT_DISK_TEMP` | `55` | Alert from this disk temperature (°C) |
| `NP_ALERT_NVME_TEMP` | `70` | Alert from this NVMe temperature (°C) |
| `NP_APCUPSD` | `127.0.0.1:3551` | apcupsd (Unraid's default UPS service) |
| `NP_NUT` | – | NUT server, e.g. `127.0.0.1:3493` |
| `NP_PING_TARGETS` | `1.1.1.1,8.8.8.8,9.9.9.9` | Targets for internet latency |
| `NP_HISTORY_DAYS` | `7` | How long the history is kept |
| `NP_INTERVAL` | `2` | Refresh interval in seconds |
| `NP_DEMO` | `0` | `1` = demo data (to try it out without Unraid) |

## Multiple servers (e.g. an offsite server via Tailscale)

Each server runs its own NAS Pulse. One of them is the main instance you use to look at all of them:

1. On the second server, run the setup command from above in the Unraid terminal. At the end it prints a **connection code** (contains the Tailscale address and the key).
2. In the main instance, go to **Settings → Servers**, paste the code into the field “Connection code or key” → **Connect**. (You can also do it by hand: address `http://100.x.y.z:8765` plus the key from *Settings → Servers* of the other NAS Pulse.)
3. Click the server name in the top left and switch. All pages then show the selected server – live data, history, fans, backups, settings.

Only the main instance has to reach the other server (the browser doesn't). If a server doesn't respond for 3 minutes, the main instance warns you. The key grants full access – treat it like a password; “Regenerate” invalidates the old one.

## Fan control & rules

Under **Fans & rules** you'll find all fan headers of the motherboard with their speed. To control them you need:

1. The driver for the motherboard chip. Without a plugin, in the Unraid terminal (other servers: with `sudo`): `modprobe nct6775` (Gigabyte usually `modprobe it87`); NAS Pulse shows the right command plus a line for `/boot/config/go` so it survives reboots. Alternatively the **Dynamix System Temperature** plugin → “Detect” → “Load drivers”. In the BIOS, set the headers to **PWM**.
2. Write access: Docker → NAS Pulse → Edit → “Show more settings” → path **sys** → Access Mode **Read/Write** (Compose: remove the `:ro` from `/sys`; the one-command installer does this for you).
3. In NAS Pulse, turn on control, choose “NAS Pulse controls” for the fans you want, set the minimum and the base value, save. “Measure” shows at what percentage a fan starts spinning.

**Manual power:** set the slider to 30–100 % and click “Apply” – all fans stay at that value until you click “Stop” (even after a restart), or only for 15 min, 1 h or 4 h if you prefer. “Full power” goes straight to 100 %. This also works for fans that aren't selected and while control is switched off; fan rules are paused meanwhile, the emergency brake and the minimum still apply. If a pump is connected to a header, set its minimum to 100 %.

Rules read like sentences, e.g. *If hottest hard drive above 40 °C, then disk fans to 80 %* or *If parity check is running, then all to 70 %*. Available actions: fixed fan speed, fan by curve, send a message, pause/resume/stop/start containers. If several rules target the same fan, the highest value wins.

Safety net: from the alert threshold on (Settings → Alert thresholds), all controlled fans run at 100 %. If a controlled fan stops, you get a notification. When control is switched off or the container stops, the BIOS gets the fans back. If a fan is stuck at “full speed” or “manual” afterwards, the **Back to BIOS** button returns it to the BIOS curve. Don't control the same fans with *Dynamix Auto Fan Control* at the same time.

## Monitoring backups

Under **Storage → Backups → Set up** you'll find a secret address. Every backup calls it after it has run; replace `appdata` with a name of your own:

```sh
curl -fsS -m 10 "http://SERVER:8765/api/hb/SECRET/appdata"
```

- **User Scripts**: add the line at the end of the backup script.
- **Appdata Backup (plugin)**: put the line in a small script and enter it as the “Post-run script”.
- **Duplicacy (Web)**: turn on the option “Send report after completion” and enter the address with the name `duplicacy` (`…/api/hb/<token>/duplicacy`). NAS Pulse reads success/failure, files, size and duration from the report and creates one entry per folder and storage.
- **Duplicati**: `send-http-url` = address, `send-http-level` = `Success`.
- Report a failure: `?status=fail&msg=Text`. Infrequent backups: `?days=7` (otherwise Settings → Backups applies, default 2 days).

## Smart plug (Shelly / Tasmota)

Without a UPS, NAS Pulse only measures the processor. If the server is plugged into a Shelly or Tasmota plug, enter its address under **Settings → Electricity price → Smart plug** (e.g. `http://192.168.1.50`), **Test plug**, **Save**. The plug must not require a password on the local network. A UPS takes precedence.

## Adding a modem (Sagemcom, e.g. Fiber Box)

In NAS Pulse, enter the address under **Settings → Modem** (usually `http://192.168.1.1`), **Test connection**, **Save**. The values show up on the **Network** page. For this, NAS Pulse uses the built-in guest access to read exactly the values the modem shows everyone on its login page; your modem password isn't needed. Traffic, uptime and connected devices aren't available from the modem without an admin login.

Receive level: −8 to −25 dBm is good, below that it gets tight, below −27 dBm you can expect dropouts.

## Adding UniFi

1. In UniFi Network: **Settings → Control Plane → Integrations → Create API key** and copy it.
2. In NAS Pulse: under **Settings → UniFi**, enter the console's address and paste the key. UDM/UCG/Cloud Key: its IP, e.g. `https://192.168.1.1`. **UniFi OS Server** (Windows/Linux): `https://IP-of-the-computer:11443`.
3. **Test connection**, then **Save**. The **UniFi network** page shows devices, clients and internet.

NAS Pulse uses the official Network API (UniFi Network version 9 and later) and only reads. The key is stored in `settings.json` in the data folder and is never sent to the browser. Data rates per client, latency and ISP come from the console's older API; if it doesn't return them with the API key, only those values are missing. The UDM uses a self-signed certificate, which is why “Verify certificate” is off by default.

## Automatic electricity price (Switzerland)

Under **Power & sensors → Electricity price**, enter your municipality or postal code. NAS Pulse fetches the
grid operator's tariff from the open data of the Swiss Federal Electricity Commission
(ElCom, via lindas.admin.ch), adds VAT and from then on calculates all costs in CHF.

- If there are several grid operators in the municipality, you pick yours (it's on your electricity bill).
- ElCom publishes the tariff for the next year at the beginning of September. NAS Pulse shows
  it as a preview and switches automatically on January 1.
- If the connection fails, the last tariff loaded stays in effect.
- The only thing sent out is the municipality lookup to the federal LINDAS platform, nothing else.

## Why the container needs so many permissions

| Setting | What for |
|---|---|
| `--network=host` | real network interfaces, open ports, UPS service on 127.0.0.1 |
| `--pid=host` | see all processes on the server → “who uses what” |
| `--cap-add=SYS_PTRACE` | read/write rates and file position of other processes (for the time remaining) |
| `/var/run/docker.sock` | container statistics and control |
| `/sys` | sensors, power, disks; writable only for fan control |
| `/var/local/emhttp`, `/boot/config` (Unraid, read-only) | array, parity, SMART, Unraid security check |
| `/` as `/host/root` (other Linux servers, read-only) | file systems and their usage |
| `/var/log` (read-only) | failed logins |
| `--privileged` (only with `--smart`) | SMART values via smartctl |

> **Important:** Whoever has the Docker socket effectively has root on the server. So:
> set a strong password and **never forward port 8765 on your router**. For access on
> the go, use WireGuard (built into Unraid) or Tailscale.
> With `NP_ALLOW_ACTIONS=0`, all actions are switched off.

Also protected: NAS Pulse doesn't stop/pause/limit itself, and critical
system processes (init, emhttpd, shfs, dockerd, sshd, nginx, …) can't be terminated –
only throttled.

## Limitations (honestly)

- **Power per container is an estimate**: CPU package power above the idle baseline, split by CPU share. Disks, motherboard and power supply losses aren't included.
- **Total consumption at the outlet** is only available with a UPS (or another measuring source). Without a UPS, only the CPU (RAPL) is measured; under Settings → Electricity price you can add the remaining consumption (disks, motherboard, power supply) as a fixed value. On AMD CPUs, RAPL may not provide values depending on the kernel.
- **Network per process** isn't measured by Linux. Per container it only works for containers with their own network (bridge); containers on the host network are listed under “Host network”.
- **Time remaining** is only shown where it can be determined honestly: parity/rebuild, and processes that read a large file sequentially. There is none for downloads, databases etc.
- **Name and logo** come from the template (logo from GitHub). Docker names can't contain spaces, which is why the container is called `NAS-Pulse`.
- **CPU and RAM limits** (`docker update`) are lost when Unraid recreates the container (e.g. after a template change or an update).
- Temperature sensors missing? Let the Unraid plugin **Dynamix System Temperature** detect and load the sensor drivers; on other servers use `sensors-detect` (package lm-sensors).
- **Other Linux servers:** without Unraid there's no way to tell whether a disk is asleep without touching it – so that part is missing there. The same goes for the array, parity and the Unraid security checks.

## Try it locally (demo with sample data)

```bash
pip install -r requirements.txt
NP_DEMO=1 NP_PASSWORD=demo NP_DATA=./data python -m app.main
```

With `NP_DEMO_KIND=linux`, the demo shows an ordinary Linux server instead of Unraid.

Then open `http://localhost:8765` (password `demo`).

## License

NAS Pulse – made with ♥ by zerokool.

Copyright (C) 2026 zerokool. Free software under the **GNU Affero General Public License v3.0** (`AGPL-3.0-only`), full text in [LICENSE](LICENSE).
You may use, modify and share NAS Pulse. Anyone who makes a modified version available to others – even just over a network – must publish its source code under the same license.
Every running instance serves its own source code at `/source` and the license text at `/license` (links in the footer).
