# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 zerokool
FROM python:3.12-slim

LABEL org.opencontainers.image.title="NAS Pulse" \
      org.opencontainers.image.description="Monitoring for Unraid and Linux servers with Docker: CPU, RAM, power, temperatures, network, internet, Docker, security" \
      org.opencontainers.image.authors="zerokool" \
      org.opencontainers.image.licenses="AGPL-3.0-only" \
      org.opencontainers.image.source="https://github.com/blauersamtt/nas-pulse" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/blauersamtt/nas-pulse/main/app/static/icon.png" \
      net.unraid.docker.webui="http://[IP]:[PORT:8765]/"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 NP_DATA=/config NP_PORT=8765

# ping für Internet-Latenz (ICMP), smartctl für SMART-Werte auf anderen Linux-Servern
RUN apt-get update \
 && apt-get install -y --no-install-recommends iputils-ping smartmontools \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/naspulse
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# Lizenz und Bauanleitung mitliefern: /source gibt genau diesen Stand weiter (AGPL-3.0 §13)
COPY LICENSE README.md README.de.md Dockerfile ./
COPY unraid ./unraid

VOLUME ["/config"]
EXPOSE 8765

HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('NP_PORT','8765')+'/api/health',timeout=4)" || exit 1

CMD ["python", "-m", "app.main"]
