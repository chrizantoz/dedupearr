#!/bin/bash
# Dedupearr playground with plain docker (no compose needed; works on Unraid): the real app on the fake disk from tests/fake_disk.py.
#   sandbox/run.sh up        start it (port $SANDBOX_PORT, default 3096)
#   sandbox/run.sh reset     remove and start again from a fresh fake disk (cron this hourly for a public copy)
#   sandbox/run.sh down      remove it
# SANDBOX_PUBLIC=1 puts it on an internal network with no host port: attach your reverse proxy to network $SANDBOX_NAME and point it at $SANDBOX_NAME:3092.
# One process (tests/playground.py) builds the fake disk, runs the fake clients and the app, so the app believes the dates the fake disk planted (D9).
# Memory: the fake disk sits in memory (about 220 MB of tmpfs) and counts against the limit, so 256 MB left the app too little and a process was killed.
set -eu
IMG="${DEDUPEARR_IMAGE:-ghcr.io/chrizantoz/dedupearr:latest}"; NAME="${SANDBOX_NAME:-dedupearr-sandbox}"; NET="$NAME"; PORT="${SANDBOX_PORT:-3096}"; PUBLIC="${SANDBOX_PUBLIC:-0}"
down(){ docker rm -f "$NAME" >/dev/null 2>&1 || true; }
up(){
  docker network inspect "$NET" >/dev/null 2>&1 || docker network create $([ "$PUBLIC" = "1" ] && echo --internal) "$NET" >/dev/null
  docker run -d --name "$NAME" --network "$NET" $([ "$PUBLIC" = "1" ] || echo -p "$PORT:3092") --restart unless-stopped --memory=512m --pids-limit 128 \
    --tmpfs /data --tmpfs /config -e SANDBOX=1 -e TZ="${TZ:-UTC}" -e SCAN_ROOTS=/data -e MIN_SIZE_MB=1 -e HASH_BUDGET_MB=200 -e RECYCLE_DAYS=30 -e SCAN_TIME=23:59 -e CLIENT_TIMEOUT=10 \
    -e DELUGE_URL=http://127.0.0.1:8765/deluge -e DELUGE_PASSWORD=test -e NZBGET_URL=http://127.0.0.1:8765/nzbget -e NZBGET_USER=test -e NZBGET_PASSWORD=test -e QBIT_URL=http://127.0.0.1:8765/qbit -e QBIT_USER=test -e QBIT_PASSWORD=test -e SABNZBD_APIKEY=test \
    -e SONARR_URL=http://127.0.0.1:8765/sonarr -e SONARR_APIKEY=test -e RADARR_URL=http://127.0.0.1:8765/radarr -e RADARR_APIKEY=test -e PLEX_URL=http://127.0.0.1:8765/plex -e PLEX_TOKEN=plex-test-token \
    -l com.centurylinklabs.watchtower.enable=false "$IMG" sh -c "exec python3 /app/tests/playground.py /data 8765" >/dev/null
  echo "playground $NAME up: $([ "$PUBLIC" = "1" ] && echo "internal network $NET, no host port - attach the reverse proxy to it and point it at $NAME:3092" || echo "http://localhost:$PORT")"
}
case "${1:-}" in up) up ;; reset) down; up ;; down) down ;; *) echo "usage: $0 up|reset|down"; exit 2 ;; esac
