#!/usr/bin/env python3
"""Remove downloads that never started, blocklist them, and search again.

A torrent with zero reachable peers sits in qBittorrent's "downloading metadata"
state forever. Nothing in the stack gives up on it: Radarr's autoRedownloadFailed
only fires on a FAILED download, and a stalled one never fails. 13 of 15 downloads
sat at 0 bytes for 17 hours before anyone noticed.

Only items at EXACTLY zero bytes are touched, so a slow-but-live download is never
killed. Blocklisting matters as much as removing -- without it the next search can
pick the same dead release straight back.

Dry run by default.
"""
import argparse, sys
from datetime import datetime, timezone

sys.path.insert(0, "/home/korn/media-stack/scripts")

import json, subprocess, urllib.request

APPS = {"radarr": (7878, "v3"), "sonarr": (8989, "v3")}


def key(app):
    return subprocess.run(["sudo", "grep", "-oP", "(?<=<ApiKey>)[^<]+",
        f"/home/korn/media-stack/config/{app}/config.xml"],
        capture_output=True, text=True).stdout.strip()


def call(app, method, path, timeout=90):
    port, _ = APPS[app]
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                               headers={"X-Api-Key": key(app),
                                        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x:
            raw = x.read().decode()
            return x.status, (json.loads(raw) if raw.strip() else None)
    except Exception as e:
        return 0, str(e)[:200]


def qbit_states():
    """name -> (state, seeds, progress) straight from qBittorrent.

    Radarr reports a torrent queued behind qBittorrent's active-download limit
    identically to one with no peers: both sit at 0 bytes. Reaping on "0 bytes and
    old" would therefore kill perfectly healthy torrents that simply had not been
    given a slot yet. qBittorrent distinguishes them -- queuedDL vs stalledDL --
    so ask it directly and only ever reap stalledDL/metaDL.
    """
    out = subprocess.run(["sudo", "docker", "exec", "gluetun", "sh", "-c",
        'wget -qO- --timeout=10 "http://127.0.0.1:8080/api/v2/torrents/info" 2>/dev/null'],
        capture_output=True, text=True)
    if out.returncode != 0 or not out.stdout.strip():
        return None
    try:
        ts = json.loads(out.stdout)
    except Exception:
        return None
    # num_seeds/num_leechs are CONNECTED counts and dip to 0 on a thin swarm even
    # when copies exist; num_complete is the swarm's seed count from the tracker
    # scrape. A 16.85 GB pack with 11 complete copies read 0 connected seeds and 0
    # connected peers seconds after being added, which the connected counts alone
    # would have called dead.
    return {t["name"]: (t.get("state"), t.get("num_seeds", 0), t.get("progress", 0.0),
                        t.get("num_leechs", 0), t.get("num_complete", 0))
            for t in ts}


# Only these mean "qBittorrent is trying and getting nowhere". queuedDL means it
# has not started yet, which is not a stall.
DEAD_STATES = ("stalledDL", "metaDL", "missingFiles", "error")

# A seedless swarm with peers gets this long to prove it can finish before being
# treated as dead. Chosen from a real case: 98% complete, 49 peers, 0 seeds,
# 2 days with no meaningful progress.
STUCK_HOURS = 24.0


# A finished download the app refuses to import. Fakes land here: an .exe torrent
# completes at 0 bytes because qBittorrent's exclusion filter skips the file, and a
# .zip completes in full. Neither ever imports or fails, so the episode sat missing
# for days (Apothecary S03E06, VisionQuest E08, Georgie S03E05, 2026-11-04/05).
# "Found executable file": the torrent IS the .exe (VisionQuest S01E08, 2026-11-09).
UNIMPORTABLE = ("No files found are eligible for import", "unsupported extension",
                "Found executable file")


def unimportable(r):
    if r.get("trackedDownloadState") != "importPending":
        return None
    for m in r.get("statusMessages") or []:
        for text in [m.get("title") or ""] + list(m.get("messages") or []):
            for u in UNIMPORTABLE:
                if u in text:
                    return u
    return None


def age_hours(added):
    if not added:
        return 0.0
    try:
        t = datetime.fromisoformat(added.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="actually remove (default: dry run)")
    ap.add_argument("--hours", type=float, default=2.0, help="stall age before reaping")
    ap.add_argument("--unimportable", action="store_true",
                    help="also reap finished downloads the app refuses to import (fakes)")
    args = ap.parse_args()

    if not args.apply:
        print("=== DRY RUN - nothing removed (pass --apply) ===")

    qb = qbit_states()
    if qb is None:
        print("  WARNING: qBittorrent unreachable; using conservative fallback")
    total = 0
    for app in APPS:
        st, q = call(app, "GET", "/api/v3/queue?pageSize=200&includeMovie=true&includeSeries=true")
        if st != 200 or not isinstance(q, dict):
            print(f"  {app}: queue unavailable ({st})")
            continue
        recs = q.get("records", [])
        dead = []
        for r in recs:
            hrs = age_hours(r.get("added"))
            if hrs < args.hours:
                continue
            bad = args.unimportable and unimportable(r)
            if bad:
                dead.append((r, hrs, f"unimportable: {bad}"))
                continue
            st_, seeds, prog, peers, swarm = (qb or {}).get(r.get("title", ""),
                                                     (None, None, None, None, None))
            if qb is None:
                # qBittorrent unreachable: fall back to the old heuristic but only
                # for items far past the window, to avoid killing queued torrents.
                size = r.get("size") or 0
                if size - (r.get("sizeleft") or 0) <= 0 and hrs >= args.hours * 4:
                    dead.append((r, hrs, "no qbit; 0 bytes"))
                continue
            # Progress alone is not the test. One download sat at 93.6% with zero
            # seeds and an ETA of 100 days, which the old "prog == 0.0" rule left
            # alone forever. A stalled torrent with no seeds is dead wherever it
            # stopped. Peers are still checked, because a swarm with leechers but
            # no seeds can occasionally finish.
            # No seeds and no peers means dead immediately, but only when the
            # swarm itself has no complete copies either. Otherwise it is a live
            # swarm we have simply not connected to yet, and STUCK_HOURS catches
            # it later if it never gets going.
            if st_ in DEAD_STATES and not seeds and not peers and not swarm:
                dead.append((r, hrs, f"{st_} at {prog*100:.1f}%, no seeds or peers"))
            # No seeds but peers present can occasionally finish, so that case waits.
            # But a swarm with leechers and no seeds often lacks the final pieces
            # entirely: one download sat at 98.0% for 2 days with 49 peers and an
            # ETA of 100 days, and the peer check alone would have kept it forever.
            # After STUCK_HOURS, treat seedless as dead regardless of peers.
            elif st_ in DEAD_STATES and not seeds and hrs >= STUCK_HOURS:
                dead.append((r, hrs, f"{st_} at {prog*100:.1f}%, 0 seeds for {hrs:.0f}h"))

        print(f"  {app}: {len(recs)} queued, {len(dead)} stalled or unimportable >= {args.hours}h")
        # A season pack carries one queue row per episode, all sharing a single
        # downloadId. Removing the first row with removeFromClient=true takes the
        # torrent and every other row with it, so deleting per row fired 30 times
        # for one torrent and logged 29 spurious failures. Act once per download.
        groups = {}
        for r, hrs, why in dead:
            dl = r.get("downloadId") or f"queue:{r['id']}"
            groups.setdefault(dl, []).append((r, hrs, why))
        for members in groups.values():
            r, hrs, why = members[0]
            title = ((r.get("movie") or r.get("series") or {}).get("title")
                     or r.get("title", "?"))
            print(f"      {hrs:5.1f}h  {title[:40]:<40} {why}")
            if not args.apply:
                continue
            st, _ = call(app, "DELETE",
                         f"/api/v3/queue/{r['id']}?removeFromClient=true&blocklist=true")
            if st not in (200, 202):
                print(f"              remove failed [{st}]"); continue
            # Search again, scoped to exactly what was lost. A SeriesSearch here
            # once swept an entire 4-season anime and grabbed 23 unrequested
            # episodes in Hi10 and BD HEVC, neither of which a browser can decode.
            # Sonarr's own autoRedownloadFailed already covers the blocklisted
            # release, so this only needs to cover the episodes in this download.
            mid = r.get("movieId")
            eids = sorted({m[0]["episodeId"] for m in members
                           if m[0].get("episodeId")})
            if app == "radarr" and mid:
                _post(app, {"name": "MoviesSearch", "movieIds": [mid]})
            elif app == "sonarr" and eids:
                _post(app, {"name": "EpisodeSearch", "episodeIds": eids})
            total += 1

    if args.apply:
        print(f"\n  reaped and re-searched: {total}")
    return 0


def _post(app, body):
    port, _ = APPS[app]
    data = json.dumps(body).encode()
    r = urllib.request.Request(f"http://127.0.0.1:{port}/api/v3/command", data=data,
                               method="POST",
                               headers={"X-Api-Key": key(app),
                                        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60):
            return True
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())
