#!/usr/bin/env python3
"""Write the release-filter policy (filter_policy.py) into Radarr, Sonarr, Prowlarr and qBittorrent.

    apply-filter-policy.py install            # dry run: list what would change
    apply-filter-policy.py install --apply    # write everything below, in order
    apply-filter-policy.py assign --apply     # daily: foreign-original items onto Foreign 1080p

`install` runs these stages, each also runnable on its own:

    cfs       custom formats (codec, HDR, fakes, language, subtitles)
    profiles  quality profiles: one HD group, format scores, min/cutoff scores
    hdtv      HDTV-720p/1080p inside the HD group of existing profiles
    bans      Remux and 4K off in Radarr's built-in profiles too (Any, HD-1080p...)
    sizes     size ceilings per quality (MAX_MB_PER_MIN)
    tags      tags + auto-tagging rules (anime, jp-cn-kr, foreign)
    delay     raw-release delay on those tags
    release   ignored release-title terms (.exe, archives, cam rips)
    media     media management (no torrent-bundled subs, recycle bin)
    indexers  Prowlarr seeder minimum + priority; anime-only indexers tag-scoped
    qbit      qBittorrent never downloads executables or archives

Dry run by default, and safe to re-run: a stage changes only what differs from the
policy. On a stack that already matches, `install` reports 0 changes. Afterwards,
`audit-filters.py` checks the result.
"""
import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stack_env import CONFIG, PORTS, SCRIPTS, api_key  # noqa: E402
from filter_policy import (ALL_CFS, V2_MIN_FORMAT_SCORE, V2_CUTOFF_FORMAT_SCORE,  # noqa: E402
                           DELAY_MINUTES, DELAY_BYPASS_SCORE, FOREIGN_CUTOFF_FORMAT_SCORE,
                           FOREIGN_PROFILE, FOREIGN_TAG, PROFILES, SIZES, ANIME_TAG, AUTOTAGS,
                           IGNORED_TERMS, QBIT_EXCLUDED, QBIT_URL, PROWLARR_APP_PROFILE,
                           MIN_SEEDERS, INDEXER_PRIORITY, ANIME_INDEXERS, MEDIA_MANAGEMENT,
                           BANNED_QUALITIES,
                           scores_for)

APPS = ("radarr", "sonarr")
ENGLISH = 1

# One group for 720p and 1080p, WEB and Bluray alike: (id, name, member groups, member qualities).
# Resolution is then a format score (Res-720p), so it cannot outrank language.
HD_GROUP = (1010, "HD", ("WEB 720p", "WEB 1080p"), ("Bluray-720p", "Bluray-1080p"))
# HDTV sits below the group otherwise, and a better quality is an upgrade whatever
# its format score: Chainsaw Man's dual-audio files, labelled HDTV-1080p, were
# replaced by a -1300 German-dub AV1 pack (2026-11-09). Inside the group, only a
# higher format score replaces them.
HDTV_QUALITIES = ("HDTV-720p", "HDTV-1080p")

changes = 0


def change(msg):
    global changes
    changes += 1
    print(f"  {msg}")


def call(app, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(f"http://127.0.0.1:{PORTS[app]}{path}", data=data, method=method,
                               headers={"X-Api-Key": api_key(app), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=90) as x:
            raw = x.read().decode()
    except urllib.error.HTTPError as e:
        # the apps explain a refused write in the body (e.g. "Folder does not exist")
        raise SystemExit(f"\n{app} refused {method} {path}: HTTP {e.code}\n{e.read().decode()[:600]}")
    return json.loads(raw) if raw.strip() else None


def reachable(app):
    if not (CONFIG / app / "config.xml").exists():
        print(f"  skip    {app}: no {CONFIG / app / 'config.xml'} (not installed here?)")
        return False
    try:
        call(app, "GET", "/api/v1/system/status" if app == "prowlarr" else "/api/v3/system/status")
        return True
    except Exception as e:  # noqa: BLE001 -- any failure means "skip this app"
        print(f"  skip    {app}: not reachable ({e.__class__.__name__}: {e})")
        return False


def spec_key(s):
    return (s["name"], s["implementation"], s["negate"], s["required"],
            tuple(sorted((f["name"], json.dumps(f.get("value"))) for f in s["fields"])))


def same_specs(live, want):
    # live specs carry every field of the implementation; compare only the ones we set
    def trim(s, names):
        return dict(s, fields=[f for f in s["fields"] if f["name"] in names])
    names = {f["name"] for s in want for f in s["fields"]}
    return (sorted(spec_key(trim(s, names)) for s in live)
            == sorted(spec_key(s) for s in want))


# ---- custom formats --------------------------------------------------------

def stage_cfs(apply):
    for app in APPS:
        live = {c["name"]: c for c in call(app, "GET", "/api/v3/customformat")}
        for name, specs in ALL_CFS.items():
            cur = live.get(name)
            if cur and same_specs(cur["specifications"], specs):
                continue
            body = {"name": name, "includeCustomFormatWhenRenaming": False, "specifications": specs}
            change(f"{'update' if cur else 'create':7} {app} custom format {name}")
            if apply:
                if cur:
                    call(app, "PUT", f"/api/v3/customformat/{cur['id']}", dict(body, id=cur["id"]))
                else:
                    call(app, "POST", "/api/v3/customformat", body)


# ---- quality profiles ------------------------------------------------------

def merge_groups(items):
    """Put WEB and Bluray, 720p and 1080p, in a single quality group.

    Ranked separately, quality outranks every custom format: whichever sits higher
    "upgrades" the other regardless of subs or audio, and a 1080p English dub beat a
    720p original. Grouped, they tie on quality and the format score decides.
    """
    gid, name, groups, quals = HD_GROUP
    items = [dict(i) for i in items]
    picked = [i for i in items if i.get("name") in groups
              or (i.get("quality") or {}).get("name") in quals]
    if not picked:
        return items
    pos = max(items.index(i) for i in picked) - (len(picked) - 1)
    members = []
    for i in picked:
        members += list(i.get("items", [])) if i.get("items") else [dict(i, items=[])]
    for m in members:
        m["allowed"] = True
    items = [i for i in items if not any(i is p for p in picked)]
    items.insert(pos, {"id": gid, "name": name, "items": members, "allowed": True})
    return items


def absorb_hdtv(items):
    """Move HDTV-720p/1080p into the existing HD group. Returns (items, changed)."""
    items = [dict(i) for i in items]
    grp = next((i for i in items if i.get("name") == HD_GROUP[1]), None)
    if grp is None:
        return items, False
    loose = [i for i in items if (i.get("quality") or {}).get("name") in HDTV_QUALITIES]
    if not loose:
        return items, False
    grp["items"] = list(grp["items"]) + [dict(i, allowed=True, items=[]) for i in loose]
    return [i for i in items if not any(i is l for l in loose)], True


def cutoff_score(name):
    return FOREIGN_CUTOFF_FORMAT_SCORE if name == FOREIGN_PROFILE["radarr"][1] else V2_CUTOFF_FORMAT_SCORE


def new_profile(app, name):
    """A profile allowing only the HD group: no SD, no Remux, no 2160p."""
    p = call(app, "GET", "/api/v3/qualityprofile/schema")
    p.pop("id", None)

    def deny(items):
        for i in items:
            i["allowed"] = False
            deny(i.get("items") or [])
    deny(p["items"])
    p["items"] = absorb_hdtv(merge_groups(p["items"]))[0]
    p.update(name=name, upgradeAllowed=True, cutoff=HD_GROUP[0], minUpgradeFormatScore=1)
    if app == "radarr":
        p["language"] = {"id": -1, "name": "Any"}
    return p


def stage_profiles(apply):
    for app in APPS:
        cfs = {c["name"]: c["id"] for c in call(app, "GET", "/api/v3/customformat")}
        live = {p["name"]: p for p in call(app, "GET", "/api/v3/qualityprofile")}
        for name in PROFILES[app]:
            want = scores_for(name)
            p = live.get(name) or new_profile(app, name)
            fi = {f["name"]: f for f in p.get("formatItems", [])}
            diff = []
            for cf, cid in cfs.items():
                score = want.get(cf, 0)
                if cf not in fi:
                    fi[cf] = {"format": cid, "name": cf, "score": score}
                    if score:
                        diff.append(f"{cf} -> {score}")
                elif fi[cf]["score"] != score:
                    diff.append(f"{cf} {fi[cf]['score']} -> {score}")
                    fi[cf]["score"] = score
            p["formatItems"] = list(fi.values())
            for k, v in (("minFormatScore", V2_MIN_FORMAT_SCORE), ("cutoffFormatScore", cutoff_score(name))):
                if p.get(k) != v:
                    diff.append(f"{k} {p.get(k)} -> {v}")
                    p[k] = v
            if name not in live:
                change(f"create  {app} profile {name} (HD group only, {len(fi)} format scores)")
                if apply:
                    call(app, "POST", "/api/v3/qualityprofile", p)
            elif diff:
                change(f"update  {app} profile {name}: " + "; ".join(diff))
                if apply:
                    call(app, "PUT", f"/api/v3/qualityprofile/{p['id']}", p)


def stage_hdtv(apply):
    for app in APPS:
        for p in call(app, "GET", "/api/v3/qualityprofile"):
            if p["name"] not in PROFILES[app]:
                continue
            p["items"], changed = absorb_hdtv(p["items"])
            if changed:
                change(f"update  {app} profile {p['name']}: HDTV into the HD group")
                if apply:
                    call(app, "PUT", f"/api/v3/qualityprofile/{p['id']}", p)


def stage_bans(apply):
    """Switch Remux/4K off in Radarr's built-in profiles (and ours, belt and braces)."""
    for p in call("radarr", "GET", "/api/v3/qualityprofile"):
        banned = BANNED_QUALITIES.get(p["name"])
        if not banned:
            continue
        hit = []

        def walk(items):
            for i in items:
                q = i.get("quality")
                if q and i["allowed"] and q["name"] in banned:
                    i["allowed"] = False
                    hit.append(q["name"])
                walk(i.get("items") or [])
        walk(p["items"])
        if hit:
            change(f"update  radarr profile {p['name']}: disallow {', '.join(sorted(hit))}")
            if apply:
                call("radarr", "PUT", f"/api/v3/qualityprofile/{p['id']}", p)


# ---- sizes -----------------------------------------------------------------

def stage_sizes(apply):
    for app in APPS:
        for q in call(app, "GET", "/api/v3/qualitydefinition"):
            want = SIZES[app].get(q["quality"]["name"])
            if not want:
                continue
            got = (q.get("minSize"), q.get("preferredSize"), q.get("maxSize"))
            if got == want:
                continue
            change(f"update  {app} size {q['quality']['name']}: {got} -> {want} MB/min")
            if apply:
                q["minSize"], q["preferredSize"], q["maxSize"] = want
                call(app, "PUT", f"/api/v3/qualitydefinition/{q['id']}", q)


# ---- tags, auto-tagging, delay ---------------------------------------------

def ensure_tag(app, label, apply):
    tags = {t["label"]: t["id"] for t in call(app, "GET", "/api/v3/tag")}
    if label in tags:
        return tags[label]
    change(f"create  {app} tag {label}")
    return call(app, "POST", "/api/v3/tag", {"label": label})["id"] if apply else -1


def autotag_rules(app):
    rules = [dict(r) for r in AUTOTAGS[app]]
    specs = [{"name": "not English original", "implementation": "OriginalLanguageSpecification",
              "negate": True, "required": True, "fields": [{"name": "value", "value": ENGLISH}]}]
    if app == "sonarr":   # anime keeps its own profile and rule
        specs.append({"name": "not anime", "implementation": "SeriesTypeSpecification",
                      "negate": True, "required": True, "fields": [{"name": "value", "value": 2}]})
    rules.append({"name": f"auto: {FOREIGN_TAG}", "tag": FOREIGN_TAG, "specifications": specs})
    return rules


def stage_tags(apply):
    for app in APPS:
        live = {r["name"]: r for r in call(app, "GET", "/api/v3/autotagging")}
        for r in autotag_rules(app):
            tid = ensure_tag(app, r["tag"], apply)
            body = {"name": r["name"], "removeTagsAutomatically": True, "tags": [tid],
                    "specifications": r["specifications"]}
            cur = live.get(r["name"])
            if cur and cur["tags"] == [tid] and cur["removeTagsAutomatically"] \
                    and same_specs(cur["specifications"], r["specifications"]):
                continue
            change(f"{'update' if cur else 'create':7} {app} auto-tag rule {r['name']}")
            if apply:
                if cur:
                    call(app, "PUT", f"/api/v3/autotagging/{cur['id']}", dict(body, id=cur["id"]))
                else:
                    call(app, "POST", "/api/v3/autotagging", body)


def stage_delay(apply):
    """Raws wait DELAY_MINUTES; a release scoring >= DELAY_BYPASS_SCORE (sub evidence
    or dual audio) grabs at once. bypassIfHighestQuality must be off, or every 1080p
    raw would count as "highest quality" and skip the wait."""
    for app in APPS:
        tags = {t["label"]: t["id"] for t in call(app, "GET", "/api/v3/tag")}
        want_tags = sorted(tags[t] for t in (ANIME_TAG[app], FOREIGN_TAG) if t in tags)
        if not want_tags:
            print(f"  skip    {app} delay profile: run the tags stage first")
            continue
        want = {"enableUsenet": False, "enableTorrent": True, "preferredProtocol": "torrent",
                "usenetDelay": 0, "torrentDelay": DELAY_MINUTES, "bypassIfHighestQuality": False,
                "bypassIfAboveCustomFormatScore": True, "minimumCustomFormatScore": DELAY_BYPASS_SCORE}
        delays = call(app, "GET", "/api/v3/delayprofile")
        cur = next((d for d in delays if set(d.get("tags", [])) & set(want_tags)), None)
        if cur and all(cur.get(k) == v for k, v in want.items()) and sorted(cur["tags"]) == want_tags:
            continue
        change(f"{'update' if cur else 'create':7} {app} delay profile: {DELAY_MINUTES} min on "
               f"{ANIME_TAG[app]} + {FOREIGN_TAG}, bypass at score >= {DELAY_BYPASS_SCORE}")
        if apply:
            if cur:
                call(app, "PUT", f"/api/v3/delayprofile/{cur['id']}", dict(cur, tags=want_tags, **want))
            else:
                call(app, "POST", "/api/v3/delayprofile", dict(want, tags=want_tags, order=1))


# ---- release profiles, media management ------------------------------------

def stage_release(apply):
    for app in APPS:
        name, terms = IGNORED_TERMS[app]
        cur = next((r for r in call(app, "GET", "/api/v3/releaseprofile") if r.get("name") == name), None)
        if cur and cur["ignored"] == terms and cur["enabled"]:
            continue
        change(f"{'update' if cur else 'create':7} {app} release profile {name!r}: ignore {len(terms)} terms")
        if apply:
            body = {"name": name, "enabled": True, "required": [], "ignored": terms,
                    "indexerId": 0, "tags": []}
            if cur:
                call(app, "PUT", f"/api/v3/releaseprofile/{cur['id']}", dict(cur, **body))
            else:
                call(app, "POST", "/api/v3/releaseprofile", body)


def stage_media(apply):
    for app in APPS:
        c = call(app, "GET", "/api/v3/config/mediamanagement")
        diff = {k: v for k, v in MEDIA_MANAGEMENT.items() if c.get(k) != v}
        if not diff:
            continue
        change(f"update  {app} media management: {diff}")
        if apply:
            call(app, "PUT", f"/api/v3/config/mediamanagement/{c['id']}", dict(c, **diff))


# ---- indexers --------------------------------------------------------------

def stage_indexers(apply):
    """Seeder floor and priority live in Prowlarr, which re-syncs them into the apps
    and would overwrite anything set there. Anime-only indexers are scoped in the
    apps by tag: untagged, Nyaa served .exe fakes named like western TV releases."""
    if reachable("prowlarr"):
        profiles = call("prowlarr", "GET", "/api/v1/appprofile")
        prof = next((p for p in profiles if p["name"] == PROWLARR_APP_PROFILE), None)
        if prof is None:
            print(f"  skip    prowlarr: no app profile named {PROWLARR_APP_PROFILE!r}")
        elif prof["minimumSeeders"] != MIN_SEEDERS:
            change(f"update  prowlarr app profile {prof['name']}: minimumSeeders "
                   f"{prof['minimumSeeders']} -> {MIN_SEEDERS}")
            if apply:
                call("prowlarr", "PUT", f"/api/v1/appprofile/{prof['id']}", dict(prof, minimumSeeders=MIN_SEEDERS))
        for i in call("prowlarr", "GET", "/api/v1/indexer"):
            if prof and i.get("appProfileId") == prof["id"] and i.get("priority") != INDEXER_PRIORITY:
                change(f"update  prowlarr indexer {i['name']}: priority {i.get('priority')} -> {INDEXER_PRIORITY}")
                if apply:
                    call("prowlarr", "PUT", f"/api/v1/indexer/{i['id']}?forceSave=true",
                         dict(i, priority=INDEXER_PRIORITY))
        if apply and changes:
            call("prowlarr", "POST", "/api/v1/command", {"name": "ApplicationIndexerSync"})
    for app in APPS:
        tags = {t["label"]: t["id"] for t in call(app, "GET", "/api/v3/tag")}
        tid = tags.get(ANIME_TAG[app])
        for i in call(app, "GET", "/api/v3/indexer"):
            if i["name"].replace(" (Prowlarr)", "") not in ANIME_INDEXERS or i.get("tags"):
                continue
            change(f"update  {app} indexer {i['name']}: tag {ANIME_TAG[app]} (anime-only)")
            if apply and tid is not None:
                call(app, "PUT", f"/api/v3/indexer/{i['id']}?forceSave=true", dict(i, tags=[tid]))


# ---- qBittorrent -----------------------------------------------------------

def qbit(path, post=None):
    """qBittorrent shares gluetun's network, so the Web API is reached from inside it."""
    cmd = ["docker", "exec", "gluetun", "wget", "-qO-"]
    if post is not None:
        cmd.append("--post-data=" + urllib.parse.urlencode(post))
    r = subprocess.run(cmd + [QBIT_URL + path], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f"wget exit {r.returncode}")
    return r.stdout


def stage_qbit(apply):
    try:
        prefs = json.loads(qbit("/api/v2/app/preferences") or "{}")
    except Exception as e:  # noqa: BLE001
        print(f"  skip    qbittorrent: not reachable through gluetun ({e})")
        return
    got = [g.strip() for g in (prefs.get("excluded_file_names") or "").split("\n") if g.strip()]
    if prefs.get("excluded_file_names_enabled") is True and set(QBIT_EXCLUDED) <= set(got):
        return
    change(f"update  qbittorrent: skip {len(QBIT_EXCLUDED)} executable/archive patterns")
    if apply:
        merged = got + [g for g in QBIT_EXCLUDED if g not in got]
        # one pattern per line: comma-separated, qBit stores a single pattern that matches nothing
        qbit("/api/v2/app/setPreferences", {"json": json.dumps(
            {"excluded_file_names_enabled": True, "excluded_file_names": "\n".join(merged)})})


# ---- daily: foreign originals onto Foreign 1080p ---------------------------

def _verify_imports():
    import importlib.util
    spec_ = importlib.util.spec_from_file_location("verify_imports", SCRIPTS / "verify-imports.py")
    mod = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(mod)
    return mod


def has_dub(vi, movie):
    """True when the movie's file already carries the original audio AND English.

    Such a file is finished. Left on Foreign 1080p (cutoff 500) it would keep
    "upgrading": a bare-DUAL file (Birdboy, spa+eng, scored 100) could be replaced
    by an original + subs release (250) and lose the English dub.
    """
    f = movie.get("movieFile")
    lang = (movie.get("originalLanguage") or {}).get("name")
    if not f or lang not in vi.LANG:
        return False
    streams = vi.probe(f["path"].replace(vi.CONTAINER_ROOT, vi.HOST_ROOT, 1)) or []
    audio = {((s.get("tags") or {}).get("language") or "und").lower()
             for s in streams if s["codec_type"] == "audio"}
    return "eng" in audio and bool(vi.LANG[lang] & audio)


def stage_assign(apply):
    """Put `foreign`-tagged items still missing the dub on Foreign 1080p; move the rest off.

    Idempotent, run daily: Seerr requests arrive on the default profile, and a
    finished dual-audio import moves back to the standard profile the next day.
    Series are not probed (one file per episode); tagged series stay on Foreign.
    """
    vi = _verify_imports()
    for app in APPS:
        src, dst = FOREIGN_PROFILE[app]
        profiles = {p["name"]: p["id"] for p in call(app, "GET", "/api/v3/qualityprofile")}
        tags = {t["label"]: t["id"] for t in call(app, "GET", "/api/v3/tag")}
        if dst not in profiles or FOREIGN_TAG not in tags:
            print(f"  skip    {app}: run `install` first")
            continue
        fid, sid, tag = profiles[dst], profiles[src], tags[FOREIGN_TAG]
        ep = "series" if app == "sonarr" else "movie"
        moved = 0
        for it in call(app, "GET", f"/api/v3/{ep}"):
            foreign = tag in it["tags"] and not (app == "radarr" and has_dub(vi, it))
            want = fid if foreign else (sid if it["qualityProfileId"] == fid else None)
            if want is None or it["qualityProfileId"] == want:
                continue
            print(f"  assign  {app} {it['title'][:50]} -> {dst if want == fid else src}")
            moved += 1
            if apply:
                it["qualityProfileId"] = want
                call(app, "PUT", f"/api/v3/{ep}/{it['id']}", it)
        print(f"  {app}: {moved} item(s) {'moved' if apply else 'to move'}")


INSTALL = [("cfs", stage_cfs), ("profiles", stage_profiles), ("hdtv", stage_hdtv),
           ("bans", stage_bans), ("sizes", stage_sizes), ("tags", stage_tags), ("delay", stage_delay),
           ("release", stage_release), ("media", stage_media), ("indexers", stage_indexers),
           ("qbit", stage_qbit)]
STAGES = dict(INSTALL, assign=stage_assign)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("stage", choices=["install", *STAGES])
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    a = ap.parse_args()
    if not a.apply:
        print("=== DRY RUN: nothing is written (pass --apply) ===")
    if a.stage == "assign":
        return stage_assign(a.apply)
    if not all(reachable(app) for app in APPS):
        sys.exit("Radarr and Sonarr must both be running (check `docker ps`).")
    run = INSTALL if a.stage == "install" else [(a.stage, STAGES[a.stage])]
    for name, fn in run:
        before = changes
        print(f"\n[{name}]")
        fn(a.apply)
        if changes == before:
            print("  ok")
    verb = "made" if a.apply else "to make"
    print(f"\n{changes} change(s) {verb}.")
    if a.apply and changes:
        print("Check the result with: python3 scripts/audit-filters.py")


if __name__ == "__main__":
    main()
