#!/usr/bin/env python3
"""Replay release titles through the live apps and score them under policy v2. Read-only.

Three reports:
  1. must-pass cases -- release sets where we know which one should win
  2. grab history    -- every title the apps actually grabbed, live score vs v2
  3. library impact  -- files that would drop below cutoff under v2 (= upgrade churn)

Matching uses GET /api/v3/parse, so it is the apps' own regex engine and title
parser deciding which custom formats apply, not a Python approximation. The v2
custom formats must exist (apply-filter-policy.py cfs --apply); they sit at score
0 in the live profiles, so creating them changed nothing.
"""
import argparse
import json
import sys
import urllib.parse
import urllib.request
from collections import Counter

sys.path.insert(0, "/home/korn/media-stack/scripts")
from filter_policy import V2_SCORES, V2_MIN_FORMAT_SCORE, FOREIGN_SCORES, v2_score  # noqa: E402

APPS = {"radarr": 7878, "sonarr": 8989}
_keys = {}


def key(app):
    if app not in _keys:
        with open(f"/home/korn/media-stack/config/{app}/config.xml") as f:
            _keys[app] = f.read().split("<ApiKey>")[1].split("</ApiKey>")[0]
    return _keys[app]


def get(app, path, **params):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    r = urllib.request.Request(f"http://127.0.0.1:{APPS[app]}{path}{q}",
                               headers={"X-Api-Key": key(app)})
    with urllib.request.urlopen(r, timeout=90) as x:
        return json.loads(x.read().decode())


def parse(app, title):
    d = get(app, "/api/v3/parse", title=title)
    names = [c["name"] for c in d.get("customFormats", [])]
    return names, d.get("customFormatScore", 0)


def tier(score):
    if score <= -10000 or score < V2_MIN_FORMAT_SCORE:
        return "REJECT"
    return score


# (app, label, titles, index of the title that must win)
CASES = [
    ("sonarr", "Beerus E04: raw posted first, subbed copies later", [
        "[ToonsHub] Dragon Ball Super Beerus S01E04 1080p AMZN WEB-DL DDP2.0 H.264",
        "[ToonsHub] Dragon Ball Super Beerus S01E04 1080p iQ WEB-DL AAC2.0 H.264 (Multi-Subs)",
        "[ToonsHub] Dragon Ball Super Beerus S01E04 1080p CR WEB-DL AAC2.0 H.264 (Multi-Subs)",
        "Dragon Ball Super Beerus S01E04 1080p CR WEB-DL AAC2.0 H.264-VARYG (Dragon Ball Super: Beerus, Multi-Subs)",
    ], 1),
    ("sonarr", "Beerus E03: tagged Japanese Sub raw", [
        "[ToonsHub] Dragon Ball Super Beerus S01E03 1080p AMZN WEB-DL DDP2.0 H.264 (Japanese Sub)",
        "[ToonsHub] Dragon Ball Super Beerus S01E03 1080p CR WEB-DL AAC2.0 H.264 (Multi-Subs)",
    ], 1),
    ("sonarr", "Young Ladies E01: YouTube raw vs CR", [
        "[ToonsHub] Young Ladies Dont Play Fighting Games S01E01 1080p YT WEB-DL AAC2.0 H.264",
        "Young Ladies Dont Play Fighting Games S01E01 1080p CR WEB-DL AAC2.0 H.264-VARYG",
    ], 1),
    ("sonarr", "Airing anime: SubsPlease is not penalised", [
        "[SubsPlease] Dragon Ball Super Beerus - 04 (1080p) [ABCD1234].mkv",
        "[ToonsHub] Dragon Ball Super Beerus S01E04 1080p AMZN WEB-DL DDP2.0 H.264",
    ], 0),
    ("sonarr", "Western show: plain scene WEB-DL stays acceptable", [
        "Avatar Seven Havens S01E10 1080p WEB h264-GRACE",
    ], 0),
    ("radarr", "Ne Zha 2: dual > original+subs > original > dub-only; French dub rejected", [
        "Ne Zha 2 2025 1080p WEB-DL DUAL CHI ENG AAC H264-GRP",
        "Ne Zha 2 2025 1080p WEB-DL CHI ESub H264-GRP",
        "Ne Zha 2 2025 1080p WEB-DL H264-GRP",
        "Ne Zha 2 2025 1080p WEB-DL DUBBED H264-GRP",
        "Ne Zha 2 2025 TRUEFRENCH 1080p WEB-DL H264-GRP",
    ], 0),
    # Regressions found by the first replay: real library files, verified by ffprobe.
    ("sonarr", "Beerus E04 file name: JPN with no sub tag is a raw", [
        "Dragon.Ball.Super.Beerus.S01E04.1080p.AMZN.WEB-DL.JPN.DDP2.0.H.264-ToonsHub",
        "Dragon Ball Super Beerus S01E04 1080p CR WEB-DL AAC2.0 H.264-VARYG (Multi-Subs)",
    ], 1),
    ("sonarr", "Demon Slayer: JPN-ENG is dual audio, not a raw (file has jpn+eng audio)", [
        "Demon Slayer Kimetsu no Yaiba S03E01 JPN-ENG 1080p 10bit BluRay 2CH x265 HEVC-PSA",
        "Demon Slayer Kimetsu no Yaiba S03E01 1080p BluRay x264-GRP",
    ], 0),
    ("radarr", "COLORFUL STAGE: JPN + MSubs is subbed (file has eng subs)", [
        "COLORFUL.STAGE.The.Movie.A.Miku.Who.Cant.Sing.2025.1080p.AMZN.WEB-DL.JPN.DDP2.0.H.264.MSubs-ToonsHub",
        "COLORFUL STAGE The Movie A Miku Who Cant Sing 2025 1080p WEB H264-GRP",
    ], 0),
    ("radarr", "Super Hero: JP+EN+Hindi multi-audio pack is wanted, not a foreign dub", [
        "[ToonsHub] Dragon Ball Super: Super Hero (2022) (CR Multi-Audio 1080p x264 AAC) (Japanese, English, Hindi Dubs) [Multi-Subs]",
        "Dragon Ball Super Super Hero 2022 1080p WEB-DL H264-GRP",
    ], 0),
    ("radarr", "Monster House: English original + Hindi is fine; a Hindi-only dub is not", [
        "Monster House (2006) 1080p BDRip x264 Dual Audio AC3 English 5.1 Hindi 2.0 - MeGUiL",
        "Monster House 2006 HINDI 1080p BluRay x264-GRP",
    ], 0),
    # 720p and 1080p share a quality group in v2; resolution is the Res-720p score.
    ("radarr", "Pokémon 3: 720p original beats 1080p English dub", [
        "Gekijouban Poketto Monsutaa Kesshoutou no Teiou Entei 2000 720p BRRip x264-YTS",
        "Pokemon 3 The Movie 2000 DUBBED 1080p BluRay x264-GRP",
    ], 0),
    ("radarr", "Same language: 1080p beats 720p", [
        "Your Name 2016 1080p BluRay x264 Dual Audio-GRP",
        "Your Name 2016 720p BluRay x264 Dual Audio-GRP",
    ], 0),
    ("radarr", "Western film: streaming WEB-DL beats scene WEB, both acceptable", [
        "Weapons 2025 1080p AMZN WEB-DL DDP5 1 H 264-FLUX",
        "Weapons 2025 1080p WEB H264-GRP",
    ], 0),
    # Foreign 1080p profile (5th field): the dub outranks the codec, and a dual
    # pack must contain the ORIGINAL language, not English plus a third one.
    ("radarr", "Foreign: Mandarin+English HEVC 10-bit dual replaces Mandarin ESub x264", [
        "Ne.Zha.2019.1080p.BluRay.x265.10bit.Dual.Audio.Mandarin.English",
        "Ne.Zha.2019.1080p.BluRay.x264.Mandarin.ESub",
    ], 0, FOREIGN_SCORES),
    ("radarr", "Foreign: DUAL ENG ITA (no Mandarin) loses to Mandarin ESub", [
        "Ne Zha 2019 1080p BluRay DUAL ENG ITA x264",
        "Ne.Zha.2019.1080p.BluRay.x264.Mandarin.ESub",
    ], 1, FOREIGN_SCORES),
    ("radarr", "Foreign: French-scene MULTI (no English named) loses to original + English subs", [
        "The Secret Agent 2025 MULTI 1080p WEB H264-LOST",
        "The Secret Agent 2025 1080p WEB-DL x264 ESub",
    ], 1, FOREIGN_SCORES),
    ("radarr", "Foreign: DuaL-TURKO (Turkish pair) loses to original + English subs", [
        "Perfect Days 2023 1080p BluRay x264 DuaL-TURKO",
        "Perfect Days 2023 1080p BluRay x264 ESub",
    ], 1, FOREIGN_SCORES),
    ("radarr", "Foreign: explicit DUAL ENG JPN keeps the dual bonus", [
        "Your Name 2016 1080p BluRay x264 DUAL ENG JPN",
        "Your Name 2016 1080p BluRay x264 ESub",
    ], 0, FOREIGN_SCORES),
    ("radarr", "Foreign: anime [Dual-Audio] and NF [Multi-Dub] keep the dual bonus", [
        "[ZigZag] Suzume no Tojimari (2022) [1080p NF WEB-DL E-AC3] [Multi-Dub] [Multi-Subs]",
        "Suzume 2022 1080p BluRay x264 ESub",
    ], 0, FOREIGN_SCORES),
    ("radarr", "Foreign: Birdboy bare DUAL beats SPANISH-only", [
        "Birdboy.The.Forgotten.Children.2015.1080p.BluRay.x264.DUAL",
        "Birdboy.The.Forgotten.Children.2015.SPANISH.1080p.BluRay.x264",
    ], 0, FOREIGN_SCORES),
    ("sonarr", "Chainsaw Man: GERMAN.Dubbed.DL (German + Japanese, no English) is rejected", [
        "Chainsaw.Man.2022.S01.GERMAN.Dubbed.DL.1080p.BD.Opus.2.0.10bit.AV1-PHTMini",
        "[Anime Time] Chainsaw Man (Season 01) [BD] [1080p][HEVC 10bit x265][AAC][Dual Audio][Multi Sub]",
    ], 1),
    ("radarr", "Foreign: French film's FRE/ENG dual is kept; ITA/ENG is not", [
        "Little.Amelie.or.the.Character.of.Rain.2025.1080p.WEB-DL.DUAL.FRE.ENG.x264",
        "Little.Amelie.or.the.Character.of.Rain.2025.1080p.WEB-DL.DUAL.ITA.ENG.x264",
    ], 0, FOREIGN_SCORES),
]


def report_cases():
    print("=== 1. must-pass cases (quality assumed tied: WEB/Bluray are one group in v2) ===")
    bad = 0
    for app, label, titles, want, *rest in CASES:
        scores = rest[0] if rest else V2_SCORES
        rows = []
        for t in titles:
            names, live = parse(app, t)
            rows.append((t, names, live, v2_score(names, scores)))
        ok_rows = [r for r in rows if tier(r[3]) != "REJECT"]
        winner = max(ok_rows, key=lambda r: r[3])[0] if ok_rows else None
        passed = winner == titles[want]
        # the Ne Zha case also asserts the full order and the rejection
        if label.startswith("Ne Zha 2:"):
            v = [r[3] for r in rows]
            passed = passed and v[0] > v[1] > v[2] > v[3] and tier(v[4]) == "REJECT"
        bad += not passed
        print(f"\n  {'PASS' if passed else 'FAIL'}  {label}")
        for t, names, live, v2 in rows:
            mark = "->" if t == winner else "  "
            print(f"    {mark} live {live:>6}  v2 {str(tier(v2)):>6}  {t[:78]}")
            print(f"            {', '.join(n for n in names if scores.get(n)) or '-'}")
    return bad


def report_history(limit):
    print(f"\n=== 2. grab history (last {limit} grabs per app) ===")
    for app in APPS:
        recs = get(app, "/api/v3/history", pageSize=limit, sortKey="date",
                   sortDirection="descending", eventType=1)["records"]
        titles = list(dict.fromkeys(r["sourceTitle"] for r in recs))
        moves = Counter()
        flips = []
        for t in titles:
            names, live = parse(app, t)
            v2 = v2_score(names)
            before = "neg" if live < 0 else "pos" if live > 0 else "zero"
            after = ("REJECT" if tier(v2) == "REJECT" else
                     "neg" if v2 < 0 else "pos" if v2 > 0 else "zero")
            moves[(before, after)] += 1
            if before != after:
                flips.append((live, v2, t))
        print(f"\n  {app}: {len(titles)} distinct titles")
        for (b, a), n in sorted(moves.items()):
            print(f"    {b:>5} -> {a:<6} {n}")
        for live, v2, t in sorted(flips, key=lambda x: x[1])[:40]:
            print(f"      live {live:>6} v2 {str(tier(v2)):>6}  {t[:90]}")
        if len(flips) > 40:
            print(f"      ... and {len(flips) - 40} more")


def report_library():
    print("\n=== 3. library impact: files whose v2 score is below cutoff (0) ===")
    print("    These become upgrade candidates once v2 is live. Live score shown for contrast.")
    for app in APPS:
        below = []
        total = 0
        if app == "sonarr":
            for s in get(app, "/api/v3/series"):
                for f in get(app, "/api/v3/episodefile", seriesId=s["id"]):
                    total += 1
                    names = [c["name"] for c in f.get("customFormats", [])]
                    v2 = v2_score(names)
                    if v2 < 0:
                        below.append((v2, f.get("customFormatScore", 0),
                                      s["title"], f.get("sceneName") or f["relativePath"], names))
        else:
            for m in get(app, "/api/v3/movie"):
                if not m.get("hasFile"):
                    continue
                for f in get(app, "/api/v3/moviefile", movieId=m["id"]):
                    total += 1
                    names = [c["name"] for c in f.get("customFormats", [])]
                    v2 = v2_score(names)
                    if v2 < 0:
                        below.append((v2, f.get("customFormatScore", 0),
                                      m["title"], f.get("sceneName") or f["relativePath"], names))
        print(f"\n  {app}: {len(below)} of {total} files below cutoff under v2")
        by_show = Counter(b[2] for b in below)
        for show, n in by_show.most_common():
            ex = next(b for b in below if b[2] == show)
            why = ", ".join(n for n in ex[4] if V2_SCORES.get(n, 0) < 0)
            print(f"    {n:>4}  {show[:40]:<40} v2 {ex[0]:>6} (live {ex[1]:>5})  [{why}]")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", type=int, default=1000)
    ap.add_argument("--skip", nargs="*", default=[], choices=["cases", "history", "library"])
    a = ap.parse_args()
    bad = 0
    if "cases" not in a.skip:
        bad = report_cases()
    if "history" not in a.skip:
        report_history(a.history)
    if "library" not in a.skip:
        report_library()
    print(f"\n{'FAIL' if bad else 'PASS'}: {bad} must-pass case(s) failed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
