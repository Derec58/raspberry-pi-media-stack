#!/usr/bin/env python3
"""Keep Jellyfin's Collections tab in step with Radarr's TMDB franchise data.

Jellyfin only builds a BoxSet when told to, and its own "add to collection" library
option makes one for every two-film pairing, burying the real franchises. Radarr
already knows which TMDB collection every movie belongs to, so this reads that and
builds a collection for each franchise worth one: 3+ films on TMDB, 2+ of them in
the library (both tunable in the config).

Some groupings have no TMDB collection or cross libraries -- Studio Ghibli, or an
anime series alongside its movies -- so jellyfin-collections.json also lists static
collections by TMDB movie id, TMDB collection id and TVDB series id. A TMDB
collection named by a static entry is left out of the automatic pass, so a franchise
never appears twice.

Add-only: members are never removed, so a hand-added item survives every run.
Dry run by default.
"""
import argparse, json, os, re, subprocess, sys, urllib.parse, urllib.request

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "jellyfin-collections.json")
JELLYFIN = "http://127.0.0.1:8096"
APPS = {"radarr": 7878, "sonarr": 8989}
_keys = {}


def key(app):
    if app not in _keys:
        if app == "jellyfin":
            # Jellyfin keeps API keys only in its database, which is root-owned.
            cmd = ["sudo", "python3", "-c",
                   "import sqlite3;print(sqlite3.connect('/var/lib/jellyfin/data/"
                   "jellyfin.db').execute('SELECT AccessToken FROM ApiKeys LIMIT 1')"
                   ".fetchone()[0])"]
        else:
            cmd = ["sudo", "grep", "-oP", "(?<=<ApiKey>)[^<]+",
                   f"/home/korn/media-stack/config/{app}/config.xml"]
        _keys[app] = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    return _keys[app]


def call(app, method, path, body=None, timeout=90):
    if app == "jellyfin":
        # ?api_key= is rejected with 401 on 10.11; the header form is required.
        url, headers = JELLYFIN + path, {"Authorization": f'MediaBrowser Token="{key(app)}"'}
    else:
        url, headers = f"http://127.0.0.1:{APPS[app]}{path}", {"X-Api-Key": key(app)}
    headers["Content-Type"] = "application/json"
    r = urllib.request.Request(url, method=method, headers=headers,
                               data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(r, timeout=timeout) as x:
        raw = x.read().decode()
        return json.loads(raw) if raw.strip() else None


def display_name(tmdb_title, renames):
    if tmdb_title in renames:
        return renames[tmdb_title]
    return re.sub(r"[\s:]*\bCollection$", "", tmdb_title).strip()


def wanted_collections(cfg, radarr_colls, movies, series):
    """[(name, tmdb collection id or None, existing boxset id or None, {item ids})]"""
    by_tmdb_coll = {c["tmdbId"]: c for c in radarr_colls}
    claimed = {t for s in cfg.get("static", []) for t in s.get("tmdb_collections", [])}
    out = []
    for s in cfg.get("static", []):
        ids = {movies[t] for t in s.get("movies", []) if t in movies}
        for t in s.get("tmdb_collections", []):
            ids |= {movies[m["tmdbId"]] for m in by_tmdb_coll.get(t, {}).get("movies", [])
                    if m["tmdbId"] in movies}
        ids |= {series[t] for t in s.get("series", []) if t in series}
        primary = (s.get("tmdb_collections") or [None])[0]
        out.append((s["name"], primary, s.get("id"), ids))
    auto = cfg.get("auto", {})
    min_films, min_owned = auto.get("min_films", 3), auto.get("min_owned", 2)
    for c in radarr_colls:
        if c["tmdbId"] in claimed or len(c["movies"]) < min_films:
            continue
        ids = {movies[m["tmdbId"]] for m in c["movies"] if m["tmdbId"] in movies}
        if len(ids) >= min_owned:
            out.append((display_name(c["title"], auto.get("rename", {})), c["tmdbId"], None, ids))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    args = ap.parse_args()

    if not os.path.exists(CONFIG_PATH):
        sys.exit(f"{os.path.basename(CONFIG_PATH)} not found; copy "
                 f"jellyfin-collections.example.json and edit it.")
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)

    radarr_colls = call("radarr", "GET", "/api/v3/collection")
    # Jellyfin 10.11 never drops items whose files are gone, even after their library
    # is deleted: the old Studio Ghibli library left 25 ghost movies sharing TMDB ids
    # with the real ones, and a collection built from them showed up empty. Search
    # only live libraries, and skip anything whose file no longer exists.
    items = []
    for lib in call("jellyfin", "GET", "/Library/VirtualFolders"):
        if lib.get("CollectionType") in ("movies", "tvshows"):
            items += call("jellyfin", "GET", f"/Items?ParentId={lib['ItemId']}&Recursive=true"
                          "&IncludeItemTypes=Movie,Series&Fields=ProviderIds,Path"
                          "&Limit=100000")["Items"]
    movies, series = {}, {}
    for i in items:
        if i.get("Path") and not os.path.exists(i["Path"]):
            continue
        p = i.get("ProviderIds") or {}
        if i["Type"] == "Movie" and p.get("Tmdb"):
            movies[int(p["Tmdb"])] = i["Id"]
        elif i["Type"] == "Series" and p.get("Tvdb"):
            series[int(p["Tvdb"])] = i["Id"]

    boxsets = call("jellyfin", "GET", "/Items?Recursive=true&IncludeItemTypes=BoxSet"
                   "&Fields=ProviderIds&Limit=10000")["Items"]
    by_id = {b["Id"]: b for b in boxsets}
    by_tmdb = {int(b["ProviderIds"]["Tmdb"]): b for b in boxsets
               if (b.get("ProviderIds") or {}).get("Tmdb")}
    by_name = {b["Name"].casefold(): b for b in boxsets}

    created = added = 0
    for name, tmdb_coll, fixed_id, ids in sorted(wanted_collections(cfg, radarr_colls,
                                                                    movies, series)):
        box = by_id.get(fixed_id) or by_tmdb.get(tmdb_coll) or by_name.get(name.casefold())
        if box is None:
            print(f"create  {name}: {len(ids)} items")
            created += 1
            if args.apply:
                r = call("jellyfin", "POST", "/Collections?" + urllib.parse.urlencode(
                    {"Name": name, "Ids": ",".join(sorted(ids))}))
                tag_boxset(r["Id"], name, tmdb_coll)
            continue
        have = {i["Id"] for i in call("jellyfin", "GET",
                                      f"/Items?ParentId={box['Id']}&Limit=10000")["Items"]}
        missing = ids - have
        if missing:
            print(f"add     {box['Name']}: +{len(missing)} (now {len(have)})")
            added += len(missing)
            if args.apply:
                call("jellyfin", "POST", f"/Collections/{box['Id']}/Items?Ids="
                     + ",".join(sorted(missing)))
    print(f"{'applied' if args.apply else 'dry run'}: {created} collections to create, "
          f"{added} items to add")


def tag_boxset(box_id, name, tmdb_coll):
    """Give a new BoxSet its TMDB id so a refresh pulls the franchise poster.

    The TMDb provider then also renames it to "Harry Potter Collection", so the
    name gets locked first.
    """
    user = call("jellyfin", "GET", "/Users")[0]["Id"]
    item = call("jellyfin", "GET", f"/Items/{box_id}?userId={user}")
    item["Name"] = name
    item["LockedFields"] = sorted(set((item.get("LockedFields") or []) + ["Name"]))
    if tmdb_coll:
        item.setdefault("ProviderIds", {})["Tmdb"] = str(tmdb_coll)
    call("jellyfin", "POST", f"/Items/{box_id}", item)
    call("jellyfin", "POST", f"/Items/{box_id}/Refresh?MetadataRefreshMode=FullRefresh"
         "&ImageRefreshMode=FullRefresh&ReplaceAllMetadata=false&ReplaceAllImages=false")


if __name__ == "__main__":
    main()
