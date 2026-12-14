#!/usr/bin/env python3
"""Write filter_policy.py into Sonarr and Radarr, one stage at a time.

    apply-filter-policy.py cfs            # create/update the v2 custom formats (inert: score 0)
    apply-filter-policy.py cfs --apply
    apply-filter-policy.py trial --apply  # "... v2" profile clones + subtest tag + delay,
                                          # assigned to TRIAL series/movies only
    apply-filter-policy.py scores --apply   # V2_SCORES into the live profiles
    apply-filter-policy.py promote --apply  # v2 clones over the live profiles (done 2026-11-08)
    apply-filter-policy.py foreign --apply  # Foreign 1080p profile + `foreign` auto-tag
    apply-filter-policy.py assign --apply   # foreign-tagged items onto Foreign 1080p (daily)

Stages are separate so each can be checked before the next. Dry run by default.
Adding a custom format adds it to every profile at score 0, so `cfs` changes no
ranking -- it only lets /api/v3/parse report the new formats for replay-filters.py.
"""
import argparse
import json
import subprocess
import sys
import urllib.request

sys.path.insert(0, "/home/korn/media-stack/scripts")
from filter_policy import (NEW_CFS, V2_SCORES, V2_MIN_FORMAT_SCORE,  # noqa: E402
                           V2_CUTOFF_FORMAT_SCORE, DELAY_MINUTES, DELAY_BYPASS_SCORE,
                           FOREIGN_SCORES, FOREIGN_CUTOFF_FORMAT_SCORE, FOREIGN_PROFILE,
                           FOREIGN_TAG, scores_for)

APPS = {"radarr": 7878, "sonarr": 8989}
TRIAL_TAG = "subtest"
# source profile name -> clone name
CLONES = {"sonarr": {"Anime 1080p": "Anime 1080p v2", "TV 1080p": "TV 1080p v2"},
          "radarr": {"Mobile 1080p": "Mobile 1080p v2"}}
# trial members: (title prefix, clone profile)
TRIAL = {"sonarr": [("Dragon Ball Super: Beerus", "Anime 1080p v2"),
                    ("Young Ladies Don't Play Fighting Games", "Anime 1080p v2"),
                    ("Avatar: Seven Havens", "TV 1080p v2"),
                    ("VisionQuest", "TV 1080p v2")],
         "radarr": [("Ne Zha", "Mobile 1080p v2"),           # matches Ne Zha and Ne Zha 2
                    ("COLORFUL STAGE!", "Mobile 1080p v2"),
                    ("To Every You I've Loved Before", "Mobile 1080p v2"),
                    ("Pokémon 3", "Mobile 1080p v2")]}
# One group for 720p and 1080p, WEB and Bluray alike: (id, member groups, member qualities).
# Resolution is then a format score (Res-720p), so it cannot outrank language.
HD_GROUP = (1010, "HD", ("WEB 720p", "WEB 1080p"), ("Bluray-720p", "Bluray-1080p"))
# HDTV sits below the group otherwise, and a better quality is an upgrade whatever
# its format score: Chainsaw Man's dual-audio files, labelled HDTV-1080p, were
# replaced by a -1300 German-dub AV1 pack (2026-11-09). Inside the group, only a
# higher format score replaces them.
HDTV_QUALITIES = ("HDTV-720p", "HDTV-1080p")
HD_PROFILES = {"radarr": ("Mobile 1080p", "Foreign 1080p"),
               "sonarr": ("Anime 1080p", "TV 1080p", "Foreign 1080p")}


def key(app):
    with open(f"/home/korn/media-stack/config/{app}/config.xml") as f:
        txt = f.read()
    return txt.split("<ApiKey>")[1].split("</ApiKey>")[0]


def call(app, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(f"http://127.0.0.1:{APPS[app]}{path}", data=data, method=method,
                               headers={"X-Api-Key": key(app), "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=90) as x:
        raw = x.read().decode()
        return json.loads(raw) if raw.strip() else None


def stage_cfs(apply):
    for app in APPS:
        live = {c["name"]: c for c in call(app, "GET", "/api/v3/customformat")}
        for name, specs in NEW_CFS.items():
            body = {"name": name, "includeCustomFormatWhenRenaming": False, "specifications": specs}
            cur = live.get(name)
            if cur and cur["specifications"] and all(
                    a["fields"][0]["value"] == b["fields"][0]["value"]
                    and a["negate"] == b["negate"] and a["required"] == b["required"]
                    for a, b in zip(sorted(cur["specifications"], key=lambda s: s["name"]),
                                    sorted(specs, key=lambda s: s["name"]))) \
                    and len(cur["specifications"]) == len(specs):
                print(f"  ok      {app} {name}")
                continue
            verb = "update" if cur else "create"
            print(f"  {verb:7} {app} {name}")
            if apply:
                if cur:
                    body["id"] = cur["id"]
                    call(app, "PUT", f"/api/v3/customformat/{cur['id']}", body)
                else:
                    call(app, "POST", "/api/v3/customformat", body)


def merge_groups(items):
    """Put WEB and Bluray, 720p and 1080p, in a single quality group.

    Ranked separately, quality outranks every custom format: whichever sits higher
    "upgrades" the other regardless of subs or audio (BD->WEB churn on DAIMA, then
    the reverse after the 10-15 flip), and a 1080p English dub beat a 720p original.
    Grouped, they tie on quality and the format score decides.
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


def stage_hdtv(apply):
    for app in APPS:
        for p in call(app, "GET", "/api/v3/qualityprofile"):
            if p["name"] not in HD_PROFILES[app]:
                continue
            p["items"], changed = absorb_hdtv(p["items"])
            print(f"  {'update' if changed else 'ok':7} {app} {p['name']}")
            if changed and apply:
                call(app, "PUT", f"/api/v3/qualityprofile/{p['id']}", p)


def v2_profile(src, name):
    p = json.loads(json.dumps(src))
    p.pop("id", None)
    p["name"] = name
    p["items"] = absorb_hdtv(merge_groups(p["items"]))[0]
    p["cutoff"] = HD_GROUP[0]
    p["minFormatScore"] = V2_MIN_FORMAT_SCORE
    p["cutoffFormatScore"] = V2_CUTOFF_FORMAT_SCORE
    for f in p["formatItems"]:
        f["score"] = V2_SCORES.get(f["name"], 0)
    return p


def ensure_tag(app, label, apply):
    tags = {t["label"]: t["id"] for t in call(app, "GET", "/api/v3/tag")}
    if label in tags:
        return tags[label]
    print(f"  create  {app} tag {label}")
    return call(app, "POST", "/api/v3/tag", {"label": label})["id"] if apply else -1


def stage_trial(apply):
    for app in APPS:
        tag = ensure_tag(app, TRIAL_TAG, apply)
        profiles = {p["name"]: p for p in call(app, "GET", "/api/v3/qualityprofile")}
        for src, dst in CLONES[app].items():
            body = v2_profile(profiles[src], dst)
            if dst in profiles:
                body["id"] = profiles[dst]["id"]
                print(f"  update  {app} profile {dst}")
                if apply:
                    call(app, "PUT", f"/api/v3/qualityprofile/{body['id']}", body)
            else:
                print(f"  create  {app} profile {dst} (from {src})")
                if apply:
                    call(app, "POST", "/api/v3/qualityprofile", body)
        profiles = {p["name"]: p for p in call(app, "GET", "/api/v3/qualityprofile")}

        # delay: raws wait up to DELAY_MINUTES; a release scoring >= DELAY_BYPASS_SCORE
        # (sub evidence or dual audio) grabs at once. bypassIfHighestQuality must be
        # off, or every 1080p raw would count as "highest quality" and skip the wait.
        delays = call(app, "GET", "/api/v3/delayprofile")
        want = {"enableUsenet": False, "enableTorrent": True, "preferredProtocol": "torrent",
                "usenetDelay": 0, "torrentDelay": DELAY_MINUTES,
                "bypassIfHighestQuality": False, "bypassIfAboveCustomFormatScore": True,
                "minimumCustomFormatScore": DELAY_BYPASS_SCORE, "tags": [tag]}
        cur = next((d for d in delays if tag in d.get("tags", [])), None)
        if cur:
            print(f"  update  {app} delay profile for {TRIAL_TAG}")
            if apply:
                call(app, "PUT", f"/api/v3/delayprofile/{cur['id']}", dict(cur, **want))
        else:
            print(f"  create  {app} delay profile for {TRIAL_TAG}: {DELAY_MINUTES} min, "
                  f"bypass at score >= {DELAY_BYPASS_SCORE}")
            if apply:
                call(app, "POST", "/api/v3/delayprofile", dict(want, order=1))

        items = call(app, "GET", "/api/v3/series" if app == "sonarr" else "/api/v3/movie")
        for prefix, prof in TRIAL[app]:
            for it in (i for i in items if i["title"].startswith(prefix)):
                pid = profiles.get(prof, {}).get("id")
                print(f"  assign  {app} {it['title']} -> {prof} + tag {TRIAL_TAG} "
                      f"(was profile {it['qualityProfileId']})")
                if apply:
                    it["qualityProfileId"] = pid
                    it["tags"] = sorted(set(it["tags"]) | {tag})
                    ep = "series" if app == "sonarr" else "movie"
                    call(app, "PUT", f"/api/v3/{ep}/{it['id']}", it)


# Tag the delay profile moves to at promotion; auto-tagging keeps it on every
# anime series (Sonarr) and JP/CN/KR-original film (Radarr).
PROMOTE_TAG = {"sonarr": "anime", "radarr": "jp-cn-kr"}


def stage_promote(apply):
    """Copy the trialled v2 clones over the live profiles, then retire the trial.

    The clone itself is copied (not recomputed from filter_policy), so production
    gets exactly what the trial ran. Order matters: overwrite the live profile,
    move trial members back onto it, and only then delete the now-unused clone.
    """
    for app in APPS:
        profiles = {p["name"]: p for p in call(app, "GET", "/api/v3/qualityprofile")}
        moves = {}
        for src, dst in CLONES[app].items():
            if dst not in profiles:
                print(f"  skip    {app} {dst} missing (already promoted?)")
                continue
            body = json.loads(json.dumps(profiles[dst]))
            body["id"], body["name"] = profiles[src]["id"], src
            print(f"  promote {app} {dst} -> {src} (id {body['id']})")
            if apply:
                call(app, "PUT", f"/api/v3/qualityprofile/{body['id']}", body)
            moves[profiles[dst]["id"]] = profiles[src]["id"]

        tags = {t["label"]: t["id"] for t in call(app, "GET", "/api/v3/tag")}
        trial_tag, new_tag = tags.get(TRIAL_TAG), tags[PROMOTE_TAG[app]]
        ep = "series" if app == "sonarr" else "movie"
        for it in call(app, "GET", f"/api/v3/{ep}"):
            if it["qualityProfileId"] in moves or trial_tag in it["tags"]:
                pid = moves.get(it["qualityProfileId"], it["qualityProfileId"])
                print(f"  return  {app} {it['title']} -> profile {pid}, drop tag {TRIAL_TAG}")
                if apply:
                    it["qualityProfileId"] = pid
                    it["tags"] = [t for t in it["tags"] if t != trial_tag]
                    call(app, "PUT", f"/api/v3/{ep}/{it['id']}", it)

        for d in call(app, "GET", "/api/v3/delayprofile"):
            if trial_tag in d.get("tags", []):
                print(f"  retag   {app} delay profile {d['id']}: {TRIAL_TAG} -> {PROMOTE_TAG[app]}")
                if apply:
                    call(app, "PUT", f"/api/v3/delayprofile/{d['id']}", dict(d, tags=[new_tag]))

        for old in moves:
            print(f"  delete  {app} profile {old}")
            if apply:
                call(app, "DELETE", f"/api/v3/qualityprofile/{old}")
        if trial_tag is not None:
            print(f"  delete  {app} tag {TRIAL_TAG}")
            if apply:
                call(app, "DELETE", f"/api/v3/tag/{trial_tag}")


ENGLISH = 1


def stage_scores(apply):
    """Re-write V2_SCORES into the live profiles (after a format is added or rescored)."""
    for app in APPS:
        for p in call(app, "GET", "/api/v3/qualityprofile"):
            if p["name"] not in CLONES[app]:
                continue
            want = scores_for(p["name"])
            diff = [(f["name"], f["score"], want.get(f["name"], 0)) for f in p["formatItems"]
                    if f["score"] != want.get(f["name"], 0)]
            for name, old, new in diff:
                print(f"  score   {app} {p['name']} / {name}: {old} -> {new}")
            if diff and apply:
                for f in p["formatItems"]:
                    f["score"] = want.get(f["name"], 0)
                call(app, "PUT", f"/api/v3/qualityprofile/{p['id']}", p)


def stage_foreign(apply):
    """Foreign 1080p profile, the `foreign` auto-tag, and the delay on that tag.

    Foreign-original titles want the English dub added whenever one appears, which
    needs a dual-audio cutoff. That cutoff cannot go on the shared profiles: an
    English film would then upgrade to any "DUAL ENG ITA" pack.
    """
    for app in APPS:
        tag = ensure_tag(app, FOREIGN_TAG, apply)
        src, dst = FOREIGN_PROFILE[app]
        profiles = {p["name"]: p for p in call(app, "GET", "/api/v3/qualityprofile")}
        body = json.loads(json.dumps(profiles[src]))
        body.pop("id")
        body["name"] = dst
        body["cutoffFormatScore"] = FOREIGN_CUTOFF_FORMAT_SCORE
        for f in body["formatItems"]:
            f["score"] = FOREIGN_SCORES.get(f["name"], 0)
        if dst in profiles:
            body["id"] = profiles[dst]["id"]
            print(f"  update  {app} profile {dst}")
            if apply:
                call(app, "PUT", f"/api/v3/qualityprofile/{body['id']}", body)
        else:
            print(f"  create  {app} profile {dst} (from {src}, cutoff score "
                  f"{FOREIGN_CUTOFF_FORMAT_SCORE})")
            if apply:
                call(app, "POST", "/api/v3/qualityprofile", body)

        specs = [{"name": "not English original", "implementation": "OriginalLanguageSpecification",
                  "negate": True, "required": True, "fields": [{"name": "value", "value": ENGLISH}]}]
        if app == "sonarr":   # anime keeps its own rule (original + subs at grab time)
            specs.append({"name": "not anime", "implementation": "SeriesTypeSpecification",
                          "negate": True, "required": True, "fields": [{"name": "value", "value": 2}]})
        rule = {"name": f"auto: {FOREIGN_TAG}", "removeTagsAutomatically": True,
                "tags": [tag], "specifications": specs}
        cur = next((r for r in call(app, "GET", "/api/v3/autotagging")
                    if r["name"] == rule["name"]), None)
        print(f"  {'update' if cur else 'create':7} {app} auto-tag rule {rule['name']}")
        if apply:
            if cur:
                call(app, "PUT", f"/api/v3/autotagging/{cur['id']}", dict(rule, id=cur["id"]))
            else:
                call(app, "POST", "/api/v3/autotagging", rule)

        # Raws wait, subbed/dual releases grab at once -- same rule as anime.
        for d in call(app, "GET", "/api/v3/delayprofile"):
            if d.get("torrentDelay") == DELAY_MINUTES and tag not in d["tags"] and d["tags"]:
                print(f"  retag   {app} delay profile {d['id']}: + {FOREIGN_TAG}")
                if apply:
                    call(app, "PUT", f"/api/v3/delayprofile/{d['id']}", dict(d, tags=d["tags"] + [tag]))


def _verify_imports():
    import importlib.util
    spec_ = importlib.util.spec_from_file_location(
        "verify_imports", "/home/korn/media-stack/scripts/verify-imports.py")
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
            print(f"  skip    {app}: run the foreign stage first")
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["cfs", "scores", "trial", "promote", "foreign", "assign",
                                          "hdtv"])
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    if not a.apply:
        print("=== DRY RUN (pass --apply) ===")
    {"cfs": stage_cfs, "scores": stage_scores, "trial": stage_trial, "promote": stage_promote,
     "foreign": stage_foreign, "assign": stage_assign,
     "hdtv": stage_hdtv}[a.stage](a.apply)


if __name__ == "__main__":
    main()
