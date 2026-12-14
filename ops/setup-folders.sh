#!/usr/bin/env bash
# Create every media and config folder the stack expects, with the right owner.
# Run once, BEFORE the first `docker compose up -d`, from anywhere:
#
#   sudo ops/setup-folders.sh
#
# Safe to re-run: existing folders keep their contents; only ownership is reset.
#
# Why it matters: when a bind-mounted folder does not exist, Docker creates it
# owned by root. Containers that run as a fixed user (Seerr as uid 1000,
# Suwayomi as PUID:PGID) then cannot write their config and exit on start.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MEDIA_ROOT="${MEDIA_ROOT:-/mnt/jellyfin}"

((EUID == 0)) || { echo "run with sudo: sudo $0" >&2; exit 1; }
[[ -f $REPO/.env ]] || { echo "no $REPO/.env yet: cp .env.example .env and fill it in first" >&2; exit 1; }
mountpoint -q "$MEDIA_ROOT" || { echo "$MEDIA_ROOT is not mounted; mount the media drive first" >&2; exit 1; }

PUID=$(grep -E '^PUID=' "$REPO/.env" | cut -d= -f2)
PGID=$(grep -E '^PGID=' "$REPO/.env" | cut -d= -f2)
[[ -n $PUID && -n $PGID ]] || { echo "PUID/PGID missing from .env" >&2; exit 1; }
echo "==> PUID=$PUID PGID=$PGID, media at $MEDIA_ROOT, repo at $REPO"

echo "==> media folders"
media=(Movies "TV Shows" Anime Books Audiobooks Comics Magazines Manga
       downloads/incomplete downloads/completed .recyclebin)
for d in "${media[@]}"; do mkdir -p "$MEDIA_ROOT/$d"; done
# Containers write as PUID:PGID; Jellyfin (native) and everyone else read.
chown "$PUID:$PGID" "$MEDIA_ROOT"
for d in "${media[@]}"; do chown -R "$PUID:$PGID" "$MEDIA_ROOT/${d%%/*}"; done
chmod 775 "$MEDIA_ROOT" "${media[@]/#/$MEDIA_ROOT/}"

echo "==> container config folders"
cd "$REPO"
mkdir -p logs config/{gluetun,qbittorrent,prowlarr,radarr,sonarr,bazarr,shelfmark,mylar3,suwayomi} \
         config/{jellyseerr,kavita,audiobookshelf/metadata} config/npm/{data,letsencrypt}
chown -R "$PUID:$PGID" config/{qbittorrent,prowlarr,radarr,sonarr,bazarr,shelfmark,mylar3,suwayomi}
# Seerr runs as the image's 'node' user (uid 1000), whatever PUID is.
chown -R 1000:1000 config/jellyseerr
# Kavita, Audiobookshelf and NPM manage their own permissions: left as created.
chown "$(stat -c %U:%G "$REPO")" logs

echo "==> done. Next: docker compose up -d"
