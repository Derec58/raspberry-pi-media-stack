#!/usr/bin/env bash
# lan-only-ports.sh
# Restricts this stack's Docker-published web UIs to LAN sources only.
#
# Background: every service in docker-compose.yml publishes its port on
# 0.0.0.0, which is fine on its own -- the Pi sits on a private LAN behind a
# gateway. But on 2026-09-16 qBittorrent's log showed internet-wide scanners
# (Censys 167.94.146.50, 147.185.133.141, 67.205.164.100, 159.89.30.37 and
# others) reaching its WebUI HTTP parser on 8080 with HTTP/2 prefaces, RTSP,
# SIP and MSMQ probe payloads. Gluetun's own firewall was NOT the hole: it
# scopes 8080/8888 to eth0 and opens only the NAT-PMP forwarded port on tun0.
# The traffic therefore arrived via a port-forward on the upstream gateway.
#
# Nothing here is meant to be reachable from the internet. Remote access is
# Nginx Proxy Manager's job -- it terminates TLS on 80/443 and proxies the
# services deliberately published over duckdns (Jellyfin, Jellyseerr/Seerr,
# Kavita, a shared Suwayomi instance and Shelfmark since 2026-10-17/18, and -- since
# 2026-09-16 -- qBittorrent behind an NPM access list).
#
# NOTE: an earlier version of this comment claimed qBittorrent "has no proxy
# host and never did". That was wrong: the proxy host was created the same day
# this script was written. Corrected 2026-09-18.
#
# DOCKER-USER is the correct hook: Docker's published ports are DNAT'd and
# traverse FORWARD, bypassing INPUT entirely, so an INPUT rule would do
# nothing. Only NEW inbound connections are matched, so container egress and
# established flows are untouched.
#
# Idempotent by design -- safe to re-run. Run via systemd:
# media-stack-lan-only-ports.{service,timer}

set -euo pipefail

CHAIN="MEDIA_LAN_ONLY"

# Web UIs published by docker-compose.yml. NPM (80/443/81) and Jellyfin (8096)
# run in the host netns, not behind DOCKER-USER, and are handled separately.
PORTS="8080,6767,9696,7878,8989,5055,5000,13378,8084,8090,4567"

# Ports of services defined outside docker-compose.yml (e.g. in a local,
# untracked override) are appended from LAN_ONLY_EXTRA_PORTS in .env.
ENV_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.env"
EXTRA_PORTS=$(grep -E '^LAN_ONLY_EXTRA_PORTS=' "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"' || true)
if [[ -n "$EXTRA_PORTS" ]]; then
    PORTS="$PORTS,$EXTRA_PORTS"
fi

PRIVATE_NETS=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.0/8)

# ─── 1. (re)build the decision chain ──────────────────────────────────────
if iptables -n -L "$CHAIN" >/dev/null 2>&1; then
    iptables -F "$CHAIN"
else
    iptables -N "$CHAIN"
fi

for net in "${PRIVATE_NETS[@]}"; do
    iptables -A "$CHAIN" -s "$net" -j RETURN
done
iptables -A "$CHAIN" -j DROP

# ─── 2. point DOCKER-USER at it exactly once ──────────────────────────────
# Delete every existing jump to the chain first, whatever port list it
# carries, so repeated runs cannot stack duplicates and a changed PORTS list
# does not leave the previous jump behind.
while read -r rule; do
    # shellcheck disable=SC2086  # rule is an iptables-S argument list
    iptables ${rule/-A DOCKER-USER/-D DOCKER-USER}
done < <(iptables -S DOCKER-USER | grep -- "-j $CHAIN\$" || true)

iptables -I DOCKER-USER 1 -p tcp -m conntrack --ctstate NEW \
    -m multiport --dports "$PORTS" -j "$CHAIN"

# ─── 3. IPv6: host-network listeners ──────────────────────────────────────
# The Pi holds a global IPv6 address, and nothing above applies to IPv6.
# Docker ports are published on 0.0.0.0 only (see docker-compose.yml), so
# what is left on IPv6 are the host-network services: SSH, NPM's admin UI
# and API, and Jellyfin. NPM's 80/443 stay open; DuckDNS has no AAAA record,
# so nothing public points at them over IPv6 anyway. These ports are on
# INPUT, not DOCKER-USER, because none of them is DNAT'd by Docker.
CHAIN6="MEDIA_LAN_ONLY6"
PORTS6="22,81,3000,8096"
PRIVATE_NETS6=(::1/128 fe80::/10 fc00::/7)

if ip6tables -n -L "$CHAIN6" >/dev/null 2>&1; then
    ip6tables -F "$CHAIN6"
else
    ip6tables -N "$CHAIN6"
fi

for net in "${PRIVATE_NETS6[@]}"; do
    ip6tables -A "$CHAIN6" -s "$net" -j RETURN
done
ip6tables -A "$CHAIN6" -j DROP

while read -r rule; do
    # shellcheck disable=SC2086  # rule is an ip6tables-S argument list
    ip6tables ${rule/-A INPUT/-D INPUT}
done < <(ip6tables -S INPUT | grep -- "-j $CHAIN6\$" || true)

ip6tables -I INPUT 1 -p tcp -m conntrack --ctstate NEW \
    -m multiport --dports "$PORTS6" -j "$CHAIN6"
