#!/usr/bin/env python3
"""Check recently imported files against what the release title promised.

Why this exists
---------------
Every filter in Sonarr/Radarr judges the release TITLE. Titles lie or say nothing:
Beerus E04 arrived as "[ToonsHub] ... AMZN WEB-DL DDP2.0 H.264" -- no sub tag, no
"Japanese Sub" tag -- scored 0, met cutoff, and was a Japanese-subs-only file. No
title rule can catch an unlabelled raw. Only the file can.

For each file imported in the last --hours (default 72), ffprobe it and its
sidecars and check:

  subs   an English TEXT subtitle exists (embedded SRT/ASS/mov_text, or .en.srt).
         Bitmap-only (PGS/VobSub) does not count: Jellyfin must burn it in, and
         the Pi has no video encoder.
  audio  the original-language audio track is present (Sonarr/Radarr
         originalLanguage). An English dub alone fails for a Japanese show.
  video  <= 1080p and not HDR. HEVC/AV1/10-bit are reported, not failed: the
         profiles already penalise them and 1080p HEVC transcodes at 1.4x.

A subs failure younger than --grace hours (default 6) is "pending": Bazarr gets
the first chance to fill it. After that, with --apply, the script searches for a
release that scores higher AND carries sub (or dual-audio) evidence, and pushes
that grab. The existing file stays until the new one imports over it. Each file
gets one push per 24h, tracked in STATE, so a bad search cannot loop.

Dry run by default. Read-only without --apply.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

FFPROBE = "/usr/lib/jellyfin-ffmpeg/ffprobe"
HOST_ROOT = "/mnt/jellyfin"
CONTAINER_ROOT = "/data"
STATE = os.path.expanduser("~/.local/state/media-stack/verify-imports.json")
APPS = {"radarr": 7878, "sonarr": 8989}
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt"}
EVIDENCE = {"Eng-Sub-Evidence", "Dual-Audio-v2"}

# Sonarr/Radarr language name -> ISO 639-2 tags ffprobe reports
LANG = {"English": {"eng"}, "Japanese": {"jpn"}, "Chinese": {"chi", "zho", "cmn", "yue"},
        "Korean": {"kor"}, "Spanish": {"spa"}, "French": {"fre", "fra"},
        "German": {"ger", "deu"}, "Italian": {"ita"}, "Portuguese": {"por"},
        "Russian": {"rus"}, "Hindi": {"hin"}, "Latvian": {"lav"}, "Thai": {"tha"}}
_keys = {}


def key(app):
    if app not in _keys:
        with open(f"/home/korn/media-stack/config/{app}/config.xml") as f:
            _keys[app] = f.read().split("<ApiKey>")[1].split("</ApiKey>")[0]
    return _keys[app]


def call(app, method, path, body=None, **params):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(f"http://127.0.0.1:{APPS[app]}{path}{q}", data=data, method=method,
                               headers={"X-Api-Key": key(app), "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=240) as x:
        raw = x.read().decode()
        return json.loads(raw) if raw.strip() else None


def probe(path):
    p = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                        "stream=index,codec_type,codec_name,pix_fmt,height,color_transfer:"
                        "stream_tags=language,title", "-of", "json", path],
                       capture_output=True, text=True)
    try:
        return json.loads(p.stdout).get("streams", [])
    except ValueError:
        return None


def sidecar_english(video):
    """"tagged" for X.en.srt, "untagged" for a bare X.srt, else None.

    A bare X.srt (Harley Quinn S1-2 came that way from the torrent) plays, but
    Jellyfin lists it as an unknown language and will not auto-select it for an
    English-preferring user. Reported separately so it is not mistaken for missing.
    """
    base = os.path.splitext(os.path.basename(video))[0]
    d = os.path.dirname(video)
    try:
        names = os.listdir(d)
    except OSError:
        return None
    found = None
    for n in names:
        low = n.lower()
        if not (n.startswith(base) and low.endswith(".srt")) or ".forced." in low:
            continue
        rest = low[len(base):]
        if any(t in rest for t in (".en.", ".eng.")):
            return "tagged"
        if rest == ".srt":
            found = "untagged"
    return found


VIDEO_EXT = (".mkv", ".mp4", ".m4v", ".avi")


def alt_versions(video):
    """Jellyfin alternate versions of the same episode: "<stem> - <label>.mkv" beside "<stem>.mkv".

    Digimon Fusion keeps a JP+EN-sub file and a " - EN Dub" file per episode. Sonarr's
    rescan flips which one it tracks, and when it lands on the dub the audio check
    failed for an episode the library already has in Japanese.
    """
    d = os.path.dirname(video)
    stem = os.path.splitext(os.path.basename(video))[0]
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for n in names:
        s, ext = os.path.splitext(n)
        if ext.lower() not in VIDEO_EXT or s == stem:
            continue
        if s.startswith(stem + " - ") or stem.startswith(s + " - "):
            out.append(os.path.join(d, n))
    return out


def check(video, orig_lang):
    streams = probe(video)
    if streams is None:
        return {"error": "ffprobe failed"}
    lang = lambda s: ((s.get("tags") or {}).get("language") or "und").lower()
    audio = [lang(s) for s in streams if s["codec_type"] == "audio"]
    subs = [(s.get("codec_name") or "", lang(s)) for s in streams if s["codec_type"] == "subtitle"]
    vid = next((s for s in streams if s["codec_type"] == "video"), {})

    embedded = any(c in TEXT_SUBS and l in ("eng", "en") for c, l in subs)
    side = sidecar_english(video)
    eng_text = embedded or side is not None
    want = LANG.get(orig_lang)
    if want is None:
        audio_ok = None                       # unknown original language: cannot judge
    else:
        audio_ok = bool(want & set(audio)) or (audio and all(a == "und" for a in audio))
    # English-original content with only English audio has nothing to dub; subs still required.
    notes = []
    if not embedded and side == "untagged":
        notes.append("sub sidecar has no language tag")
    vc = vid.get("codec_name", "?")
    if vc not in ("h264", "hevc"):
        notes.append(vc)
    if "10" in (vid.get("pix_fmt") or ""):
        notes.append("10-bit")
    video_bad = []
    if (vid.get("height") or 0) > 1088:
        video_bad.append(f"{vid.get('height')}p")
    if vid.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        video_bad.append("HDR")
    return {"subs": eng_text, "audio": audio_ok, "audio_langs": audio,
            "sub_langs": sorted({f"{l}:{c}" for c, l in subs}),
            "video_bad": video_bad, "video_notes": notes}


def recent_imports(app, hours):
    since = (datetime.datetime.utcnow() - datetime.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    recs = call(app, "GET", "/api/v3/history/since", date=since, eventType=3)
    out = {}
    for r in recs:
        tid = r.get("episodeId") if app == "sonarr" else r.get("movieId")
        out.setdefault(tid, r)                # newest first; keep the latest import per item
    return out


def current_file(app, tid):
    if app == "sonarr":
        e = call(app, "GET", f"/api/v3/episode/{tid}", includeEpisodeFile="true")
        s = call(app, "GET", f"/api/v3/series/{e['seriesId']}")
        f = e.get("episodeFile")
        label = f"{s['title']} S{e['seasonNumber']:02}E{e['episodeNumber']:02}"
        return f, (s.get("originalLanguage") or {}).get("name"), label
    m = call(app, "GET", f"/api/v3/movie/{tid}")
    # /movie's embedded movieFile carries no customFormatScore; /moviefile does.
    f = next(iter(call(app, "GET", "/api/v3/moviefile", movieId=tid) or []), None)
    return f, (m.get("originalLanguage") or {}).get("name"), f"{m['title']} ({m['year']})"


def find_upgrade(app, tid, cur_score, need):
    params = {"episodeId": tid} if app == "sonarr" else {"movieId": tid}
    best = None
    for r in call(app, "GET", "/api/v3/release", **params):
        names = {c["name"] for c in r.get("customFormats", [])}
        if need == "subs" and not names & EVIDENCE:
            continue
        if need == "audio" and ("Dub-Only" in names or "Foreign-Dub-Only-v2" in names):
            continue
        # cutoff / "not an upgrade" rejections are expected: the file looked fine on paper
        hard = [x for x in r.get("rejections", [])
                if not any(k in x for k in ("cutoff", "upgrade", "Existing file"))]
        if hard or r["customFormatScore"] <= cur_score:
            continue
        cand = (r["customFormatScore"], r.get("seeders") or 0, r)
        if best is None or cand[:2] > best[:2]:
            best = cand
    return best[2] if best else None


def load_state():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        json.dump(st, f, indent=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="push replacement grabs (default: report only)")
    ap.add_argument("--hours", type=float, default=72)
    ap.add_argument("--grace", type=float, default=6, help="hours Bazarr gets before we act")
    ap.add_argument("--no-search", action="store_true",
                    help="report only; skip the indexer search for replacements (fast)")
    a = ap.parse_args()
    if not a.apply:
        print("=== DRY RUN - report only (pass --apply to push replacement grabs) ===")
    now = datetime.datetime.utcnow()
    state = load_state()
    tally = {}
    for app in APPS:
        for tid, rec in recent_imports(app, a.hours).items():
            f, orig, label = current_file(app, tid)
            if not f:
                continue
            path = f["path"].replace(CONTAINER_ROOT, HOST_ROOT, 1)
            res = check(path, orig)
            if "error" in res:
                print(f"  ERROR    {app} {label}: {res['error']}")
                continue
            if res["audio"] is False:
                for alt in alt_versions(path):
                    r2 = check(alt, orig)
                    if r2.get("audio"):
                        res = r2
                        label += " (alt version)"
                        break
            age_h = (now - datetime.datetime.strptime(rec["date"][:19], "%Y-%m-%dT%H:%M:%S")).total_seconds() / 3600
            problems = []
            if not res["subs"]:
                problems.append("no English text subs")
            if res["audio"] is False:
                problems.append(f"no {orig} audio (has {'/'.join(res['audio_langs']) or 'none'})")
            problems += [f"video {v}" for v in res["video_bad"]]
            if not problems:
                status = "PASS"
            elif problems == ["no English text subs"] and age_h < a.grace:
                status = "PENDING"
            else:
                status = "FAIL"
            tally[status] = tally.get(status, 0) + 1
            extra = f" [{', '.join(res['video_notes'])}]" if res["video_notes"] else ""
            print(f"  {status:8} {app} {label}{extra}" + (f": {'; '.join(problems)}" if problems else ""))
            if status != "FAIL":
                continue
            need = "subs" if not res["subs"] else "audio" if res["audio"] is False else None
            if not need or a.no_search:
                continue                       # video-only problems: report, never auto-replace
            sk = f"{app}:{tid}:{f['id']}"
            last = state.get(sk)
            if last and (now - datetime.datetime.fromisoformat(last)).total_seconds() < 86400:
                print("           already pushed a replacement in the last 24h")
                continue
            cur = f.get("customFormatScore")
            if cur is None:                    # never compare against a guess
                print("           current file has no format score; not searching")
                continue
            up = find_upgrade(app, tid, cur, need)
            if not up:
                print("           no better release available; keeping this file")
                continue
            print(f"           -> {up['title'][:90]} (score {up['customFormatScore']}, "
                  f"{up.get('seeders')} seeders, {up['indexer']})")
            if a.apply:
                call(app, "POST", "/api/v3/release", {"guid": up["guid"], "indexerId": up["indexerId"]})
                state[sk] = now.isoformat()
    if a.apply:
        save_state(state)
    print("\n" + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())))


if __name__ == "__main__":
    main()
