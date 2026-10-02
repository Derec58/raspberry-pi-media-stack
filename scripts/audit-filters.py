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

# HDR at -10000 sits below minFormatScore (-1000), so it is an effective ban:
# tone-mapping HDR->SDR is the most expensive transcode of all.
SCORES = {
    "radarr": {"Mobile 1080p": {
        "AV1": -500, "Hi10P": -500, "HEVC-x265": -300, "HDR-or-DV": -10000,
        "Lossless-Audio": -100, "Opus Audio": -50, "Multi-Subs": 100,
        "Text-Subs-Likely": 150, "English Audio": 300, "Chinese Audio": 400,
        "Dual Audio": 500, "3D-or-SBS": -10000, "Hardcoded-Subs": -10000, "Upscaled": -10000, "Multi-File-Bundle": -10000, "Foreign-Dub-Only": -10000, "Cam-Laundered": -10000, "Sample": -10000, "HEVC-10bit": -150, "Audio-Description": -10000, "Non-Latin-Title": -10000, "VC1": -10000}},
    "sonarr": {n: {
        "AV1": -500, "Hi10P": -500, "HEVC-x265": -300, "HDR-or-DV": -10000,
        "Lossless-Audio": -100, "Opus Audio": -50, "Multi-Subs": 100,
        "Text-Subs-Likely": 150, "English Audio": 300, "Chinese Audio": 400,
        "Dual Audio": 500, "3D-or-SBS": -10000, "Hardcoded-Subs": -10000, "Upscaled": -10000, "Multi-File-Bundle": -10000, "Foreign-Dub-Only": -10000, "Cam-Laundered": -10000, "Sample": -10000, "HEVC-10bit": -150, "Audio-Description": -10000, "Non-Latin-Title": -10000, "VC1": -10000} for n in ("Anime 1080p", "TV 1080p")},
}

# Remux anywhere is how a 35 Mbps file gets back in; 2160p cannot play at all.
BANNED = {"Any": {"Remux-1080p", "Remux-2160p", "Bluray-2160p", "BR-DISK",
                  "HDTV-2160p", "WEBDL-2160p", "WEBRip-2160p"},
          "HD-1080p": {"Remux-1080p"},
          "HD - 720p/1080p": {"Remux-1080p"},
          "Mobile 1080p": {"Remux-1080p", "Remux-2160p", "Bluray-2160p"}}

MEDIA = {"importExtraFiles": True, "extraFileExtensions": "srt,ass,ssa",
         "recycleBin": "/data/.recyclebin"}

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
            check(got.get(fmt) == sc, f"{app} {pname} / {fmt}", got.get(fmt), sc)
        check(p.get("minFormatScore") == -1000,
              f"{app} {pname} / minFormatScore", p.get("minFormatScore"), -1000)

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

print("\n=== quality ordering (WEBDL above Bluray) ===")
# BluRay rips carry PGS bitmap subs off the disc; WEB-DL carries text. On a box
# that cannot burn in subtitles without stalling, text beats marginal bitrate.
for app, profs in (("radarr", ["Mobile 1080p"]), ("sonarr", ["Anime 1080p", "TV 1080p"])):
    for p in get(app, "/api/v3/qualityprofile"):
        if p["name"] not in profs:
            continue
        order = []

        def flat(items):
            for i in items:
                q = i.get("quality")
                order.append(q["name"] if q else i.get("name", ""))
                if not q:
                    flat(i.get("items", []))
        flat(p["items"])
        try:
            web = order.index("WEB 1080p")
            bd = order.index("Bluray-1080p")
        except ValueError:
            check(False, f"{app} {p['name']} ordering", "quality missing", "present"); continue
        check(web > bd, f"{app} {p['name']} WEBDL above Bluray",
              "Bluray higher" if web < bd else None, "WEBDL higher")
        check(p.get("cutoff") == 1002, f"{app} {p['name']} cutoff=WEB 1080p", p.get("cutoff"), 1002)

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
for app in APPS:
    for i in get(app, "/api/v3/indexer"):
        v = next((f.get("value") for f in i.get("fields", []) if f["name"] == "minimumSeeders"), None)
        check(isinstance(v, int) and v >= 10, f"{app} {i['name'][:26]} minimumSeeders", v, ">= 10")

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
