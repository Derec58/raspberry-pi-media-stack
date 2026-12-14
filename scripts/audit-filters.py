#!/usr/bin/env python3
"""Audit Radarr/Sonarr filter settings against the agreed policy. Read-only.

Exits 0 when the live config matches, 1 on drift. Run by hand or from
media-stack-extract-subs.timer's sibling; it changes nothing.

WHY THESE VALUES: the Pi 5 has no video encoder (/dev/video19 is rpi-hevc-dec,
decode only), so any Jellyfin transcode is software libx264 -- measured 0.249x
real time, 0.111x with subtitle burn-in. A transcode is not "slow", it is
unplayable. Every rule below exists to keep files direct-playing.
"""
import json, subprocess, sys, urllib.request, urllib.error

APPS = {"radarr": 7878, "sonarr": 8989}


def key(app):
    return subprocess.run(
        ["sudo", "grep", "-oP", "(?<=<ApiKey>)[^<]+",
         f"/home/korn/media-stack/config/{app}/config.xml"],
        capture_output=True, text=True).stdout.strip()


def get(app, path):
    r = urllib.request.Request(f"http://127.0.0.1:{APPS[app]}{path}",
                               headers={"X-Api-Key": key(app)})
    with urllib.request.urlopen(r, timeout=60) as x:
        return json.loads(x.read().decode())


# ---- expected state -------------------------------------------------------
# (min, preferred, max) in MB/min. A 2h film is x120: 110 -> 13.0 GB / 14.7 Mbps.
SIZES = {
    "radarr": {"Bluray-1080p": (20, 95, 110),
               "WEBDL-1080p":  (20, 95, 100),
               "WEBRip-1080p": (20, 95, 100)},
    "sonarr": {"Bluray-1080p":  (4, 95, 110),
               "WEBDL-1080p":   (4, 95, 110),
               "WEBRip-1080p":  (4, 95, 110),
               "HDTV-1080p":    (4, 95, 110)},
}

# Scores come from filter_policy.py (policy v2, promoted 2026-11-08), so the audit
# and the apply script can never disagree. HDR and other hard rejects sit at -10000,
# below minFormatScore (-5000), so they are an effective ban.
sys.path.insert(0, "/home/korn/media-stack/scripts")
from filter_policy import (V2_SCORES, V2_MIN_FORMAT_SCORE, V2_CUTOFF_FORMAT_SCORE,  # noqa: E402
                           FOREIGN_SCORES, FOREIGN_CUTOFF_FORMAT_SCORE, FOREIGN_TAG,
                           scores_for)
# Foreign 1080p: non-English originals, dual-audio cutoff so the dub is added later.
PROFILES = {"radarr": ("Mobile 1080p", "Foreign 1080p"),
            "sonarr": ("Anime 1080p", "TV 1080p", "Foreign 1080p")}
SCORES = {app: {n: scores_for(n) for n in names}
          for app, names in PROFILES.items()}

# Remux anywhere is how a 35 Mbps file gets back in; 2160p cannot play at all.
BANNED = {"Any": {"Remux-1080p", "Remux-2160p", "Bluray-2160p", "BR-DISK",
                  "HDTV-2160p", "WEBDL-2160p", "WEBRip-2160p"},
          "HD-1080p": {"Remux-1080p"},
          "HD - 720p/1080p": {"Remux-1080p"},
          "Mobile 1080p": {"Remux-1080p", "Remux-2160p", "Bluray-2160p"}}

# importExtraFiles is OFF since 2026-11-01: Bazarr is the only subtitle downloader.
# Torrent-bundled .srt files collided with Bazarr's (".2.en.srt") and stacked.
MEDIA = {"importExtraFiles": False, "recycleBin": "/data/.recyclebin"}

fails = []


def check(cond, label, got=None, want=None):
    if cond:
        print(f"  ok    {label}")
    else:
        print(f"  DRIFT {label}: got {got!r}, want {want!r}")
        fails.append(label)


print("=== quality definition size ceilings ===")
for app, want in SIZES.items():
    for q in get(app, "/api/v3/qualitydefinition"):
        n = q["quality"]["name"]
        if n not in want:
            continue
        got = (q.get("minSize"), q.get("preferredSize"), q.get("maxSize"))
        check(got == want[n], f"{app} {n}", got, want[n])

print("\n=== custom format scores ===")
for app, profs in SCORES.items():
    live = {p["name"]: p for p in get(app, "/api/v3/qualityprofile")}
    for pname, want in profs.items():
        p = live.get(pname)
        if not p:
            check(False, f"{app} profile {pname}", "missing", "present"); continue
        got = {f["name"]: f["score"] for f in p.get("formatItems", [])}
        for fmt, sc in want.items():
            # a retired format (score 0) may simply not exist in this app
            have = got.get(fmt, 0 if sc == 0 else None)
            check(have == sc, f"{app} {pname} / {fmt}", have, sc)
        check(p.get("minFormatScore") == V2_MIN_FORMAT_SCORE,
              f"{app} {pname} / minFormatScore", p.get("minFormatScore"), V2_MIN_FORMAT_SCORE)
        cut = FOREIGN_CUTOFF_FORMAT_SCORE if pname == "Foreign 1080p" else V2_CUTOFF_FORMAT_SCORE
        check(p.get("cutoffFormatScore") == cut,
              f"{app} {pname} / cutoffFormatScore", p.get("cutoffFormatScore"), cut)

print("\n=== banned qualities ===")
for p in get("radarr", "/api/v3/qualityprofile"):
    want = BANNED.get(p["name"])
    if not want:
        continue
    allowed = set()

    def walk(items):
        for i in items:
            q = i.get("quality")
            if q:
                if i["allowed"]:
                    allowed.add(q["name"])
            else:
                walk(i.get("items", []))
    walk(p["items"])
    bad = sorted(want & allowed)
    check(not bad, f"radarr {p['name']} bans remux/4K", bad or None, "none allowed")

print("\n=== one HD quality group (WEB + Bluray, 720p + 1080p) ===")
# Ranked separately, quality outranked every custom format: BD<->WEB churn on DAIMA,
# and a 1080p English dub beat a 720p original. Grouped, they tie on quality and the
# format score (language/subs first, Res-720p -300 after) decides.
# HDTV is inside too: below the group, any 1080p "upgraded" it regardless of score.
HD = {"WEBDL-720p", "WEBRip-720p", "Bluray-720p", "WEBDL-1080p", "WEBRip-1080p", "Bluray-1080p",
      "HDTV-720p", "HDTV-1080p"}
for app, names in PROFILES.items():
    for p in get(app, "/api/v3/qualityprofile"):
        if p["name"] not in names:
            continue
        grp = next((i for i in p["items"] if i.get("name") == "HD"), None)
        got = {q["quality"]["name"] for q in (grp or {}).get("items", []) if q.get("allowed")}
        check(grp is not None and HD <= got, f"{app} {p['name']} HD group",
              sorted(HD - got) or None, "720p/1080p WEB+Bluray+HDTV")
        check(p.get("cutoff") == (grp or {}).get("id"), f"{app} {p['name']} cutoff=HD",
              p.get("cutoff"), (grp or {}).get("id"))

print("\n=== codec regexes must match space-separated names ===")
# The patterns originally allowed only a dot or nothing between the letter and the
# number, so "H 265" and "VC 1" bypassed every codec filter. That is how a VC-1
# file entered the library. These titles must all be matched.
import re as _re
CODEC_TESTS = [("HEVC-x265",  "Movie 2010 1080p WEB-DL DDP5 1 H 265-FLUX", True),
               ("HEVC-x265",  "Movie 2010 1080p WEB-DL DDP5 1 H 264-GRP", False),
               ("VC1",        "Movie 2010 1080p BluRay VC 1 TrueHD",       True),
               ("VC1",        "Vice 2018 1080p BluRay x264",               False),
               ("HEVC-10bit", "Movie 1080p x265 10 bit",                   True)]
for app in APPS:
    byname = {c["name"]: c for c in get(app, "/api/v3/customformat")}
    for fmt, title, want in CODEC_TESTS:
        c = byname.get(fmt)
        if not c:
            check(False, f"{app} {fmt} exists", "missing", "present"); continue
        rx = next((f["value"] for sp in c["specifications"]
                   for f in sp["fields"] if f["name"] == "value"), "")
        hit = bool(_re.search(rx, title))
        check(hit == want, f"{app} {fmt} vs {title[:26]!r}",
              "matched" if hit else "no match", "match" if want else "no match")

print("\n=== Sonarr ignored terms must be word-bounded ===")
# A bare "TS" is a case-insensitive SUBSTRING in Sonarr, so it matched "Jujutsu"
# (J-u-j-u-TS-u) and rejected 151 of 189 releases for one episode. HDTS and
# TELESYNC already cover real cam rips. Anything this short must be a /\bregex\b/.
SHORT_RISKY = ("TS", "CAM", "HC", "AD", "DV")
for rp in get("sonarr", "/api/v3/releaseprofile"):
    for term in (rp.get("ignored") or []):
        bare = term.upper()
        risky = bare in SHORT_RISKY
        check(not risky, f"sonarr ignored term {term!r} is word-bounded",
              "bare substring" if risky else None, "/\\bTERM\\b/ regex form")

print("\n=== 1080p bitrate ceilings stay under 15 Mbps ===")
for app in APPS:
    for q in get(app, "/api/v3/qualitydefinition"):
        n = q["quality"]["name"]
        if "1080p" not in n:
            continue
        mx = q.get("maxSize")
        mbps = (mx * 8 / 60) if mx else None
        check(mbps is not None and mbps <= 15.0, f"{app} {n} bitrate cap",
              f"{mbps:.1f} Mbps" if mbps else "UNCAPPED", "<= 15 Mbps")

print("\n=== indexer seeder floor ===")
# minimumSeeders defaulted to 1 on all 16 indexers, so RSS and Seerr requests --
# not just my scripts -- kept grabbing dead swarms that never started downloading.
# 10 then over-corrected: titles whose only releases had 4-9 seeders never
# downloaded at all. 3 rules out dead swarms; within a score tier the apps' log10
# seeder buckets pick the healthiest one, provided indexer priorities are equal
# (priority is compared BEFORE seeders).
for app in APPS:
    for i in get(app, "/api/v3/indexer"):
        v = next((f.get("value") for f in i.get("fields", []) if f["name"] == "minimumSeeders"), None)
        check(v == 3, f"{app} {i['name'][:26]} minimumSeeders", v, 3)
        check(i.get("priority") == 25, f"{app} {i['name'][:26]} priority", i.get("priority"), 25)

print("\n=== anime-only indexers scoped by tag ===")
# Untagged, Nyaa served .exe fakes named like western scene releases for Avatar
# and VisionQuest. Tagged, they only search anime series / JP-CN-KR-original films.
ANIME_ONLY = ("Nyaa.si", "Tokyo Toshokan", "SubsPlease", "Anime Tosho", "Bangumi Moe")
for app in APPS:
    for i in get(app, "/api/v3/indexer"):
        if i["name"].replace(" (Prowlarr)", "") in ANIME_ONLY:
            check(bool(i.get("tags")), f"{app} {i['name'][:26]} tag-scoped", i.get("tags"), "non-empty")

print("\n=== qBittorrent skips executables and archives ===")
# The executable filter stopped .exe fakes at 0 bytes, but a .zip holding a 1.3 GB
# 2.exe downloaded in full (Apothecary S03E06 via Knaben, 2026-11-04). There is no
# unpacker in the stack, so an archive can never import anyway.
# Ask qBit itself: the Web API returns the list one pattern per line. Setting it
# comma-separated (2026-11-08) stored ONE pattern "*.exe, *.bat, ..." that matched
# nothing, and a 980 MB VisionQuest .exe downloaded in full the next day.
qb = json.loads(subprocess.run(["docker", "exec", "gluetun", "wget", "-qO-",
                                "http://127.0.0.1:8080/api/v2/app/preferences"],
                               capture_output=True, text=True).stdout or "{}")
globs = {g.strip().lower() for g in (qb.get("excluded_file_names") or "").split("\n")}
check(qb.get("excluded_file_names_enabled") is True, "qbit exclusion filter enabled")
for g in ("*.exe", "*.scr", "*.lnk", "*.zip", "*.rar", "*.7z", "*.iso"):
    check(g in globs, f"qbit excludes {g} (as its own pattern)", "missing", "present")

print("\n=== foreign originals on Foreign 1080p ===")
# The auto-tag marks every non-English original (Sonarr: non-anime only); the daily
# assign timer moves tagged items onto the profile. Drift here means it isn't running.
for app, ep in (("radarr", "movie"), ("sonarr", "series")):
    rule = next((r for r in get(app, "/api/v3/autotagging") if r["name"] == f"auto: {FOREIGN_TAG}"), None)
    check(rule is not None, f"{app} auto-tag rule auto: {FOREIGN_TAG}", None, "present")
    tag = next((t["id"] for t in get(app, "/api/v3/tag") if t["label"] == FOREIGN_TAG), None)
    fid = next((p["id"] for p in get(app, "/api/v3/qualityprofile") if p["name"] == "Foreign 1080p"), None)
    # Tagged films whose file already has original + English audio are finished and
    # sit on the standard profile, so only the reverse is checked here.
    stray = [i["title"] for i in get(app, f"/api/v3/{ep}") if tag not in i["tags"] and i["qualityProfileId"] == fid]
    check(not stray, f"{app} only foreign-tagged items on Foreign 1080p", stray[:5] or None, "none")

print("\n=== media management ===")
for app in APPS:
    c = get(app, "/api/v3/config/mediamanagement")
    for k, v in MEDIA.items():
        check(c.get(k) == v, f"{app} {k}", c.get(k), v)

print()
if fails:
    print(f"FAIL: {len(fails)} setting(s) drifted from policy")
    sys.exit(1)
print("PASS: all filter settings match policy")
