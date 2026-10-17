#!/usr/bin/env python3
"""Keep Jellyfin's Collections tab in step with Radarr's TMDB franchise data.

Jellyfin only builds a BoxSet when told to, and its own "add to collection" library
option makes one for every two-film pairing, burying the real franchises. Radarr
already knows which TMDB collection every movie belongs to, so this reads that and
builds a collection for each franchise worth one: 3+ films on TMDB, 2+ of them in
the library (both tunable in the config), plus any TMDB collection listed in
auto.include and, with auto.complete_pairs, any two-film series owned in full.

Some groupings have no TMDB collection or cross libraries -- Studio Ghibli, an anime
series alongside its movies, a studio or a director -- so jellyfin-collections.json
also lists static collections. Members come from TMDB movie ids, TMDB collection ids,
TVDB series ids, and Jellyfin's own Studios / Director metadata. A TMDB collection
named in a static entry's tmdb_collections is left out of the automatic pass, so a
franchise never appears twice; one named in umbrella is pulled in without that, so
"Marvel Cinematic Universe" can hold the Avengers films while "Avengers" stays.

Add-only: members are never removed, so a hand-added item survives every run.
Dry run by default.
"""
import argparse, base64, json, os, re, subprocess, sys, time
import urllib.parse, urllib.request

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


def call(app, method, path, body=None, timeout=90, raw=False, content_type=None):
    if app == "jellyfin":
        # ?api_key= is rejected with 401 on 10.11; the header form is required.
        url, headers = JELLYFIN + path, {"Authorization": f'MediaBrowser Token="{key(app)}"'}
    else:
        url, headers = f"http://127.0.0.1:{APPS[app]}{path}", {"X-Api-Key": key(app)}
    headers["Content-Type"] = content_type or "application/json"
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode()
    r = urllib.request.Request(url, method=method, headers=headers, data=body)
    with urllib.request.urlopen(r, timeout=timeout) as x:
        data = x.read()
        if raw:
            return data, x.headers.get("Content-Type", "image/jpeg")
        return json.loads(data) if data.strip() else None


def display_name(tmdb_title, renames):
    if tmdb_title in renames:
        return renames[tmdb_title]
    return re.sub(r"[\s:]*\bCollection$", "", tmdb_title).strip()


def wanted_collections(cfg, radarr_colls, lib):
    """[(name, tmdb collection id or None, static entry or None, {item ids})]"""
    movies, series = lib["movies"], lib["series"]
    by_tmdb_coll = {c["tmdbId"]: c for c in radarr_colls}

    def owned(coll_id):
        return {movies[m["tmdbId"]] for m in by_tmdb_coll.get(coll_id, {}).get("movies", [])
                if m["tmdbId"] in movies}

    claimed = {t for s in cfg.get("static", []) for t in s.get("tmdb_collections", [])}
    out = []
    for s in cfg.get("static", []):
        ids = {movies[t] for t in s.get("movies", []) if t in movies}
        for t in s.get("tmdb_collections", []) + s.get("umbrella", []):
            ids |= owned(t)
        ids |= {series[t] for t in s.get("series", []) if t in series}
        for name in s.get("studios", []):
            ids |= lib["by_studio"].get(name.casefold(), set())
        for name in s.get("people", []):
            ids |= lib["by_director"].get(name.casefold(), set())
        ids -= {movies[t] for t in s.get("exclude", []) if t in movies}
        primary = (s.get("tmdb_collections") or [None])[0]
        out.append((s["name"], primary, s, ids))

    auto = cfg.get("auto", {})
    min_films, min_owned = auto.get("min_films", 3), auto.get("min_owned", 2)
    include = set(auto.get("include", []))
    for c in radarr_colls:
        if c["tmdbId"] in claimed:
            continue
        ids, films = owned(c["tmdbId"]), len(c["movies"])
        if (c["tmdbId"] in include and ids
                or films >= min_films and len(ids) >= min_owned
                or auto.get("complete_pairs") and films == 2 and len(ids) == 2):
            out.append((display_name(c["title"], auto.get("rename", {})), c["tmdbId"],
                        None, ids))
    return out


def load_library():
    # Jellyfin 10.11 never drops items whose files are gone, even after their library
    # is deleted: the old Studio Ghibli library left 25 ghost movies sharing TMDB ids
    # with the real ones, and a collection built from them showed up empty. Search
    # only live libraries, and skip anything whose file no longer exists.
    # CollapseBoxSetItems=false: by default a library listing returns a BoxSet in
    # place of its movies, so every film already in a collection would vanish here.
    items = []
    for lib in call("jellyfin", "GET", "/Library/VirtualFolders"):
        if lib.get("CollectionType") in ("movies", "tvshows"):
            items += call("jellyfin", "GET", f"/Items?ParentId={lib['ItemId']}&Recursive=true"
                          "&IncludeItemTypes=Movie,Series&Fields=ProviderIds,Path,Studios,People"
                          "&CollapseBoxSetItems=false&Limit=100000", timeout=300)["Items"]
    out = {"movies": {}, "series": {}, "by_studio": {}, "by_director": {}, "names": {}}
    for i in items:
        if i.get("Path") and not os.path.exists(i["Path"]):
            continue
        p = i.get("ProviderIds") or {}
        if i["Type"] == "Movie" and p.get("Tmdb"):
            out["movies"][int(p["Tmdb"])] = i["Id"]
        elif i["Type"] == "Series" and p.get("Tvdb"):
            out["series"][int(p["Tvdb"])] = i["Id"]
        else:
            continue
        out["names"][i["Id"]] = i["Name"]
        if i["Type"] == "Movie":
            for s in i.get("Studios") or []:
                out["by_studio"].setdefault(s["Name"].casefold(), set()).add(i["Id"])
            for person in i.get("People") or []:
                if person.get("Type") == "Director":
                    out["by_director"].setdefault(person["Name"].casefold(), set()).add(i["Id"])
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="list the members of every collection that would change")
    args = ap.parse_args()

    if not os.path.exists(CONFIG_PATH):
        sys.exit(f"{os.path.basename(CONFIG_PATH)} not found; copy "
                 f"jellyfin-collections.example.json and edit it.")
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)

    radarr_colls = call("radarr", "GET", "/api/v3/collection")
    lib = load_library()

    boxsets = call("jellyfin", "GET", "/Items?Recursive=true&IncludeItemTypes=BoxSet"
                   "&Fields=ProviderIds&Limit=10000")["Items"]
    by_id = {b["Id"]: b for b in boxsets}
    by_tmdb = {int(b["ProviderIds"]["Tmdb"]): b for b in boxsets
               if (b.get("ProviderIds") or {}).get("Tmdb")}
    by_name = {b["Name"].casefold(): b for b in boxsets}

    created = added = images = 0
    for name, tmdb_coll, static, ids in sorted(wanted_collections(cfg, radarr_colls, lib),
                                               key=lambda w: w[0]):
        static = static or {}
        box = (by_id.get(static.get("id")) or by_tmdb.get(tmdb_coll)
               or by_name.get(name.casefold()))
        if not ids:
            continue
        if box is None:
            print(f"create  {name}: {len(ids)} items")
            show(args, lib, ids)
            created += 1
            if args.apply:
                r = call("jellyfin", "POST", "/Collections?" + urllib.parse.urlencode(
                    {"Name": name, "Ids": ",".join(sorted(ids))}))
                tag_boxset(r["Id"], name, tmdb_coll)
                if static.get("image_from"):
                    images += set_image(r["Id"], static["image_from"], lib)
            continue
        # Without a userId, listing a BoxSet's children returns nothing at all.
        have = {i["Id"] for i in call("jellyfin", "GET", f"/Items?ParentId={box['Id']}"
                                      f"&userId={admin_user()}&Limit=10000")["Items"]}
        missing = ids - have
        if missing:
            print(f"add     {box['Name']}: +{len(missing)} (now {len(have)})")
            show(args, lib, missing)
            added += len(missing)
            if args.apply:
                call("jellyfin", "POST", f"/Collections/{box['Id']}/Items?Ids="
                     + ",".join(sorted(missing)))
        # A set with no TMDB collection never gets a poster on its own, and a few TMDB
        # collections have none either; borrow one from a studio, person or member.
        tags = box.get("ImageTags") or {}
        if "Primary" not in tags:
            source = static.get("image_from") or {"item": sorted(have or ids)[0]}
            print(f"image   {box['Name']}: from {source}")
            if args.apply:
                images += set_image(box["Id"], source, lib)
        # Studios only carry landscape logos, which a portrait poster would crop, so
        # those go on the Thumb used by landscape card views instead.
        if static.get("thumb_from") and "Thumb" not in tags:
            print(f"thumb   {box['Name']}: from {static['thumb_from']}")
            if args.apply:
                images += set_image(box["Id"], static["thumb_from"], lib, "Thumb")
    print(f"{'applied' if args.apply else 'dry run'}: {created} collections to create, "
          f"{added} items to add, {images} posters set")


def admin_user():
    if "admin" not in _keys:
        _keys["admin"] = next(u["Id"] for u in call("jellyfin", "GET", "/Users")
                              if u["Policy"]["IsAdministrator"])
    return _keys["admin"]


def show(args, lib, ids):
    if args.verbose:
        for n in sorted(lib["names"].get(i, i) for i in ids):
            print(f"          {n}")


def set_image(box_id, source, lib, image_type="Primary"):
    """Copy one image of a studio, person, movie or item onto a BoxSet."""
    if "studio" in source:
        src = call("jellyfin", "GET", "/Studios/" + urllib.parse.quote(source["studio"]))["Id"]
    elif "person" in source:
        src = call("jellyfin", "GET", "/Persons/" + urllib.parse.quote(source["person"]))["Id"]
    elif "movie" in source:
        src = lib["movies"].get(source["movie"])
    else:
        src = source["item"]
    try:
        data, ctype = call("jellyfin", "GET", f"/Items/{src}/Images/{image_type}", raw=True)
    except Exception as e:
        print(f"          no image for {source}: {e}")
        return 0
    # Jellyfin's image upload takes the file base64-encoded, not as raw bytes.
    call("jellyfin", "POST", f"/Items/{box_id}/Images/{image_type}",
         base64.b64encode(data), content_type=ctype.split(";")[0])
    return 1


def tag_boxset(box_id, name, tmdb_coll):
    """Give a new BoxSet its TMDB id so a refresh pulls the franchise poster.

    The TMDb provider then also renames it to "Harry Potter Collection", so the
    name gets locked first.
    """
    user = admin_user()
    for attempt in range(3):
        item = call("jellyfin", "GET", f"/Items/{box_id}?userId={user}")
        item["Name"] = name
        item["LockedFields"] = sorted(set((item.get("LockedFields") or []) + ["Name"]))
        if tmdb_coll:
            item.setdefault("ProviderIds", {})["Tmdb"] = str(tmdb_coll)
        # Straight after a create Jellyfin may still be writing collection.xml, and
        # the save then fails with "being used by another process".
        time.sleep(2)
        call("jellyfin", "POST", f"/Items/{box_id}", item)
        saved = call("jellyfin", "GET", f"/Items/{box_id}?userId={user}")
        if "Name" in (saved.get("LockedFields") or []):
            break
    if tmdb_coll:
        call("jellyfin", "POST", f"/Items/{box_id}/Refresh?MetadataRefreshMode=FullRefresh"
             "&ImageRefreshMode=FullRefresh&ReplaceAllMetadata=false&ReplaceAllImages=false")


if __name__ == "__main__":
    main()
