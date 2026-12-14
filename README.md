# Raspberry Pi Media Stack

> A VPN-gated, self-hosted media system on a single Raspberry Pi 5. Movies, TV, anime, books, comics and audiobooks: requested, found, downloaded, organised and served automatically.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-arm64%20%7C%20Raspberry%20Pi%205-red)](#overview)
[![Last Commit](https://img.shields.io/github/last-commit/Derec58/raspberry-pi-media-stack)](https://github.com/Derec58/raspberry-pi-media-stack/commits/main)
[![Services](https://img.shields.io/badge/services-13%20containers%20%2B%201%20native-blue)](#stack)

---

## Table of Contents

- [Overview](#overview)
- [Design Constraints](#design-constraints)
- [Stack](#stack)
- [Architecture](#architecture)
  - [Diagram](#architecture-diagram)
  - [Networking](#networking)
  - [Storage](#storage)
  - [Public Access](#public-access)
- [Operations](#operations)
- [Scripts Reference](#scripts-reference)
  - [Required](#required)
  - [Recommended](#recommended)
  - [Optional](#optional)
- [Release Filtering](#release-filtering)
  - [Tuning the filters](#tuning-the-filters)
- [Getting Started: step-by-step install](#getting-started)
  - [Materials](#materials)
  - [1. Flash the SSD](#phase-1-flash-the-ssd-and-boot-from-it) · [2. Drives](#phase-2-mount-the-media-and-backup-drives) · [3. Docker + Jellyfin](#phase-3-install-docker-and-jellyfin) · [4. Start the stack](#phase-4-clone-configure-and-start-the-stack)
  - [5. qBittorrent](#phase-5-qbittorrent) · [6. Prowlarr](#phase-6-prowlarr-indexers) · [7. Radarr + Sonarr](#phase-7-radarr-and-sonarr) · [8. Filters](#phase-8-install-the-release-filters)
  - [9. Bazarr](#phase-9-bazarr-subtitles) · [10. Seerr](#phase-10-seerr-requests) · [11. Units](#phase-11-install-the-systemd-units) · [12. Jellyfin plugins](#phase-12-jellyfin-plugins-and-look)
  - [13. Books, comics, manga](#phase-13-books-comics-and-manga-optional) · [14. Remote access](#phase-14-remote-access-optional) · [15. Final check](#phase-15-final-check)
- [Configuration](#configuration)
- [Literature Stack](#literature-stack)
- [Notable Bugs and Fixes](#notable-bugs-and-fixes)
- [Known Limitations](#known-limitations)
- [Roadmap](#roadmap)
- [Background and Lessons](#background-and-lessons)
- [Acknowledgments](#acknowledgments)
- [License](#license)

---

## Overview

A request goes into a web UI. Software searches a set of indexers, applies a filter
policy, hands the chosen release to a torrent client locked inside a VPN container,
renames and files the result, fetches subtitles, and the media server picks it up.
No manual step after the request.

The interesting part of this project is not the service list. It is the filter
policy and the operational tooling that keep the library playable on hardware that
cannot transcode video, for viewers who watch in web browsers.

**Hardware**

| | |
|---|---|
| Board | Raspberry Pi 5 Model B Rev 1.1, 8 GB |
| Kernel | 6.12.93+rpt-rpi-2712, Raspberry Pi OS (Debian) |
| OS drive | 229 GB SSD |
| Media drive | 5.5 TB USB HDD at `/mnt/jellyfin` |
| Video encoder | **none** (see [Design Constraints](#design-constraints)) |

**Scale at time of writing:** 334 films, 25 anime series, 14 TV series, 66 comic
series, 2.7 TB used of 5.5 TB.

---

## Design Constraints

Two hardware and audience facts drive every filtering decision in this repo. They
are worth stating first because the rest of the configuration looks arbitrary
without them.

### The Pi 5 has no video encoder

`/dev/video19` is `rpi-hevc-dec`, a **decoder**. There is no encode block. Any
transcode Jellyfin performs is software `libx264`. Measured on this hardware:

| Source | Transcode speed | Verdict |
|---|---|---|
| 2160p HEVC | **0.19 to 0.34x** real time | unplayable |
| 1080p HEVC | **1.43 to 1.51x** | keeps up comfortably |
| 960p HEVC | 1.24 to 1.71x | works, marginal |
| 1080p with subtitle burn-in | **0.111x** | unplayable |

Resolution is the variable, not codec. 1080p transcodes fine. 4K does not. Burning
subtitles into the picture does not, at any resolution, because it forces a full
re-encode.

### Viewers use web browsers

Browsers cannot decode **HEVC, AV1 or VC-1**. Firefox is the strictest target. A
browser playing one of those files forces a transcode, and on this hardware a 4K
transcode is effectively a failure.

Everything follows from those two facts:

- **H.264 8-bit preferred** over HEVC, AV1 and 10-bit
- **VC-1 rejected outright**, no browser decodes it
- **Text subtitles** (SRT, ASS) over bitmap (PGS, VobSub), because bitmap must be
  burned in
- **1080p only**, no 2160p
- **Bitrate capped** so files direct stream rather than buffer
- Lossless audio deprioritised: audio-only transcoding is cheap, but it is bulk
  with no benefit on a phone

---

## Stack

13 Docker containers plus Jellyfin, which runs natively so it can reach the
VideoCore decoder without device passthrough into a container.

| Service | Purpose | Port | Image |
|---|---|---|---|
| **Jellyfin** | Media server | 8096 | native systemd service |
| **Seerr** | Request portal | 5055 | `ghcr.io/seerr-team/seerr:v3.4.1` |
| **Radarr** | Film automation | 7878 | `lscr.io/linuxserver/radarr:latest` |
| **Sonarr** | TV automation | 8989 | `lscr.io/linuxserver/sonarr:latest` |
| **Prowlarr** | Indexer aggregator | 9696 | `lscr.io/linuxserver/prowlarr:latest` |
| **Bazarr** | Subtitle automation | 6767 | `lscr.io/linuxserver/bazarr:latest` |
| **qBittorrent** | Torrent client | via gluetun | `lscr.io/linuxserver/qbittorrent:latest` |
| **Gluetun** | VPN gateway and kill switch | 8080, 8888 | `qmcgaw/gluetun:v3.41.1` |
| **Byparr** | Cloudflare challenge solver | 8191 | `ghcr.io/thephaseless/byparr:latest` |
| **Nginx Proxy Manager** | Reverse proxy, TLS | 80, 443 | `jc21/nginx-proxy-manager:2.15.1` |
| **Shelfmark** | Ebook automation | 8084 | `ghcr.io/calibrain/shelfmark-lite:1.3.9` |
| **Mylar3** | Comic automation | 8090 | `lscr.io/linuxserver/mylar3:v0.10.0-ls262` |
| **Kavita** | Ebook, comic and manga reader | 5000 | `jvmilazz0/kavita:0.9.1` |
| **Suwayomi** | Manga automation | 4567 | `ghcr.io/suwayomi/suwayomi-server:v2.4.2422` |
| **Audiobookshelf** | Audiobook and podcast server | 13378 | `ghcr.io/advplyr/audiobookshelf:latest` |

**Pinned versus floating.** Gluetun, Seerr, Mylar3, Kavita, Shelfmark, Suwayomi and
Nginx Proxy Manager are pinned to exact versions. Radarr, Sonarr, Prowlarr, Bazarr,
qBittorrent, Byparr and Audiobookshelf float on `:latest`, so a rebuild is not
reproducible to the version for those seven.

> **Two naming notes.** Byparr runs under the container name `flaresolverr` so
> Prowlarr's proxy configuration needs no change; it is the maintained replacement
> for FlareSolverr. The Seerr container is still named `jellyseerr` for the same
> reason, following the fork.

> **Gluetun is pinned to v3.41.1 deliberately.** A later image introduced a default
> route regression that broke VPN egress. The pin is the fix, and it means the stack
> is intentionally behind upstream.

---

## Architecture

### Architecture Diagram

```
                          ┌─────────────────────────┐
     internet ───TLS───▶  │  Nginx Proxy Manager    │  network_mode: host
                          │  ports 80 / 443         │  binds privileged ports
                          └───────────┬─────────────┘
                                      │
              ┌───────────────────────┼───────────────────────┐
              ▼                       ▼                       ▼
        ┌──────────┐            ┌──────────┐           ┌────────────┐
        │ Jellyfin │            │  Seerr   │           │   Kavita   │
        │  :8096   │            │  :5055   │           │   :5000    │
        │  native  │            └────┬─────┘           └────────────┘
        └────┬─────┘                 │
             │                        │ writes requests
             │ reads library          ▼
             │                  ┌───────────┐   ┌──────────┐
             │                  │  Radarr   │   │  Sonarr  │
             │                  │  :7878    │   │  :8989   │
             │                  └─────┬─────┘   └────┬─────┘
             │                        │              │
             │                        └──────┬───────┘
             │                               │ queries
             │                          ┌────▼─────┐      ┌──────────┐
             │                          │ Prowlarr │─────▶│  Byparr  │
             │                          │  :9696   │      │  :8191   │
             │                          └────┬─────┘      └──────────┘
             │                               │ 10 indexers in Prowlarr
             │                               │ (via gluetun HTTP proxy)
             │                               ▼
             │              ┌──────────────────────────────────┐
             │              │  Gluetun  (ProtonVPN WireGuard)  │
             │              │  ┌────────────────────────────┐  │
             │              │  │  qBittorrent               │  │
             │              │  │  network_mode:             │  │
             │              │  │    container:gluetun       │  │
             │              │  │  no network stack of its   │  │
             │              │  │  own: VPN down = no net    │  │
             │              │  └────────────────────────────┘  │
             │              └──────────────┬───────────────────┘
             │                             │ writes
             ▼                             ▼
        ┌──────────────────────────────────────────────────┐
        │   /mnt/jellyfin  ──bind──▶  /data  (all apps)    │
        │   downloads/ and library/ under ONE root so       │
        │   imports hardlink instead of copying             │
        └──────────────────────────────────────────────────┘
```

### Networking

**The VPN kill switch is structural, not a firewall rule.** qBittorrent runs with
`network_mode: container:gluetun`, meaning it has no network namespace of its own
and shares gluetun's. If gluetun stops, qBittorrent has no route anywhere. This
fails closed by construction, where a firewall rule or an interface binding can
fail open.

Verified live: gluetun container id `3ceff092fb9d`, qBittorrent
`NetworkMode=container:3ceff092fb9d`.

Consequences worth knowing:

- qBittorrent's WebUI is published through **gluetun's** port mapping, which is why
  gluetun exposes 8080
- restarting gluetun forces a qBittorrent restart
- container-to-container calls get awkward. Prowlarr was routing **internal**
  service calls through the VPN proxy and had to be explicitly configured to bypass
  it

Prowlarr's outbound indexer traffic goes through gluetun's HTTP proxy on 8888, so
indexer queries share the VPN egress without putting Prowlarr inside the namespace.

### Storage

Every container binds `/mnt/jellyfin` to `/data`. One root, one filesystem.

```
/mnt/jellyfin
├── Movies/          film library
├── Anime/           anime series
├── TV Shows/        TV series
├── Comics/          comic library
├── Books/           ebooks
├── Audiobooks/
├── Magazines/
├── downloads/
│   ├── completed/
│   └── incomplete/
├── .recyclebin/     7 day retention, the undo for every replacement
└── pi-backup/       config backups, never touched by automation
```

**Why one root matters.** Hardlinks only work within a filesystem, and the *arr
apps only create them when source and destination are on the same mount *as the
container sees it*. Separate mounts silently degrade to full copies, doubling disk
use and I/O. With this layout an import is a hardlink, so a completed download and
its library entry are the same bytes on disk.

That is easy to misread. During a cleanup, `du` reported 441 GB in the download
folder, but **260 GB of it was hardlinked to the library**: the same data counted
twice, and deleting it would have freed nothing. Only 181 GB was genuinely
orphaned.

**Permissions.** Media files must be owned `PUID:PGID` from `.env` (`112:122` on
the original Pi). Hand-placing files as another user causes silent
`UnauthorizedAccessException` import failures in the *arr apps. On a new build,
set `PUID`/`PGID` to the native Jellyfin user's IDs (`id jellyfin`), so the
containers and Jellyfin agree; see [Phase 3](#phase-3-install-docker-and-jellyfin).

### Public Access

Nginx Proxy Manager runs in `network_mode: host` so it can bind 80 and 443
directly, terminates TLS with Let's Encrypt, and reverse proxies to Jellyfin and
Seerr. A dynamic DNS hostname provides a stable address; the updater runs on the
router, not on the Pi.

Only Jellyfin, Seerr, Kavita, Shelfmark and a shared Suwayomi instance are
reachable externally. Every automation service
is LAN-only, enforced on a timer rather than trusted (see
[Operations](#operations)).

---

## Operations

Compose brings the services up. These keep them correct. Everything in `ops/` and
`scripts/` is version controlled, and every systemd unit is installed from
`ops/systemd/` by `sudo ops/install-units.sh --apply`.

### Scheduled units

| Unit | Interval | What breaks without it |
|---|---|---|
| `media-stack-vpn-sync` | always on, polls 30 s | qBittorrent binds a stale tunnel IP and every announce fails with EPERM |
| `media-stack-port-forward-guard` | 2 min | the forwarded port silently dies after a VPN reconnect; thin swarms stall at 0 peers |
| `media-stack-mount-guard` | 5 min | containers start before the USB drive mounts and pin an empty stub directory, so the stack looks healthy while `/data` is empty |
| `media-stack-lan-only-ports` | 10 min | automation UIs drift to public exposure; internet scanners find them within hours |
| `media-stack-reap-stalled` | 30 min | dead torrents and finished fakes occupy the download slots and starve everything behind them |
| `media-stack-verify-imports` | 30 min | a file whose title promised English subs or the original audio, but lacks them, is never replaced |
| `media-stack-extract-subs` | hourly | files with only ASS subtitles force burn-in, which is the one thing this hardware cannot do |
| `media-stack-assign-profiles` | daily 04:40 | foreign films stop upgrading to the dual-audio release |
| `media-stack-audit-library` | weekly | wrong default tracks and codec problems accumulate invisibly |
| `pi-backup` | weekly | no config backup *(optional: needs the backup drive)* |
| `media-stack-sync-collections` | daily 05:30 | franchise collections go stale *(optional: needs `jellyfin-collections.json`)* |

### Scripts

Every script, what it protects against, how to run it and what to check when it
fails is in the [Scripts Reference](#scripts-reference).

### Why the audit exists

Configuration drifts, and some of it drifts silently from outside. Real regressions
`audit-filters.py` has caught:

- **Prowlarr overwriting downstream settings.** A minimum seeder floor set in
  Radarr and Sonarr reverted to 1 on all 16 indexers, because Prowlarr re-syncs its
  app profile to the applications and overwrites what is set there. The floor has
  to live in **Prowlarr's app sync profile** to hold.
- A policy value changed in one place and not the other, flagged as drift on the
  next run.

Run it any time:

```bash
python3 scripts/audit-filters.py   # exit 0 = config matches policy
python3 scripts/audit-library.py   # report on the media files themselves
```

---

## Scripts Reference

Every script in `scripts/` and `ops/`, grouped by how much the stack depends on
it. **Required** means something breaks, silently, without it. **Recommended**
keeps downloads and playback clean. **Optional** covers specific extras.

Conventions shared by all of them:

- **Dry run by default.** Anything that changes state does nothing until you pass
  `--apply`. Read-only scripts say so on their card.
- **No hardcoded paths.** The repo location comes from the script itself, the
  media drive from `$MEDIA_ROOT` (default `/mnt/jellyfin`), and API keys from
  each app's `config/<app>/config.xml` ([`scripts/stack_env.py`](scripts/stack_env.py)).
  Clone the repo anywhere.
- **Units come from the repo.** `sudo ops/install-units.sh --apply` installs every
  timer below, rewritten for your clone's path.
- **Logs.** Shell scripts write to `logs/` in the repo. Python units log to the
  journal: `journalctl -u media-stack-<name> -n 50`.

### Required

#### `apply-filter-policy.py` + `filter_policy.py`: release filtering

| | |
|---|---|
| **Problem** | Out of the box, Radarr and Sonarr grab whatever ranks first: 4K HDR, 50 GB Remuxes, cam rips relabelled as WEB, `.exe` fakes, dub-only or raw anime. On a Pi 5, most of those can't play at all |
| **Changes** | Radarr, Sonarr, Prowlarr and qBittorrent settings (writes) |
| **Run** | `python3 scripts/apply-filter-policy.py install` (dry run) → `install --apply` |
| **Timer** | `assign-profiles`, daily 04:40 (`apply-filter-policy.py assign --apply`) |
| **If it fails** | `Radarr and Sonarr must both be running`: check `docker ps`. `<app> refused PUT ...` prints the app's own reason, usually a missing folder (`sudo ops/setup-folders.sh`) |

`filter_policy.py` is the single source of truth: every custom format, score,
size cap and blocklist. Edit it there, never in the apps' UIs, then re-run
`install --apply`. A hand edit in the UI shows up as drift in `audit-filters.py`,
and the next `install` reverts it. The tunable values are listed at the top of the
file and in [Tuning the filters](#tuning-the-filters).

The daily `assign` stage moves foreign-original titles (tagged `foreign` by
auto-tagging) onto `Foreign 1080p`, which keeps upgrading until a release with the
English dub appears. Once a movie's file carries the original audio and English,
it moves back to the standard profile so it is never "upgraded" away.

#### `sync-qbit-vpn-ip.sh`: keep qBittorrent on the tunnel

| | |
|---|---|
| **Problem** | qBittorrent has to bind to the VPN tunnel's IP. When the tunnel reconnects with a new IP, or ProtonVPN hands out a new forwarded port, its sockets silently stop working: every tracker announce fails with `EPERM` |
| **Changes** | `Session\Interface` in qBittorrent's config (restarts qBittorrent when the IP changes); the listening port, via the Web API |
| **Run** | `sudo scripts/sync-qbit-vpn-ip.sh` |
| **Unit** | `vpn-sync`, an always-on service that polls every 30 s |
| **If it fails** | `tail logs/vpn-ip-sync.log`. `docker exec gluetun ip addr show tun0` must show an address, or gluetun itself is down |

#### `check-port-forward.sh`: heal dead port forwarding

| | |
|---|---|
| **Problem** | Gluetun asks ProtonVPN for a forwarded port once per session. If that request is missed, it never retries: the container stays "healthy", the port is `0`, and thin swarms sit at 0 seeds / 0 peers looking dead. It went unnoticed for 43 hours once |
| **Changes** | Restarts gluetun, waits for a non-zero port, then restarts qBittorrent |
| **Run** | `sudo scripts/check-port-forward.sh` |
| **Timer** | `port-forward-guard`, every 2 min |
| **If it fails** | `tail logs/port-forward-guard.log`. A port that stays `0` after restarts means the WireGuard key was made without NAT-PMP: generate a new one |

#### `check-media-mount.sh`: catch the empty-folder boot race

| | |
|---|---|
| **Problem** | The media drive is `nofail` in fstab, so Docker can start the containers before it mounts. They then bind the empty mount-point folder on the SSD and run "healthy" with an empty library. It stalled every torrent for three days once |
| **Changes** | Recreates only the affected containers |
| **Run** | `sudo scripts/check-media-mount.sh` |
| **Timer** | `mount-guard`, every 5 min |
| **If it fails** | `tail logs/mount-guard.log`. `WARN ... not a mountpoint` means the drive itself is missing: check cables, power, and `dmesg` |

It compares filesystem identity (`st_dev`) inside and outside each container,
not paths, so it can't be fooled by an empty folder at the right path.

#### `lan-only-ports.sh`: keep the admin UIs off the internet

| | |
|---|---|
| **Problem** | Docker publishes every UI on all interfaces, and Docker's iptables rules bypass `ufw`. Internet scanners reached qBittorrent's Web UI within hours of a router port-forward existing |
| **Changes** | An iptables chain (IPv4 and IPv6) allowing ports `8080, 6767, 9696, 7878, 8989, 5055, 5000, 13378, 8084, 8090, 4567` from private networks only |
| **Run** | `sudo scripts/lan-only-ports.sh` |
| **Timer** | `lan-only-ports`, every 10 min (Docker rewrites its rules on restart) |
| **If it fails** | `sudo iptables -L MEDIA_LAN_ONLY -n`. To keep an extra port LAN-only, add it to `LAN_ONLY_EXTRA_PORTS` in `.env` |

Remote access goes through Nginx Proxy Manager on 80/443 only.

#### `ops/setup-folders.sh` and `ops/install-units.sh`: setup

| | |
|---|---|
| **Problem** | Folders Docker creates itself are root-owned, so Seerr and Suwayomi fail to start. Units copied by hand point at the wrong repo path |
| **Changes** | Creates the media and config folders with the right owners; installs and enables systemd units |
| **Run** | `sudo ops/setup-folders.sh` (once, before the first `docker compose up`); `sudo ops/install-units.sh --list` / `--apply` / `--only a,b` / `--all` |
| **If it fails** | `setup-folders.sh` refuses to run unless `.env` exists and the drive is mounted, so it can't write into an empty mount point |

#### `stack_env.py`: shared paths

Not run directly. Every Python script imports the repo path, `$MEDIA_ROOT`, app
ports and API keys from here. Override with `MEDIA_STACK_DIR`, `MEDIA_ROOT`,
`RADARR_PORT`, `SONARR_PORT` or `PROWLARR_PORT`.

### Recommended

#### `reap-stalled.py`: remove dead and fake downloads

| | |
|---|---|
| **Problem** | A torrent with no peers waits forever: Radarr and Sonarr only retry a *failed* download, and a stalled one never fails. Separately, a fake (an `.exe` the qBittorrent filter skipped) finishes at 0 bytes and sits in the import queue forever |
| **Changes** | Removes the download, **blocklists** the release (so the next search can't pick it again), and triggers a new search |
| **Run** | `python3 scripts/reap-stalled.py` (dry run) · `--apply` · `--hours N` (default 2) · `--unimportable` |
| **Timer** | `reap-stalled`, every 30 min, with `--apply --unimportable` |
| **If it fails** | It only touches downloads at exactly 0 bytes, so a slow but live download is never killed. If qBittorrent is unreachable, it falls back to a conservative check and says so |

#### `verify-imports.py`: check the file, not the title

| | |
|---|---|
| **Problem** | Every filter judges the release *title*, and titles lie. A release with no subtitle tag can still be a raw with no English subs, or English-dub-only for a Japanese show |
| **Changes** | Probes each recent import with ffprobe: English **text** subtitles, the original-language audio, ≤1080p, no HDR. A file that fails gets Bazarr's 6 h grace period, then a search for a better release (the current file stays until the new one imports) |
| **Run** | `python3 scripts/verify-imports.py` (report) · `--apply` · `--hours 72` · `--grace 6` · `--no-search` |
| **Timer** | `verify-imports`, every 30 min |
| **If it fails** | Needs `ffprobe` (`sudo apt install ffmpeg`). State is kept in `~/.local/state/media-stack/verify-imports.json` |

#### `extract-subs.py`: subtitles that don't force a transcode

| | |
|---|---|
| **Problem** | Jellyfin can't send ASS/SSA subtitles (standard for anime) as text, so it burns them into the video. That turns a direct play into a software re-encode at about 0.1x real time |
| **Changes** | Writes an `.en.srt` sidecar next to each video whose only English track is embedded ASS. Skips files whose English track is already text |
| **Run** | `python3 scripts/extract-subs.py` (dry run) · `--apply` · `--series "Name"` · `--limit N` |
| **Timer** | `extract-subs`, hourly |
| **If it fails** | Needs `ffmpeg`. Bitmap tracks (PGS/VobSub) can't be converted to text; those titles need a Bazarr subtitle instead |

#### `audit-filters.py`: does the live config match the policy?

| | |
|---|---|
| **Problem** | Config drifts silently. Prowlarr once reset the seeder minimum on all 16 indexers, and a comma-separated blocklist stored one pattern that matched nothing |
| **Changes** | Nothing (read-only). About 300 checks: scores, sizes, banned qualities, the HD group, codec regexes, ignored terms, seeders, indexer tags, qBittorrent's blocklist, foreign profile assignment |
| **Run** | `python3 scripts/audit-filters.py`, exiting 0 on `PASS` and 1 on drift |
| **Timer** | none; run it after any change. `install` fixes whatever it reports |

#### `audit-library.py`: does the library actually play?

| | |
|---|---|
| **Problem** | Problems inside the files: a signs-and-songs track flagged as the default subtitle, bitmap-only subtitles, interlaced video, bitrates over the cap, orphaned sidecars |
| **Changes** | Nothing (read-only report, always exits 0) |
| **Run** | `python3 scripts/audit-library.py` |
| **Timer** | `audit-library`, Sundays 04:00; read it with `journalctl -u media-stack-audit-library` |

#### `fix-track-flags.py`: repair default/forced flags

| | |
|---|---|
| **Problem** | Many anime releases flag the signs-and-songs track as default+forced, so viewers get karaoke instead of dialogue. Some flag the commentary audio as default |
| **Changes** | MKV header flags only, via `mkvpropedit`: instant and no re-encode |
| **Run** | `python3 scripts/fix-track-flags.py` (dry run) · `--apply` · `--series "Name"` |
| **Timer** | none; run it after `audit-library.py` reports bad flags. Needs `mkvtoolnix` |

#### `dedupe-subs.py`: remove duplicate subtitles

| | |
|---|---|
| **Problem** | A sidecar that repeats an embedded English track shows up as a second "English" option, and switching between the two leaves both drawn on screen |
| **Changes** | Moves redundant sidecars out of the library (not deleted) |
| **Run** | `python3 scripts/dedupe-subs.py` (dry run) · `--apply` · `--series "Name"` |
| **Timer** | none |

#### `replay-filters.py`: test a policy change before applying it

| | |
|---|---|
| **Problem** | A score change can flip which release wins, or make the whole library "upgrade" at once |
| **Changes** | Nothing (read-only). Scores real release titles through the apps' own parser: must-pass cases, the grab history, and which library files would drop below cutoff |
| **Run** | `python3 scripts/replay-filters.py` · `--skip history library` |

#### `ops/pi-backup.sh`: weekly cold backup

| | |
|---|---|
| **Problem** | The original's SD card died mid-migration, and this backup is what restored it |
| **Changes** | Stops Jellyfin and the containers (so every database is copied consistent), rsyncs `/etc`, Jellyfin's data and the home folder (including `config/`) to `/mnt/backup`, then restarts everything, even if the job is killed partway |
| **Run** | `sudo systemctl start pi-backup` |
| **Timer** | `pi-backup`, Sundays 03:30 (install with `--only pi-backup`; needs `/mnt/backup`) |
| **If it fails** | `journalctl -u pi-backup`. If the backup drive drops mid-run, the unit's `ExecStopPost` still brings the stack back |

### Optional

#### `sync-jellyfin-collections.py`: franchise collections

Builds Jellyfin collections from Radarr's TMDB franchise data (3+ films on TMDB,
2+ owned), plus static ones (studios, directors, cross-library sets) listed in
`scripts/jellyfin-collections.json`. Start from
`scripts/jellyfin-collections.example.json`. Run `--apply`; unit
`sync-collections`, daily 05:30 (`--only sync-collections`).

#### Comic tooling

For back catalogue Mylar3 can't get by itself. See
[`RUNBOOK-books-comics.md`](RUNBOOK-books-comics.md).

| Script | Purpose |
|---|---|
| `find-comic-source.py` | Search GetComics across title variants (arc, collected edition, run range): one query is a sample, not an answer |
| `fetch-getcomics-pack.py` | Download a pack resumably and verify the size, because a dropped connection once looked like a finished 21%-complete file |
| `ingest-comic-pack.py` | Extract only the wanted issues and import them with an explicit ComicID, because Mylar3 matches packs by issue range and ignores the year |
| `verify-comics-library.py` | Read-only: mis-filed packs, missing files, untracked files |
| `build-comic-collection.py` | Repack loose issues with ComicInfo.xml so Kavita groups and orders them |
| `comics-status.py`, `comics-autosync.sh` | Reading-order status and Kavita list refresh. These need the original's personal reading-order data, which isn't in the repo |
| `collection_config.py` | Loads personal collection data from `scripts/collection-config.json` (gitignored; see the `.example.json`) |

---

## Release Filtering

This is where most of the engineering went. The goal is a file that **direct plays**
in a browser, because the alternative is a transcode this hardware cannot perform.

### Quality profiles

One profile per app: `Mobile 1080p` (Radarr), `Anime 1080p` and `TV 1080p`
(Sonarr). WEB-DL, WEBRip and BluRay at 720p and 1080p share **one quality group**
(`HD`). Ranked separately, quality outranked every custom format: WEB and BluRay
kept "upgrading" each other, and a 1080p English dub beat a 720p original. Grouped,
they tie on quality, so the format score decides: language and subtitles first,
resolution second (`Res-720p` -300, so 1080p still wins among equals and 720p files
remain upgradable). HDTV-720p/1080p are in the group too: below it, a file labelled
HDTV (Chainsaw Man's dual-audio set, 2026-11-09) was "upgraded" by a -1300 German-dub
AV1 pack, because a better quality wins whatever its score. Apply with
`apply-filter-policy.py hdtv --apply`.

The policy lives in `scripts/filter_policy.py`; `apply-filter-policy.py` writes it,
`replay-filters.py` tests it against real release titles through the apps' own
parser, and `audit-filters.py` checks the live config against it.

### Size ceilings

Limits are expressed in MB per minute, which the apps multiply by runtime, so the
effective cap is a constant bitrate:

| Quality | Cap | Effective |
|---|---|---|
| WEBDL / WEBRip / HDTV 1080p | 100 to 110 MB/min | 13.3 to 14.7 Mbps |
| Bluray-1080p | 110 MB/min | 14.7 Mbps |
| Remux-1080p | 110 MB/min | 14.7 Mbps |

All of these scale with one value, `MAX_MB_PER_MIN` in `filter_policy.py`; see
[Tuning the filters](#tuning-the-filters).

`Bluray-1080p` originally had **no ceiling at all**, which is why 35 Mbps files kept
arriving even after Remux was disallowed. A floor of 20 MB/min also rejects
low-bitrate rips.

### Custom formats

`minFormatScore` is -5000, so anything at -10000 is refused outright while a stack
of soft penalties (a raw HEVC release, say) is still a last-resort grab.
`cutoffFormatScore` is 0: raws and dub-only files land below it and upgrade on
their own when a better release appears.

The audio order is: original + English dub, then original + English subs, then
original alone, then English dub alone. Third-language dubs are refused.

| Format | Score | Reason |
|---|---|---|
| `HDR-or-DV` | -10000 | tone mapping to SDR is the most expensive transcode |
| `VC1` | -10000 | no browser decodes VC-1 |
| `Hardcoded-Subs` | -10000 | subtitles burned into the picture, cannot be disabled |
| `Multi-File-Bundle` | -10000 | one torrent, many videos, wrong file imported |
| `Foreign-Dub-Only-v2` | -10000 | a third-language dub with neither the original nor English audio |
| `Non-Latin-Title` | -10000 | foreign-language edition |
| `Cam-Laundered` | -10000 | cam rip relabelled as WEB |
| `Upscaled` | -10000 | fake 1080p from a 720p source |
| `Sample` | -10000 | a 90 second clip imported as the feature |
| `Audio-Description` | -10000 | narrated for accessibility, a different product |
| `3D-or-SBS` | -10000 | side-by-side 3D plays as two squished images |
| `Dub-Only` | -800 | English dub with no original audio: last resort |
| `Raw-Release`, `JPN-Unsubbed`, `ToonsHub-Unsubbed` | -750 | raws with no English subs |
| `AV1`, `Hi10P` | -500 | almost nothing decodes these |
| `HEVC-x265` | -300 | browsers cannot decode it, but allowed as a fallback |
| `Res-720p` | -300 | 1080p wins among otherwise equal releases |
| `HEVC-10bit` | -150 | stacks with the above to -450 |
| `Dual-Audio-v2` | +500 | original language plus English dub |
| `Eng-Sub-Evidence` | +250 | sub tags, trusted subbing groups, streaming WEB-DLs |
| `Chinese Audio` | +100 | only when Chinese is the original language (Ne Zha etc.) |
| `Dual-Wrong-Language` | -1000 | a dual pack of English plus a third language, without the original (`Ne Zha DUAL ENG ITA`) |
| `Dual-Unverified` | -400 | a bare `DUAL`/`MULTi` naming no English: French scene MULTi is French + original, `DuaL-TURKO` is Turkish + original. Nets +100, below original + English subs |

**Foreign originals.** Every non-English-original film, and every non-anime foreign
series, is auto-tagged `foreign` and moved daily onto `Foreign 1080p`
(`apply-filter-policy.py assign`) until its file actually carries the original
audio and English; then it moves back to the standard profile, so a finished
dual-audio file is never "upgraded" away. It has the same formats, with two differences:
its cutoff is dual audio (500), so a file with the original audio + subs keeps
upgrading until a release that adds the English dub appears; and HEVC costs less
(-100 / -50), so a dual-audio HEVC release outranks an original-only x264 one. HEVC
plays directly on the TV and phone apps; only browsers transcode it.

Anime series (Sonarr tag `anime`) and JP/CN/KR-original films (Radarr tag
`jp-cn-kr`), both applied by auto-tagging, get a **120-minute delay** that a release
scoring 250 or more skips. Raws are usually posted before the subbed release, so
the delay stops the first upload from winning by default.

**HEVC is penalised, not banned.** At 1080p it transcodes at 1.4x, which is
watchable, and dual-audio anime is predominantly HEVC. Banning it would cost the
English dub on most anime. 4K HEVC is a different matter and 2160p is disallowed
entirely.

### Seeders and indexers

A minimum of **3 seeders** per indexer, set in **Prowlarr's app sync profile** so it
is not overwritten downstream. 10 blocked titles whose only releases had 4-9
seeders; 3 still rules out dead swarms. Every indexer has the same priority (25),
because the apps compare priority *before* seeders.

How the apps rank releases:

1. **Rejection first.** Quality not in profile, size outside limits, format score
   below minimum, ignored terms, too few seeders.
2. **Then ordering:** quality, custom format score, protocol, indexer priority, and
   seeders last, in log10 buckets (1-3, 4-31, 32-316, 317+). With equal priorities
   and coarse scores, the healthiest swarm wins within a tier.

Anime-only indexers (Nyaa, Tokyo Toshokan, SubsPlease, Anime Tosho, Bangumi Moe)
are tag-scoped to anime series and JP/CN/KR films: untagged, Nyaa served `.exe`
fakes named like western TV releases.

### Fakes and malware

- qBittorrent skips executables **and archives** (`*.zip`, `*.rar`, `*.7z`,
  `*.iso`). A `.zip` holding a 1.3 GB `.exe` came through Knaben in 2026-11, and
  there is no unpacker, so an archive can never import anyway. The Web API takes
  the list **one pattern per line**; sent comma-separated, it stores a single pattern
  that matches nothing (the filter was silently off 11-08 to 11-10, and a 980 MB
  `.exe` downloaded). `audit-filters.py` asks qBit for the list and checks each glob.
- Release titles ending in `.exe` or an archive extension are ignored in both apps.
- `reap-stalled.py --unimportable` (every 30 min) removes and blocklists finished
  downloads the app refuses to import (no eligible files, unsupported extension,
  or an executable inside), then searches again.

### Subtitles

One owner per job, so nothing stacks or duplicates:

| Job | Owner |
|---|---|
| Download missing English subs | Bazarr only (OpenSubtitles.com, Podnapisi, YIFY, TVsubtitles, Anime Tosho, Subdl) |
| Embedded ASS to SRT sidecar (avoids burn-in) | `extract-subs.py`; skips files whose English track is already text |
| Subs bundled in torrents | nobody: `importExtraFiles` is off |
| Styling | Jellyfin Enhanced (web, desktop and phone apps); TV apps use their own settings |
| Verification | `verify-imports.py`: probes each import for English text subs and original audio, and after Bazarr's 6 h grace pushes a better release |

Bazarr ignores PGS/VobSub tracks (`ignore_pgs_subs`), because a bitmap track only
plays by burning in. A language profile must be **assigned per item**, not merely
defined. `dedupe-subs.py` finds sidecars that duplicate an embedded text track.

### Tuning the filters

Everything above lives in [`scripts/filter_policy.py`](scripts/filter_policy.py).
To change the behaviour, edit that file and re-apply:

```bash
nano scripts/filter_policy.py
python3 scripts/apply-filter-policy.py install            # dry run: shows exactly what will change
python3 scripts/apply-filter-policy.py install --apply
python3 scripts/audit-filters.py                          # PASS
```

Don't change these settings in the Radarr or Sonarr UI. The next `install`
writes the file's values back, and `audit-filters.py` reports the difference as
drift.

**File size: `MAX_MB_PER_MIN`.** Radarr and Sonarr cap size per minute of
runtime, so one number sets every ceiling and they all scale with it:

| `MAX_MB_PER_MIN` | 2 h 1080p film | 45 min episode | Bitrate |
|---|---|---|---|
| 60 | ~7 GB | ~2.6 GB | 8 Mbps |
| **110** (default) | **~13 GB** | **~4.8 GB** | **14.7 Mbps** |
| 200 | ~23 GB | ~8.8 GB | 26.7 Mbps |

**Why a 50 GB 1080p file can't arrive.** A file that size is a Remux: the
untouched disc stream at about 55 Mbps. Remux and every 2160p quality are
switched off in all the profiles, including Radarr's built-in `Any` and
`HD-1080p`, so they are refused whatever `MAX_MB_PER_MIN` is set to. A 1080p
encode over the cap is refused by size.

**Other common changes:**

| Want | Change in `filter_policy.py` |
|---|---|
| Prefer the English dub over subtitles | `"Dub-Only": -800` → `300` in `V2_SCORES` |
| HEVC is fine (no browser viewers, TV/phone apps only) | `"HEVC-x265"` and `"HEVC-10bit"` → `0` |
| Never grab a specific format | set its score to `-10000` (anything below `V2_MIN_FORMAT_SCORE`, -5000, is refused) |
| Skip thin swarms more aggressively | `MIN_SEEDERS = 3` → higher (titles with only small swarms then never download) |
| No 2-hour wait for subbed anime | `DELAY_MINUTES = 0` |
| Block more file types in qBittorrent | add globs to `QBIT_EXCLUDED` |

To check a scoring change against real release titles before applying it, run
`python3 scripts/replay-filters.py`. It scores titles through the apps' own
parser.

---

## Getting Started

This is a complete, step-by-step build of this stack on the same hardware. Follow
it top to bottom. Every phase ends with a **Checkpoint**: don't move on until it
passes, because later phases assume earlier ones are right.

Throughout, `<pi-ip>` is the Pi's LAN address (for example `192.168.1.50`), and
web UIs are opened from any computer on the same network.

### Materials

**Hardware** (what the original runs on):

| Item | Notes |
|---|---|
| Raspberry Pi 5, **8 GB** | 4 GB works for the video side alone; 8 GB runs everything here |
| Official 27 W USB-C power supply | Needed to power USB drives from the Pi. Weaker supplies cause drive drop-outs |
| Active cooler | Sustained load during imports and subtitle extraction |
| USB SSD, 250 GB | Boot drive. The OS **does not live on an SD card**: the original's SD card died and caused daily freezes |
| 6 TB USB 3 hard drive | Media library (WD Elements, WD60NDZW in the original) |
| 1 TB USB hard drive | Weekly backup target (WD Elements, WD10JDRW) |
| Ethernet cable | Wired to the router. Do not run this over Wi-Fi |
| Another computer | To flash the SSD with Raspberry Pi Imager and use the web UIs |

**Accounts:**

| Account | Used for | Cost |
|---|---|---|
| [ProtonVPN](https://protonvpn.com) **Plus** | VPN with port forwarding (NAT-PMP). The free tier has no port forwarding and no P2P servers | paid |
| [DuckDNS](https://www.duckdns.org) | Free hostnames for remote access (phase 14) | free |
| [OpenSubtitles.com](https://www.opensubtitles.com) + [Subdl](https://subdl.com) | Subtitle downloads in Bazarr | free |
| [ComicVine](https://comicvine.gamespot.com/api/) API key | Comic metadata for Mylar3 | free |
| [Hardcover](https://hardcover.app) API key | Book metadata for Shelfmark | free |

### Phase 1: Flash the SSD and boot from it

1. On your other computer, open **Raspberry Pi Imager**:
   - **Device:** Raspberry Pi 5
   - **OS:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (64-bit)**
   - **Storage:** the USB SSD
   - **Edit settings:** set a hostname (e.g. `raspberrypi`), a username and
     password, your Wi-Fi country, the timezone, and under **Services** tick
     **Enable SSH** (password authentication)
2. Write the image, then plug the SSD into one of the Pi's **blue USB 3 ports**.
   Leave the SD slot empty, connect Ethernet, and power on. With no SD card, the
   Pi 5 boots from USB.
3. From your computer: `ssh <username>@<pi-ip>` (find the IP in your router's
   client list).
4. Update everything, including the bootloader:

   ```bash
   sudo apt update && sudo apt full-upgrade -y
   sudo rpi-eeprom-update -a
   sudo apt install -y git python3 ffmpeg mkvtoolnix
   sudo reboot
   ```

   `ffmpeg` (ffprobe) and `mkvtoolnix` (mkvpropedit) are used by the subtitle and
   audit scripts.

5. In your router, give the Pi a **DHCP reservation** so `<pi-ip>` never changes.

> **Checkpoint.** `findmnt /` shows `/dev/sda2`, and `lsusb -t` shows the SSD at
> `5000M`. If it shows `480M`, it is in a black USB 2 port.

### Phase 2: Mount the media and backup drives

1. Plug the **6 TB drive into the other blue USB 3 port** and the **1 TB backup
   drive into a black USB 2 port** (it only runs weekly, and the two USB 3 ports
   go to the SSD and the media drive).
2. Identify them:

   ```bash
   lsblk -o NAME,SIZE,MODEL,LABEL
   ```

3. **New drives only. This erases them.** Replace `sdX` with the right device:

   ```bash
   sudo parted /dev/sdX --script mklabel gpt mkpart primary ext4 0% 100%
   sudo mkfs.ext4 -L jellyfinMedia /dev/sdX1     # the 6 TB drive
   # repeat for the 1 TB drive with: sudo mkfs.ext4 -L pi-backup /dev/sdY1
   ```

4. Get their UUIDs and create the mount points:

   ```bash
   sudo blkid -s UUID -o value /dev/sdX1   # media
   sudo blkid -s UUID -o value /dev/sdY1   # backup
   sudo mkdir -p /mnt/jellyfin /mnt/backup
   ```

5. Add both to `/etc/fstab` (`sudo nano /etc/fstab`), using your UUIDs:

   ```
   UUID=<media-uuid>   /mnt/jellyfin  ext4  defaults,noatime,nodiratime,nofail,x-systemd.device-timeout=30  0  2
   UUID=<backup-uuid>  /mnt/backup    ext4  defaults,noatime,nofail  0  2
   ```

   `nofail` keeps a missing drive from blocking boot. The catch is that
   containers can then start **before** the drive mounts and see an empty folder.
   The `mount-guard` unit (phase 11) detects and repairs exactly that.

6. Mount them and create the three video library folders (phase 4 creates the
   rest and sets ownership):

   ```bash
   sudo systemctl daemon-reload && sudo mount -a
   sudo mkdir -p /mnt/jellyfin/Movies "/mnt/jellyfin/TV Shows" /mnt/jellyfin/Anime
   ```

> **Checkpoint.** `findmnt /mnt/jellyfin` and `findmnt /mnt/backup` each show
> their drive, and `lsusb -t` shows the media drive at `5000M`.

### Phase 3: Install Docker and Jellyfin

1. Docker:

   ```bash
   curl -fsSL https://get.docker.com | sh
   sudo usermod -aG docker $USER
   ```

   Log out and back in so the group applies.

2. Jellyfin runs **natively**, not in a container, so it can use the Pi's video
   decoder without device passthrough:

   ```bash
   curl https://repo.jellyfin.org/install-debuntu.sh | sudo bash
   sudo systemctl enable --now jellyfin
   ```

3. Note Jellyfin's user and group IDs. They become `PUID`/`PGID` in phase 4:

   ```bash
   id jellyfin        # e.g. uid=111(jellyfin) gid=123(jellyfin)
   ```

   The containers write files as `PUID:PGID` and native Jellyfin reads them, so
   matching IDs means permissions never get in the way.

4. Open `http://<pi-ip>:8096` and run the setup wizard. Create the admin user,
   then add three libraries (**Add Media Library**):

   | Content type | Name | Folder |
   |---|---|---|
   | Movies | Movies | `/mnt/jellyfin/Movies` |
   | Shows | TV Shows | `/mnt/jellyfin/TV Shows` |
   | Shows | Anime | `/mnt/jellyfin/Anime` |

   (The folders were created in phase 2.)

5. **Dashboard → Playback → Transcoding:**
   - **Hardware acceleration:** None
   - **Enable hardware encoding:** off
   - **Enable tone mapping:** off
   - **Throttle transcodes:** on · **Delete segments:** on
   - Save

   The Pi 5 has a hardware **decoder** but no **encoder**. Anything that has to be
   re-encoded is done in software at about a quarter of real time, which is
   unwatchable. That is why the filtering in phase 8 exists: it picks files that
   play without re-encoding.

6. **Dashboard → General → Cache path:** leave it at `/var/cache/jellyfin` (on
   the SSD). Never point it at the media drive.

> **Checkpoint.** `docker run --rm hello-world` prints "Hello from Docker!", and
> Jellyfin's dashboard loads at `http://<pi-ip>:8096`.

### Phase 4: Clone, configure and start the stack

1. Clone the repo into your home folder:

   ```bash
   cd ~
   git clone https://github.com/Derec58/raspberry-pi-media-stack.git
   cd raspberry-pi-media-stack
   cp .env.example .env
   ```

2. **Get the ProtonVPN WireGuard key.** In [account.protonvpn.com](https://account.protonvpn.com)
   → **Downloads → WireGuard configuration**:
   - **Name:** `pi` · **Platform:** Router (or GNU/Linux)
   - **NAT-PMP (Port Forwarding):** **on**. This is the setting that matters
   - Pick any **United States** server marked **P2P**, then **Create**
   - From the config shown, copy **only** the `PrivateKey = ...` value

   You don't need to download the `.conf` file. Gluetun picks its own P2P server
   (`SERVER_COUNTRIES=United States`, `PORT_FORWARD_ONLY=on` in
   `docker-compose.yml`), and the key works on any of them.

3. Edit `.env` (`nano .env`):

   ```ini
   PUID=111                 # from `id jellyfin` (phase 3)
   PGID=123
   TZ=America/Los_Angeles   # your timezone
   WIREGUARD_PRIVATE_KEY=<the PrivateKey value>
   KAVITA_API_KEY=          # fill in later (phase 13); leave blank for now
   ```

4. Create every media and config folder with the right owner. This has to happen
   **before** the first start: a folder Docker creates itself is root-owned, and
   Seerr and Suwayomi then fail to start.

   ```bash
   sudo ops/setup-folders.sh
   ```

5. Start everything:

   ```bash
   docker compose up -d
   docker ps --format 'table {{.Names}}\t{{.Status}}'
   ```

   The first pull takes several minutes. `gluetun` needs up to two minutes to
   report `healthy`, and qBittorrent waits for it.

> **Checkpoint.** All containers are `Up`. Then confirm the VPN and the forwarded
> port:
>
> ```bash
> docker exec gluetun wget -qO- http://127.0.0.1:8000/v1/publicip/ip   # a ProtonVPN IP, not yours
> docker exec gluetun wget -qO- http://127.0.0.1:8000/v1/portforward   # {"port":<non-zero>}
> ```
>
> `{"port":0}` means no port forwarding: recheck that NAT-PMP was on when you
> generated the key.

### Phase 5: qBittorrent

Open `http://<pi-ip>:8080`. The LinuxServer image prints a temporary password on
first start:

```bash
docker logs qbittorrent 2>&1 | grep -i password
```

Log in as `admin`, then go to **Tools → Options** (gear icon):

| Tab | Setting | Value |
|---|---|---|
| Downloads | Default Torrent Management Mode | **Automatic** |
| Downloads | Default Save Path | `/data/downloads/completed` |
| Downloads | Keep incomplete torrents in | on, `/data/downloads/incomplete` |
| Downloads | Append .!qB extension to incomplete files | on |
| Connection | Use UPnP / NAT-PMP port forwarding from my router | **off** (gluetun forwards the port and sets it here itself) |
| BitTorrent | Torrent Queueing | on: max active downloads **6**, uploads **5**, torrents **10** |
| BitTorrent | Do not count slow torrents in these limits | on: download rate **2** KiB/s, upload rate **2** KiB/s, timer **60** s |
| BitTorrent | When ratio reaches | **0**, then **Pause torrent** (no seeding; raise this if you want to seed) |
| Web UI | Bypass authentication for clients on localhost | **on** (the scripts and gluetun's port update rely on it) |
| Web UI | Authentication | set your own username and password, and note them for the next phases |

Leave **Advanced → Network interface / Optional IP address to bind to** alone.
The `vpn-sync` unit (phase 11) binds qBittorrent to the tunnel's IP and keeps it
updated. The excluded-file list (no `.exe`, no archives) is written by the filter
install in phase 8.

**Categories.** In the left sidebar, right-click **Categories → Add category** for
each one:

| Category | Save path |
|---|---|
| `movies` | `/data/downloads/completed/movies` |
| `tv` | `/data/downloads/completed/tv` |
| `anime` | `/data/downloads/completed/anime` |
| `books` | `/data/downloads/completed/books` |
| `audiobooks` | `/data/downloads/completed/audiobooks` |
| `comics` | `/data/downloads/completed/comics` |
| `manual` | `/data/downloads/completed/manual` |
| `prowlarr` | *(empty)* |

> **Checkpoint.** The status bar at the bottom shows a green connection icon
> within a few minutes (a reachable, forwarded port).

### Phase 6: Prowlarr (indexers)

Prowlarr holds the torrent sites and hands them to Radarr, Sonarr and Mylar3.
Open `http://<pi-ip>:9696` and set up a login when asked (Forms, username and
password).

1. **Settings → Indexers → Indexer Proxies → + → FlareSolverr:**
   Name `FlareSolverr` · Tags `flaresolverr` · Host `http://flaresolverr:8191` ·
   Request Timeout `60`. (The container named `flaresolverr` is actually Byparr,
   the maintained replacement.)
2. **Settings → Download Clients → + → qBittorrent:** Host `gluetun` · Port
   `8080` · your qBittorrent username and password · Category `prowlarr`.
3. **Settings → Apps → + → Radarr:**
   - Sync Level **Full Sync** · Tags **`arr`**
   - Prowlarr Server `http://prowlarr:9696` · Radarr Server `http://radarr:7878`
   - API Key: from Radarr (`http://<pi-ip>:7878` → Settings → General → Security)
   - Test, Save

   Repeat for **Sonarr** (`http://sonarr:8989`, API key from Sonarr's Settings →
   General).
4. **Indexers → Add Indexer.** Add each of these, set **Tags** as shown, and keep
   the **Standard** app profile:

   | Indexer | Tags | Notes |
   |---|---|---|
   | 1337x | `arr`, `flaresolverr` | set Base URL to **`https://1337x.st/`** (1337x.to IP-bans this traffic) |
   | EZTV | `arr` | TV |
   | Knaben | `arr` | meta-search |
   | The Pirate Bay | `arr` | |
   | Uindex | `arr` | |
   | YTS | `arr` | small x264 movie encodes |
   | RuTracker.org | `arr` | needs a free RuTracker account |
   | Nyaa.si | `arr` | anime |
   | SubsPlease | `arr` | anime |
   | Anime Tosho | `arr` | anime |
   | Tokyo Toshokan | `arr` | anime |
   | Bangumi Moe | `arr` | anime |

   > **The `arr` tag is required.** Prowlarr only syncs indexers whose tags match
   > the app's tags. An untagged indexer silently reaches nothing.

   **Do not add LimeTorrents.** It served six fake releases that were Windows
   executables, and one reached the library.

5. On the **Indexers** page, click **Sync App Indexers**.

The 3-seeder minimum and equal priorities are applied by the filter install in
phase 8, as is limiting the anime sites to anime (untagged, Nyaa served `.exe`
fakes named like western TV releases).

> **Checkpoint.** In Radarr and Sonarr, **Settings → Indexers** lists the sites
> with a `(Prowlarr)` suffix.

### Phase 7: Radarr and Sonarr

Both start with **Settings → General → Authentication: Forms** (set a login).

**Radarr** (`http://<pi-ip>:7878`):

1. **Settings → Media Management** (click **Show Advanced**):
   - **Root Folders → Add Root Folder:** `/data/Movies`
   - **Use Hardlinks instead of Copy:** on (the default; this is why everything
     shares one `/data` mount)
   - **Set Permissions:** on, chmod folder `775`
2. **Settings → Download Clients → + → qBittorrent:** Name `qBittorrent` · Host
   `gluetun` · Port `8080` · your login · Category **`movies`** · **Remove
   Completed** on · **Remove Failed** on.

**Sonarr** (`http://<pi-ip>:8989`): the same, with:

- Root folders **`/data/TV Shows`** and **`/data/Anime`**
- Download client category **`tv`**

Quality profiles, scores, size limits and the rest are **not** set by hand. The
next phase writes them.

> **Checkpoint.** In each app, **System → Status** shows no red health warnings
> about the download client or root folders.

### Phase 8: Install the release filters

This is the part that decides which file gets downloaded. Seerr only passes a
request along; Radarr and Sonarr choose the release, using the policy in
[`scripts/filter_policy.py`](scripts/filter_policy.py). See
[Release Filtering](#release-filtering) for what it does and why.

```bash
cd ~/raspberry-pi-media-stack
python3 scripts/apply-filter-policy.py install            # dry run: lists every change
python3 scripts/apply-filter-policy.py install --apply    # writes it
python3 scripts/audit-filters.py                          # checks the result
```

The install creates or updates, in order:

| Stage | What it sets |
|---|---|
| `cfs` | 28 custom formats: codec, HDR, fake and cam releases, language, subtitle evidence |
| `profiles` | `Mobile 1080p` + `Foreign 1080p` (Radarr); `TV 1080p`, `Anime 1080p` + `Foreign 1080p` (Sonarr): one 720p/1080p group, no Remux, no 4K |
| `bans` | Remux and 4K switched off in Radarr's built-in profiles too (`Any`, `HD-1080p`) |
| `sizes` | file size ceilings: 1080p capped at about 13 GB per 2-hour film |
| `tags` | auto-tags: `anime`, `jp-cn-kr`, `foreign` |
| `delay` | a 2-hour wait on anime and foreign titles, so a subbed release can beat the first raw upload |
| `release` | refused titles: `.exe`, archives, cam rips |
| `media` | no torrent-bundled subtitles; deleted files go to `/data/.recyclebin` for 7 days |
| `indexers` | Prowlarr: at least 3 seeders, equal priority; anime sites limited to anime |
| `qbit` | qBittorrent never downloads executables or archives, even inside a wanted torrent |

It is safe to re-run. A second run reports `0 change(s) to make.`

> **Checkpoint.** `audit-filters.py` ends with `PASS: all filter settings match
> policy`. If an indexer line fails, click **Sync App Indexers** in Prowlarr,
> wait a minute, and re-run the audit.

### Phase 9: Bazarr (subtitles)

Open `http://<pi-ip>:6767`.

1. **Settings → Sonarr:** Enabled · Address `sonarr` · Port `8989` · API key ·
   Test, Save. **Settings → Radarr:** Address `radarr` · Port `7878` · API key.
2. **Settings → Languages:**
   - **Languages Filter:** English
   - **Languages Profiles → Add New Profile:** Name `English`, add English (not
     hearing-impaired, not forced)
   - **Default Settings:** Series **English**, Movies **English** (on)
3. **Settings → Providers:** add **OpenSubtitles.com** (your login), **YIFY
   Subtitles**, **TVsubtitles**, **Anime Tosho** and **Subdl** (API key).
4. **Settings → Subtitles:**
   - **Use Embedded Subtitles:** on · **Ignore PGS** on · **Ignore VobSub** on
     (bitmap subtitles can only be shown by burning them in, which is a re-encode)
   - **Upgrade Previously Downloaded Subtitles:** on, 7 days
   - **Minimum score:** 90 (series), 70 (movies) · **Adaptive searching:** on
   - **Subtitle folder:** alongside the media file

A language profile only applies to items it is **assigned** to. The defaults
cover everything added from now on. For anything already imported, use **Series
→ Mass Edit** (and **Movies → Mass Edit**), select all, and set the profile to
English.

> **Checkpoint.** **System → Status** shows Sonarr and Radarr connected.

### Phase 10: Seerr (requests)

Open `http://<pi-ip>:5055`.

1. Choose **Jellyfin**. URL `http://<pi-ip>:8096` (the LAN IP, because Jellyfin
   runs outside Docker), then sign in with the Jellyfin admin.
2. **Libraries:** enable **Movies**, **TV Shows** and **Anime**, then **Sync
   Libraries**.
3. **Services → Add Radarr Server:**

   | Field | Value |
   |---|---|
   | Default Server | on · **4K Server** off |
   | Hostname / Port | `radarr` / `7878` · API key |
   | Quality Profile | **Mobile 1080p** |
   | Root Folder | `/data/Movies` |
   | Minimum Availability | Released |
   | Enable Scan | on |

4. **Services → Add Sonarr Server:**

   | Field | Value |
   |---|---|
   | Default Server | on · **4K Server** off |
   | Hostname / Port | `sonarr` / `8989` · API key |
   | Quality Profile / Root Folder | **TV 1080p** / `/data/TV Shows` |
   | Anime Quality Profile / Root Folder | **Anime 1080p** / `/data/Anime` |
   | Season Folders | on |

5. **Settings → Users:** enable Jellyfin sign-in and local sign-in; set the
   default permissions to **Request** and **Auto-Approve**.

> **Seerr does not filter anything.** It sends the title and profile to Radarr or
> Sonarr, and they pick the release. To change what gets downloaded, change
> [`scripts/filter_policy.py`](scripts/filter_policy.py), not Seerr. Foreign-language
> titles move onto `Foreign 1080p` automatically each morning (the `assign-profiles`
> unit).

> **Checkpoint.** Settings → Services shows both servers with a green status.

### Phase 11: Install the systemd units

These keep the stack correct after it is running (see [Scripts Reference](#scripts-reference)
for what each does):

```bash
sudo ops/install-units.sh --list           # what's available
sudo ops/install-units.sh                  # dry run
sudo ops/install-units.sh --apply          # install + enable the default set
sudo ops/install-units.sh --apply --only pi-backup   # the weekly backup (needs /mnt/backup)
```

> **Checkpoint.**
>
> ```bash
> systemctl list-timers 'media-stack-*' 'pi-backup*'
> systemctl status media-stack-vpn-sync --no-pager
> docker exec gluetun wget -qO- http://127.0.0.1:8080/api/v2/app/preferences | grep -o '"current_network_interface":"[^"]*"'
> ```
>
> The timers are listed with a next run time, `vpn-sync` is `active (running)`,
> and qBittorrent's bound interface is the tunnel IP (`10.2.0.2` on ProtonVPN).

### Phase 12: Jellyfin plugins and look

**Plugin repositories.** Dashboard → Plugins → **Repositories → +** (keep the
default *Jellyfin Stable*):

| Name | URL |
|---|---|
| Intro Skipper | `https://intro-skipper.org/manifest.json` |
| danieladov | `https://raw.githubusercontent.com/danieladov/JellyfinPluginManifest/master/manifest.json` |
| iamparadox | `https://www.iamparadox.dev/jellyfin/plugins/manifest.json` |
| n00bcodr | `https://raw.githubusercontent.com/n00bcodr/jellyfin-plugins/main/manifest.json` |

**Plugins.** Install from **Catalog** in this order, then restart Jellyfin
(`sudo systemctl restart jellyfin`):

1. **File Transformation**: the others build on it
2. **Home Screen Sections**: home rows (Continue Watching, Recently Added, ...)
3. **Custom Tabs**: extra home tabs
4. **Jellyfin Enhanced**: subtitle styling across the web, desktop and phone apps
5. **Media Bar**: featured-item banner
6. **Skin Manager**: themes
7. **Intro Skipper**: skip-intro button
8. **AniList**: anime metadata. In the **Anime** library's settings, move
   **AniList** to the top of the metadata downloaders
9. **Kodi Sync Queue**: only if you use Kodi

After changing Home Screen Sections, restart Jellyfin: it caches the rows.

**Collections (optional).** `scripts/sync-jellyfin-collections.py` builds
franchise, studio and director collections from
`scripts/jellyfin-collections.json`. Copy
`scripts/jellyfin-collections.example.json` to that name, edit it, then enable
the daily unit with `sudo ops/install-units.sh --apply --only sync-collections`.

> **Checkpoint.** Request a movie in Seerr. Within minutes it shows in Radarr's
> **Activity → Queue**, then downloads in qBittorrent. After the import it appears
> in Jellyfin. Play it in a browser: the dashboard's **Active Devices** card shows
> **Direct Playing**, not *Transcoding*.

### Phase 13: Books, comics and manga *(optional)*

The folders were created in phase 4. Each app is on the LAN only.

**Kavita** (`http://<pi-ip>:5000`), the reader for everything below. Create the
admin account, then **Settings → Libraries → Add**:

| Library | Type | Folder |
|---|---|---|
| Books | Book | `/books` |
| Comics | Comic | `/comics` |
| Magazines | Book | `/magazines` |
| Manga | Manga | `/manga` |

Copy **Settings → Account → API Key** into `.env` as `KAVITA_API_KEY`.

**Mylar3** (`http://<pi-ip>:8090`), which handles comics. Set a login under
**Settings → Web Interface**, add your **ComicVine API key** in Settings, and copy
Mylar's own API key. The rest is quickest in its config file. Stop the
container, edit `config/mylar3/mylar/config.ini`, and set these keys (the
original's values):

```ini
comicvine_api = <your ComicVine key>
destination_dir = /data/Comics
post_processing = True
file_opts = move
torrent_downloader = 5                       ; 5 = qBittorrent
qbittorrent_host = http://gluetun:8080
qbittorrent_username = <qBittorrent user>
qbittorrent_password = <qBittorrent password>
qbittorrent_label = comics
qbittorrent_folder = /data/downloads/completed/comics
enable_torznab = True
enable_ddl = True
enable_getcomics = True
ddl_location = /data/downloads/completed/comics
enable_rss = True
search_interval = 1440
```

Then `docker compose start mylar3`, and:

1. **Prowlarr → Settings → Apps → + → Mylar:** server `http://mylar3:8090`,
   Mylar's API key, tag **`arr`**. The indexers appear in Mylar3 as
   `<name> (Prowlarr)`.
2. In Mylar3's provider order, put **DDL(GetComics) first**. It skips the search
   delay, so it is the biggest speed-up. The original uses
   `provider_order = 0, DDL(GetComics), 1, 1337x (Prowlarr), 2, The Pirate Bay (Prowlarr), ...`
3. Open the **scheduler** and **resume** the RSS job. `enable_rss` only registers
   it; it stays paused until resumed.

Comic matching has many traps (same-name series, mislabelled packs).
[`RUNBOOK-books-comics.md`](RUNBOOK-books-comics.md) covers them.

**Shelfmark** (`http://<pi-ip>:8084`), which handles ebooks and audiobooks:

1. **Settings → Security → Authentication Method:** Local; create the admin.
2. **Settings → Prowlarr:** URL `http://prowlarr:9696`, Prowlarr's API key
   (Prowlarr → Settings → General), and pick the indexers to search. Shelfmark
   searches **every** indexer if the list is empty.
3. **Settings → Download client:** qBittorrent at `http://gluetun:8080`,
   categories `books` and `audiobooks`.
4. **Settings → Metadata:** Hardcover API key (`hc_...`). **Save** it and ignore
   the Test button: Shelfmark 1.3.9's test rejects valid short keys.
5. **Settings → Users:** Enable Requests on, and set **both** Default Ebook and
   Audiobook Mode to **Request Book**. Left on `download`, users bypass approval.

**Audiobookshelf** (`http://<pi-ip>:13378`): create the root user, then add a
library with folder `/audiobooks`.

**Suwayomi** (`http://<pi-ip>:4567`), for manga: **Browse → Extensions**, install
the sources you want (the extension index is set in `docker-compose.yml`), then
add series to the library. Chapters download as CBZ into the folder Kavita's
**Manga** library reads. Set a login under **Settings → Server** if others share
your LAN.

> The original also runs a second, shared Suwayomi instance on port 4568 for
> other users, defined in an untracked `docker-compose.override.yml`. Copy the
> `suwayomi` service block there under a new name (`suwayomi-p`), with its own
> `./config/suwayomi-p` folder and `0.0.0.0:4568:4567`, and add `4568` to
> `LAN_ONLY_EXTRA_PORTS` in `.env` if it should stay LAN-only.

### Phase 14: Remote access *(optional)*

Only Jellyfin and Seerr need to be reachable from outside (plus Kavita, if
friends read on it). Everything else stays LAN-only.

1. **DuckDNS:** create one subdomain per service, e.g. `yourjelly`,
   `yourrequests`, `yourkavita`. Keep them pointing at your home IP, either with
   the router's built-in DDNS client (how the original does it) or a cron job on
   the Pi:

   ```bash
   crontab -e
   # add:
   */5 * * * * curl -s "https://www.duckdns.org/update?domains=yourjelly,yourrequests&token=<token>&ip=" >/dev/null
   ```

2. **Router:** forward **TCP 80 and 443 only** to `<pi-ip>`. Nothing else needs
   to be open.
3. **Nginx Proxy Manager** (`http://<pi-ip>:81`, first-run asks you to create the
   admin). **Hosts → Proxy Hosts → Add Proxy Host** for each:

   | Domain | Forward to | Port |
   |---|---|---|
   | `yourjelly.duckdns.org` | `http` · `<pi-ip>` | `8096` |
   | `yourrequests.duckdns.org` | `http` · `172.17.0.1` | `5055` |
   | `yourkavita.duckdns.org` | `http` · `<pi-ip>` | `5000` |

   On each: **Block Common Exploits** and **Websockets Support** on; **SSL** tab
   → **Request a new SSL Certificate**, **Force SSL** and **HTTP/2** on.

4. The `lan-only-ports` unit (phase 11) firewalls every automation port to the
   LAN, every 5 minutes, so a container restart can't quietly expose them.

> **Checkpoint.** From a phone **on mobile data**, `https://yourjelly.duckdns.org`
> loads with a valid certificate, and `http://<your-public-ip>:7878` does not.

### Phase 15: Final check

```bash
cd ~/raspberry-pi-media-stack
docker ps --format 'table {{.Names}}\t{{.Status}}'      # everything Up / healthy
python3 scripts/audit-filters.py                         # PASS
systemctl list-timers 'media-stack-*' --no-pager         # all scheduled
sudo scripts/check-port-forward.sh && tail -3 logs/port-forward-guard.log
```

Then request one movie, one TV episode and one anime episode in Seerr and
follow each one through to Jellyfin.

---

## Configuration

Copy `.env.example` to `.env`. The `.env` file is gitignored.

| Variable | Description | Example |
|---|---|---|
| `PUID` | User ID the containers write files as. Use the native Jellyfin user's: `id -u jellyfin`. | `111` |
| `PGID` | Group ID the containers write files as: `id -g jellyfin`. | `123` |
| `TZ` | Timezone for all containers. | `America/Los_Angeles` |
| `WIREGUARD_PRIVATE_KEY` | WireGuard private key from your VPN provider. | *(your key)* |
| `KAVITA_API_KEY` | Kavita API key, used by the comic tooling. | *(from Kavita's settings)* |
| `LAN_ONLY_EXTRA_PORTS` | *(optional)* extra ports `lan-only-ports.sh` keeps LAN-only, e.g. from an override file. | `4568` |

Script overrides, all optional, read from the environment by
[`scripts/stack_env.py`](scripts/stack_env.py): `MEDIA_ROOT` (default
`/mnt/jellyfin`), `MEDIA_STACK_DIR` (default: the clone), `RADARR_PORT`,
`SONARR_PORT`, `PROWLARR_PORT`.

> `PUID` and `PGID` control file ownership inside LinuxServer containers. If
> downloaded media is inaccessible to Jellyfin, a mismatch here is the most likely
> cause. The original runs `112:122` with group-writable folders, for historical
> reasons (an OS reinstall moved Jellyfin's own uid); a new build should simply
> match Jellyfin's IDs.

---

## Literature Stack

A second automation layer for written and audio content, sharing the same Prowlarr
indexers and qBittorrent client.

**Shelfmark** *(port 8084)* handles automated ebook acquisition. It replaced
Readarr, which was retired upstream in 2025. Omnibus was evaluated and rejected
because no arm64 build exists.

**Mylar3** *(port 8090)* is the comics equivalent of Sonarr and Radarr. It tracks
series by issue and downloads through Prowlarr and qBittorrent. Comic matching is
substantially harder than film or TV matching: multiple series share a title across
different years, and packs are frequently mislabelled with the wrong issue range.
`RUNBOOK-books-comics.md` documents the specific failures and the alternate-search
configuration that works around them. Setup is
[Phase 13](#phase-13-books-comics-and-manga-optional) of the install.

**Kavita** *(port 5000)* serves ebooks, comics, manga and magazines, and supports
OPDS so e-reader apps can browse and sync. Manages its own file permissions.

**Audiobookshelf** *(port 13378)* serves audiobooks and podcasts with first-party
mobile apps. Manages its own file permissions and does not use `PUID`/`PGID`.

---

## Notable Bugs and Fixes

Four findings that were only visible in output, not in the configuration. Each is
recorded with the measurement that revealed it.

### A two-character rule that rejected 80% of all releases

A release profile ignored the term `TS` to block cam rips. The application matches
plain ignored terms as **case-insensitive substrings**, not words, and one series
had those two letters sitting mid-word in its title. Every release for it was
rejected by the cam filter.

```
before:  189 releases returned,  0 acceptable
         151 rejected: "Contains these ignored terms: TS"
after:   210 releases returned, 66 acceptable
```

`HDTS` and `TELESYNC` already covered real cam rips, so the bare term contributed
nothing but collateral damage. Fixed by converting to a word-bounded regex,
`/\bTS\b/`. `CAM` had the same exposure against "camera" and "camp".

**Lesson:** short blocklist terms in a substring matcher fail silently. Nothing logs
"this rule is too broad"; searches simply return nothing and look like
unavailability.

### A regex too narrow to see the problem

The codec filters matched `H.265` and `H265` but **not `H 265`**, and `VC-1` but not
`VC 1`. Space-separated codec names are a common release convention, so those files
bypassed every codec filter in both applications. That is how a VC-1 file ended up
in a library that bans VC-1: a 39 GB file that transcoded on every browser play.

Fixed with a separator class, `h[\s._-]?265`, verified to still pass `H 264` and not
false-match the film "Vice". Twelve previously invisible releases were rejected
immediately afterwards.

**Lesson:** the exact inverse of the bug above. One rule was too broad and blocked
everything; this one was too narrow and blocked nothing. Both failed silently.
`audit-filters.py` now asserts these patterns against real release titles.

### A service installed, connected, and completely inert

Bazarr was running, linked to both automation apps, with a provider configured and
an English language profile already defined. Its own database:

```
table_movies   326 rows,  1 with a language profile
table_shows     39 rows,  0 with a language profile
```

A language profile must be **assigned per item**. Enabling a default only affects
newly added items, so nothing was ever eligible for a subtitle search. The component
was healthy and idle.

Worse: a filter rule rejecting releases for "no English subtitles" had been quietly
compensating for it, and had blocked at least six otherwise good films. The rule
looked sensible in isolation and was masking a broken dependency.

**Lesson:** a rule that compensates for a broken component hides the breakage.

### A measurement generalised into a rule

A transcode speed of **0.249x** real time, measured once on a 4K file with subtitle
burn-in, became the working rule "the Pi cannot transcode". That premise justified
replacing a batch of 1080p HEVC files at a cost of 30.8 GB.

It was wrong. Transcode speed scales with **source resolution**:

```
2160p HEVC   0.19 to 0.34x    unplayable
1080p HEVC   1.43 to 1.51x    comfortable
```

The 0.249x figure was specific to 4K plus burn-in and never generalised. The
replacements were not harmful, but they were not needed.

**Lesson:** a number measured once, in one configuration, is not a rule. This only
surfaced because playback test results contradicted the model; it would otherwise
have stood indefinitely, because it produced plausible-looking work.

---

## Known Limitations

**Infrastructure**

- **Single node.** No redundancy. The Pi is the whole system.
- **No RAID.** One drive failure loses the library.
- **No off-site backup.** Config is backed up to the same physical drive as the media.
- **No alerting.** Timers write logs; nothing notifies on failure.
- **Jellyfin is not in compose.** A rebuild needs the separate native install path.
- **Seven images float on `:latest`**, so a rebuild is not version-reproducible.
- **Gluetun is pinned behind upstream** to avoid a routing regression.

**Library**

- **67 HEVC files** transcode for browser viewers. 51 are 4K, which is the case
  this hardware cannot handle. They direct play in native apps, so this only
  affects browser users.
- **11 remuxes above the bitrate ceiling**, four kept deliberately for quality.
  They direct play but may buffer for remote viewers.
- **Three films the indexers cannot match by title**, returning unrelated results.
  Their searches fail through no fault of the filters.
- **Anime arrives as HEVC** because dual-audio releases predominantly are. Accepted
  deliberately: it transcodes at 1.4x and the alternative is losing the English dub.
- **Some anime season numbering does not match the metadata source**, which needs
  external scene mappings that do not exist for every series.

**Tooling**

- **No Recyclarr or TRaSH Guides integration.** All 22 custom formats are
  hand-built. `audit-filters.py` makes the policy reproducible, but the scoring is
  not derived from a reference set.

---

## Roadmap

- [ ] Alerting on timer failure, so a silent breakage surfaces (`OnFailure=`)
- [ ] Generation-based backups with `--link-dest` rather than a single snapshot
- [ ] Off-site backup target
- [ ] Pin the remaining seven `:latest` images
- [ ] Evaluate Recyclarr to make the filter policy portable
- [ ] Security pass: file permissions on config, credential rotation, SSH hardening, unattended-upgrades
- [ ] Migrate Jellyfin into Docker if hardware decode passthrough becomes reliable on arm64
- [ ] RAID or ZFS for redundancy
- [ ] Add Immich for photos

---

## Background and Lessons

My background is in **Product Design**, with experience in HTML, CSS, Python, C++
and Java. Before this project I had no hands-on experience with systems
administration, Docker networking or infrastructure. Port conflicts, VPN routing,
bind mount mismatches and container dependency chains were all worked through by
research and trial and error.

**Infrastructure is about interactions, not components.** Individual services are
easy to run. Making them agree on paths, permissions and network namespaces
requires holding the whole system in mind at once.

**Follow the file across every boundary.** The most frustrating early failure was
downloads completing but imports failing silently. qBittorrent wrote to
`/data/downloads/file.mkv` while Sonarr looked for `/downloads/file.mkv`.
Standardising every container on `/mnt/jellyfin → /data` fixed it. Trace the path
through each container before assuming the code is wrong.

**Security has to be chosen.** The kill switch via a shared network namespace was a
deliberate decision, not a default. Docker's defaults are permissive; restriction is
opt-in.

**Rules belong in the system, not in a script.** Selection rules first lived in an
ad hoc script, which meant they only applied when that script ran. The applications'
own automation used none of them, and kept grabbing files the script would have
rejected. Moving every rule into the *arr configuration, then writing an audit to
assert it, is what made the policy real.

**Measure, then re-measure.** The single most expensive mistake here was trusting
one measurement as a general rule. It produced work that looked correct and was
unnecessary. The fix was not a better tool; it was testing a claim that had gone
unquestioned.

---

## Acknowledgments

Built on the open source selfhosted ecosystem. Thanks to the LinuxServer.io team,
the \*arr maintainers, the Gluetun project, Bazarr, Kavita, Mylar3, Shelfmark,
Audiobookshelf, and the communities at [r/selfhosted](https://reddit.com/r/selfhosted)
and [r/homelab](https://reddit.com/r/homelab).

---

## License

MIT License. Free to use, adapt and share for personal and educational purposes.
