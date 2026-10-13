#!/usr/bin/env bash
# check-port-forward.sh
# Detects (and heals) dead NAT-PMP port forwarding in gluetun.
#
# Background: gluetun's port-forwarding service starts once per VPN session.
# If NAT-PMP is unanswered at that moment (a burst of healthcheck reconnects
# is enough), it logs "recvfrom: connection refused" and never retries. The
# container stays "healthy", /v1/portforward reports {"port":0}, and qBittorrent
# can only reach peers that accept inbound connections -- thin swarms stall at
# 0 seeds / 0 peers and look dead. It happened 2026-09-30, 2026-10-08 and
# 2026-10-11 (75s after the weekly pi-backup restarted the stack), and the
# last one went unnoticed for 43 hours.
#
# This guard deliberately ignores which exit IP the restart lands on. 1337x
# bans Proton exits broadly (Cloudflare 1006 on 5 of 6 servers tried on
# 2026-10-12), so cycling servers to dodge it would churn the tunnel for no
# reliable gain.
#
# Heal: restart gluetun, wait for a non-zero port, then restart qbittorrent.
# A *restart* keeps gluetun's container id, so qbittorrent's container:<id>
# netns reference stays valid; a force-recreate would break it.
#
# Run via systemd: media-stack-port-forward-guard.service (polls every 2 min)

set -euo pipefail

COMPOSE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="$COMPOSE_DIR/logs/port-forward-guard.log"
STATE_DIR="/run/media-stack-port-forward-guard"
FIRST_SEEN="$STATE_DIR/first-seen-zero"
LAST_HEAL="$STATE_DIR/last-heal"

# Port 0 is normal for the ~15-30s after any VPN (re)connect, so only act once
# it has stayed at 0 this long.
GRACE_SECS=180
# If Proton's NAT-PMP is down for real, restarting every tick just churns the
# tunnel. Space heals out.
COOLDOWN_SECS=900

mkdir -p "$(dirname "$LOG")" "$STATE_DIR"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG"
}

forwarded_port() {
    docker exec gluetun wget -qO- --timeout=5 http://127.0.0.1:8000/v1/portforward 2>/dev/null \
        | grep -o '"port":[0-9]*' | cut -d: -f2 || true
}

# ─── 1. preconditions ─────────────────────────────────────────────────────
# The weekly backup stops the whole stack; leave it alone until it has
# finished its own restart.

if systemctl is-active --quiet pi-backup.service; then
    exit 0
fi

if [[ "$(docker inspect -f '{{.State.Running}}' gluetun 2>/dev/null)" != "true" ]]; then
    log "WARN gluetun is not running, skipping"
    rm -f "$FIRST_SEEN"
    exit 0
fi

# ─── 2. is the port dead, and has it been dead past the grace period? ─────

PORT=$(forwarded_port)
NOW=$(date +%s)

if [[ -n "$PORT" && "$PORT" != "0" ]]; then
    if [[ -f "$FIRST_SEEN" ]]; then
        log "OK port forwarding recovered on its own (port $PORT)"
        rm -f "$FIRST_SEEN"
    fi
    exit 0
fi

if [[ ! -f "$FIRST_SEEN" ]]; then
    echo "$NOW" > "$FIRST_SEEN"
    log "Forwarded port is ${PORT:-unreadable}; heal in ${GRACE_SECS}s if it persists"
    exit 0
fi

DEAD_FOR=$(( NOW - $(cat "$FIRST_SEEN") ))
(( DEAD_FOR < GRACE_SECS )) && exit 0

if [[ -f "$LAST_HEAL" ]] && (( NOW - $(cat "$LAST_HEAL") < COOLDOWN_SECS )); then
    exit 0
fi

# ─── 3. heal ──────────────────────────────────────────────────────────────

echo "$NOW" > "$LAST_HEAL"
log "Forwarded port has been ${PORT:-unreadable} for ${DEAD_FOR}s; restarting gluetun"

if ! (cd "$COMPOSE_DIR" && docker compose restart gluetun >>"$LOG" 2>&1); then
    log "ERROR docker compose restart gluetun failed"
    exit 1
fi

PORT=""
for _ in $(seq 1 40); do
    sleep 3
    PORT=$(forwarded_port)
    [[ -n "$PORT" && "$PORT" != "0" ]] && break
done

if [[ -z "$PORT" || "$PORT" == "0" ]]; then
    log "ERROR still no forwarded port 120s after restart; will retry after ${COOLDOWN_SECS}s cooldown"
    exit 1
fi

if ! (cd "$COMPOSE_DIR" && docker compose restart qbittorrent >>"$LOG" 2>&1); then
    log "ERROR docker compose restart qbittorrent failed"
    exit 1
fi

# ─── 4. verify qBittorrent listens on the new port ────────────────────────
# gluetun's VPN_PORT_FORWARDING_UP_COMMAND pushes the port into qBittorrent,
# retrying until its WebUI answers.

LISTEN=""
for _ in $(seq 1 20); do
    sleep 3
    LISTEN=$(docker exec gluetun wget -qO- --timeout=5 http://127.0.0.1:8080/api/v2/app/preferences 2>/dev/null \
        | grep -o '"listen_port":[0-9]*' | cut -d: -f2 || true)
    [[ "$LISTEN" == "$PORT" ]] && break
done

rm -f "$FIRST_SEEN"
EXIT_IP=$(docker exec gluetun wget -qO- --timeout=5 http://127.0.0.1:8000/v1/publicip/ip 2>/dev/null \
    | grep -o '"public_ip":"[^"]*"' | cut -d'"' -f4 || true)

if [[ "$LISTEN" != "$PORT" ]]; then
    log "WARN healed port $PORT (exit $EXIT_IP) but qBittorrent listens on ${LISTEN:-unknown}"
    exit 1
fi

log "OK healed: forwarded port $PORT, qBittorrent listening, exit IP $EXIT_IP"
