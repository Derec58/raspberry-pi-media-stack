#!/usr/bin/env python3
"""Find redundant English subtitle sidecars and move them out of the library.

Why this exists
---------------
Four things used to write subtitle sidecars, none aware of the others: Bazarr,
extract-subs.py, Jellyfin's Open Subtitles plugin, and Sonarr/Radarr importing the
.srt files that came inside a torrent. The result is a sidecar that repeats a text
track already embedded in the video. Jellyfin lists both as "English", and
switching between them mid-playback leaves both drawn on screen (VisionQuest,
2026-10-24). Collisions also show up as "X.2.en.srt" next to "X.en.srt".

What counts as redundant
------------------------
  dup-embedded  sidecar matches an embedded English SRT/mov_text/webvtt track. An
                embedded ASS track does NOT count: converting ASS to SRT is the
                point of extract-subs.py, because ASS forces a burn-in transcode.
  dup-sidecar   a numbered sidecar (.2.en.srt) matching another sidecar.
  orphan        no video beside it with the same base name.

Forced sidecars are never touched. An SDH sidecar (.hi/.sdh/.cc) IS compared: if
its dialogue matches an embedded English track it shows up as a second "English"
entry like any other duplicate. Similarity is judged on the first 10 minutes, so
ffmpeg reads only that much of each video off the USB drive.

Nothing is deleted. --apply moves files, as uid 112 through the sonarr container,
into downloads/completed/manual/subs-dedupe-<date>/ with the library path kept,
and writes a manifest there for restoring.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stack_env import CONTAINER_ROOT, LIBRARIES, MEDIA_ROOT  # noqa: E402,F401

FFPROBE = "/usr/lib/jellyfin-ffmpeg/ffprobe"
FFMPEG = "/usr/lib/jellyfin-ffmpeg/ffmpeg"
HOST_ROOT = MEDIA_ROOT
ROOTS = LIBRARIES
VIDEO_EXT = (".mkv", ".mp4", ".m4v", ".avi")
EMBED_TEXT = {"subrip", "srt", "mov_text", "webvtt"}
WINDOW_S = 600
SIMILAR = 0.9
MIN_LINES = 20

# base [.N] .en|.eng [.hi|.sdh|.cc|.forced]* .srt
SIDECAR = re.compile(r"^(?P<base>.+?)(?P<num>\.\d+)?\.(en|eng)(?P<flags>(\.(hi|sdh|cc|forced))*)\.srt$",
                     re.I)
CUE_TS = re.compile(r"^(\d{2}):(\d{2}):(\d{2})[,.](\d{3}) -->", re.M)
TAGS = re.compile(r"<[^>]+>|\{[^}]*\}")


def lines_of(srt_text, window_s=WINDOW_S):
    """Normalised dialogue lines from the first window_s seconds of an SRT."""
    out = set()
    for block in re.split(r"\n\s*\n", srt_text.replace("\r", "")):
        m = CUE_TS.search(block)
        if not m:
            continue
        h, mi, s, _ = map(int, m.groups())
        if h * 3600 + mi * 60 + s > window_s:
            continue
        for ln in block.split("\n"):
            if "-->" in ln or ln.strip().isdigit():
                continue
            t = re.sub(r"[^a-z0-9 ]", "", TAGS.sub("", ln).lower())
            t = " ".join(t.split())
            if len(t) > 2:
                out.add(t)
    return out


def similarity(a, b):
    if len(a) < MIN_LINES or len(b) < MIN_LINES:
        return None
    return len(a & b) / min(len(a), len(b))


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def embedded_english_text(video):
    p = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "s", "-show_entries",
                        "stream=index,codec_name:stream_tags=language,title:stream_disposition=forced",
                        "-of", "json", video], capture_output=True, text=True)
    try:
        streams = json.loads(p.stdout).get("streams", [])
    except ValueError:
        return []
    out = []
    for s in streams:
        lang = ((s.get("tags") or {}).get("language") or "").lower()
        if (s.get("codec_name") or "").lower() in EMBED_TEXT and lang in ("eng", "en") \
                and not (s.get("disposition") or {}).get("forced"):
            out.append(s["index"])
    return out


def extract(video, index):
    """Text of one embedded track's first WINDOW_S seconds; "" if it cannot be read.

    A timeout means "cannot judge", never "duplicate": an empty result fails the
    MIN_LINES check, so the sidecar is kept.
    """
    try:
        p = subprocess.run([FFMPEG, "-v", "error", "-t", str(WINDOW_S), "-i", video,
                            "-map", f"0:{index}", "-f", "srt", "-"], capture_output=True,
                           text=True, timeout=180)
    except subprocess.TimeoutExpired:
        print(f"  ! timeout reading track {index}: {os.path.relpath(video, HOST_ROOT)[:90]}",
              flush=True)
        return ""
    return p.stdout


def find_video(base):
    for ext in VIDEO_EXT:
        if os.path.exists(base + ext):
            return base + ext
    return None


def scan(roots):
    found = []   # (kind, sidecar, detail)
    kept = 0
    for root in roots:
        for dirpath, _, files in os.walk(root):
            srts = [f for f in files if f.lower().endswith(".srt")]
            groups = {}
            for f in sorted(srts):
                m = SIDECAR.match(f)
                if not m:
                    continue
                if "forced" in m.group("flags").lower():
                    kept += 1
                    continue
                groups.setdefault(m.group("base"), []).append((f, m))
            for base, items in groups.items():
                video = find_video(os.path.join(dirpath, base))
                if not video:
                    for f, _ in items:
                        found.append(("orphan", os.path.join(dirpath, f), "no video"))
                    continue
                emb = embedded_english_text(video)
                emb_lines = [lines_of(extract(video, i)) for i in emb]
                survivors = []
                # unnumbered first, so a numbered copy is the one judged redundant
                for f, m in sorted(items, key=lambda x: (x[1].group("num") is not None, x[0])):
                    path = os.path.join(dirpath, f)
                    mine = lines_of(read(path))
                    hit = None
                    for i, el in zip(emb, emb_lines):
                        sim = similarity(mine, el)
                        if sim is not None and sim >= SIMILAR:
                            hit = ("dup-embedded", f"matches embedded track {i} ({sim:.0%})")
                            break
                    if not hit:
                        for other, olines in survivors:
                            sim = similarity(mine, olines)
                            if sim is not None and sim >= SIMILAR:
                                hit = ("dup-sidecar", f"matches {os.path.basename(other)} ({sim:.0%})")
                                break
                    if hit:
                        found.append((hit[0], path, hit[1]))
                    else:
                        survivors.append((path, mine))
                        kept += 1
    return found, kept


def move(path, dest_root):
    rel = os.path.relpath(path, HOST_ROOT)
    src_c = os.path.join(CONTAINER_ROOT, rel)
    dst_c = os.path.join(dest_root.replace(HOST_ROOT, CONTAINER_ROOT, 1), rel)
    # mv -n exits 0 even when it skips an existing destination, so check the source is gone.
    r = subprocess.run(["docker", "exec", "-u", "abc", "sonarr", "sh", "-c",
                        'mkdir -p "$(dirname "$2")" && mv -n "$1" "$2" && [ ! -e "$1" ]',
                        "_", src_c, dst_c],
                       capture_output=True, text=True)
    return r.returncode == 0, r.stderr.strip() or ("" if r.returncode == 0 else "destination exists")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="move files (default is a dry run)")
    ap.add_argument("--root", nargs="*", default=ROOTS)
    ap.add_argument("--series", nargs="*", help="only folders containing these substrings")
    a = ap.parse_args()
    roots = a.root
    if a.series:
        roots = [os.path.join(r, d) for r in roots if os.path.isdir(r) for d in os.listdir(r)
                 if any(s.lower() in d.lower() for s in a.series)]

    if not a.apply:
        print("=== DRY RUN - nothing moved (pass --apply) ===")
    found, kept = scan(roots)
    by_kind = {}
    for kind, path, detail in found:
        by_kind.setdefault(kind, []).append((path, detail))
    for kind in ("dup-embedded", "dup-sidecar", "orphan"):
        rows = by_kind.get(kind, [])
        print(f"\n{kind}: {len(rows)}")
        for path, detail in rows:
            print(f"  {os.path.relpath(path, HOST_ROOT)[:110]}  <- {detail}")
    print(f"\nkept {kept} sidecar(s); {len(found)} redundant")

    if a.apply and found:
        dest = os.path.join(HOST_ROOT, "downloads/completed/manual",
                            f"subs-dedupe-{datetime.date.today()}")
        manifest = []
        bad = 0
        for kind, path, detail in found:
            ok, err = move(path, dest)
            manifest.append({"kind": kind, "from": path, "detail": detail, "moved": ok, "error": err})
            bad += not ok
        tmp = os.path.join("/tmp", f"subs-dedupe-manifest-{os.getpid()}.json")
        with open(tmp, "w") as f:
            json.dump(manifest, f, indent=1)
        subprocess.run(["docker", "cp", tmp, f"sonarr:{dest.replace(HOST_ROOT, CONTAINER_ROOT, 1)}/manifest.json"])
        os.remove(tmp)
        print(f"\nmoved {len(found) - bad}, failed {bad}; manifest in {dest}/manifest.json")
        sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
