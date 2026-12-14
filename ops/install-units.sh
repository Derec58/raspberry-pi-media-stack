#!/usr/bin/env bash
# Install the stack's systemd units (and the backup script) from this repo.
#
#   sudo ops/install-units.sh --list                  # what exists, and what each does
#   sudo ops/install-units.sh                         # dry run: show what would be installed
#   sudo ops/install-units.sh --apply                 # install + enable the default set
#   sudo ops/install-units.sh --apply --only reap-stalled,verify-imports
#   sudo ops/install-units.sh --apply --all           # include the optional units
#
# The unit files name /home/korn/media-stack, where this repo lives on the
# original Pi. They are rewritten on copy to wherever this clone actually is, and
# the backup's home folder to the repo owner's home, so a clone anywhere works.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OWNER="$(stat -c %U "$REPO")"
OWNER_HOME="$(getent passwd "$OWNER" | cut -d: -f6)"
SRC="$REPO/ops/systemd"
DST=/etc/systemd/system

# name -> one-line purpose. DEFAULT is what the stack needs to stay correct;
# OPTIONAL needs extra setup first (a backup drive, collection config).
declare -A WHAT=(
  [vpn-sync]="keep qBittorrent bound to the current VPN tunnel IP (service, always on)"
  [mount-guard]="restart containers pinned to an empty pre-mount /mnt/jellyfin (5 min)"
  [port-forward-guard]="restart gluetun when ProtonVPN's forwarded port silently dies (5 min)"
  [lan-only-ports]="keep the automation UIs off the internet (5 min)"
  [reap-stalled]="remove dead and fake downloads, blocklist them, search again (30 min)"
  [assign-profiles]="move foreign-original titles onto Foreign 1080p (daily 04:40)"
  [verify-imports]="check new imports for English subs + original audio (periodic)"
  [extract-subs]="embedded subtitles -> .srt sidecars so nothing burns in (hourly)"
  [audit-library]="report wrong default tracks, bitmap-only subs, bitrate (weekly)"
  [pi-backup]="weekly cold backup to /mnt/backup (needs the backup drive)"
  [sync-collections]="Jellyfin collections from scripts/jellyfin-collections.json (daily)"
)
DEFAULT=(vpn-sync mount-guard port-forward-guard lan-only-ports reap-stalled
         assign-profiles verify-imports extract-subs audit-library)
OPTIONAL=(pi-backup sync-collections)

apply=0; pick=("${DEFAULT[@]}")
while (($#)); do
  case "$1" in
    --apply) apply=1 ;;
    --all)   pick=("${DEFAULT[@]}" "${OPTIONAL[@]}") ;;
    --only)  IFS=, read -ra pick <<<"${2:?--only needs a comma-separated list}"; shift ;;
    --list)
      echo "default:";  for n in "${DEFAULT[@]}";  do printf '  %-20s %s\n' "$n" "${WHAT[$n]}"; done
      echo "optional:"; for n in "${OPTIONAL[@]}"; do printf '  %-20s %s\n' "$n" "${WHAT[$n]}"; done
      exit 0 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

if ((apply)) && ((EUID != 0)); then
  echo "--apply needs root: sudo $0 $*" >&2; exit 1
fi

unit_name() { [[ $1 == pi-backup ]] && echo pi-backup || echo "media-stack-$1"; }

rewrite() {   # repo path first, then the home folder (the backup copies it)
  sed -e "s|/home/korn/media-stack|$REPO|g" \
      -e "s|/home/korn/|$OWNER_HOME/|g; s|/home/korn\b|$OWNER_HOME|g" \
      -e "s|home-korn|home-$OWNER|g" "$1"
}

echo "repo: $REPO (owner $OWNER, home $OWNER_HOME)"
((apply)) || echo "=== DRY RUN: nothing installed (pass --apply) ==="
enable=()
for n in "${pick[@]}"; do
  [[ -n ${WHAT[$n]:-} ]] || { echo "unknown unit: $n (see --list)" >&2; exit 2; }
  u=$(unit_name "$n")
  for f in "$SRC/$u.service" "$SRC/$u.timer"; do
    [[ -f $f ]] || continue
    echo "  install $(basename "$f")"
    ((apply)) && rewrite "$f" >"$DST/$(basename "$f")"
  done
  # a timer starts the service; a unit without one (vpn-sync) is enabled directly
  if [[ -f $SRC/$u.timer ]]; then enable+=("$u.timer"); else enable+=("$u.service"); fi
  if [[ $n == pi-backup ]]; then
    echo "  install /usr/local/sbin/pi-backup.sh"
    if ((apply)); then rewrite "$REPO/ops/pi-backup.sh" >/usr/local/sbin/pi-backup.sh
                       chmod 755 /usr/local/sbin/pi-backup.sh; fi
  fi
done
# the scripts the units run must be executable
((apply)) && chmod +x "$REPO"/scripts/*.sh "$REPO"/scripts/*.py

echo "  enable  ${enable[*]}"
if ((apply)); then
  systemctl daemon-reload
  systemctl enable --now "${enable[@]}"
  echo
  systemctl list-timers --all 'media-stack-*' 'pi-backup*' --no-pager | head -20
fi
