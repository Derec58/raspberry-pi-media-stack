"""Release-filter policy v2: custom format definitions and scores, in one place.

replay-filters.py scores history against this, the promote step writes it into
the profiles, and audit-filters.py checks the live config against it.

The preference order this encodes (agreed 2026-11-01):

    original audio + English dub (dual)   500  (+250 more when subs are tagged)
    original audio + English subs         250
    original audio, nothing tagged          0  verify-imports.py checks the file
    original audio, known raw / no subs  -500  upgraded automatically later
    English dub only, foreign original   -800  last resort
    third-language dub                 -10000  never

Scores are deliberately coarse. Sonarr and Radarr rank quality, then format
score, then indexer priority, and only then seeders (in log10 buckets). Every
small modifier breaks a tie before seeders are consulted, so the -50/-100 audio
tweaks are gone. Within a tier the healthiest swarm now wins.

COMMON TWEAKS (edit here, then `apply-filter-policy.py install --apply` and
`audit-filters.py`):

    Smaller or larger files     MAX_MB_PER_MIN (110 = ~13 GB for a 2 h 1080p film)
    Prefer the English dub      raise "Dub-Only" from -800 to, say, 300 in V2_SCORES
    HEVC is fine (TV apps only) set "HEVC-x265" / "HEVC-10bit" to 0
    Fewer dead torrents         MIN_SEEDERS (3); higher skips thin swarms entirely
    No raw-release wait         DELAY_MINUTES = 0
    Never grab a format         score it -10000 (anything below V2_MIN_FORMAT_SCORE)
"""

TITLE = "ReleaseTitleSpecification"


def spec(name, value, required=False, negate=False, implementation=TITLE, **extra):
    fields = [{"name": "value", "value": value}] + [{"name": k, "value": v} for k, v in extra.items()]
    return {"name": name, "implementation": implementation, "negate": negate,
            "required": required, "fields": fields}


ORIGINAL_LANGUAGE = -2   # LanguageSpecification: the item's own original language


# .NET regex. Specs that are not required are OR'd; required ones are AND'd.

# Any sign a release carries subtitles. ToonsHub filenames say "MSubs", Erai says
# "Multiple Subtitle", ToonsHub titles say "(Multi-Subs)".
SUB_TAG = (r"(?i)multi[ ._-]?subs?|\b[em]?subs?\b|\besub\b|\bsrt\b"
           r"|multiple[ ._-]?subtitles?")
# JPN-ENG / ENG-JPN is a dual-audio tag, not a raw.
JPN_ALONE = r"(?i)(?<!ENG[ ._-])\bJPN\b(?![ ._-]ENG\b)"

# Formats from policy v1, unchanged in v2: codec, HDR, and fake-release detection.
BASE_CFS = {
    'HDR-or-DV': [
        spec('HDR-or-DV', r'(?i)hdr10|hdr\b|dolby.?vision|dovi|\bdv\b|hlg', required=True),
    ],
    'VC1': [
        spec('VC1', r'(?i)\b(vc[\s._-]?1|wmv3?|windows[\s._-]?media)\b', required=True),
    ],
    'Hardcoded-Subs': [
        spec('Hardcoded-Subs', r'(?i)\b(HC|HARDSUB(BED)?|KORSUB|HARD.?CODED)\b', required=True),
    ],
    'Multi-File-Bundle': [
        spec('Multi-File-Bundle', r'(?i)(\+\s*Extras|\bExtras\b|\bTrilogy\b|\bDuology\b|\bQuadrilogy\b|\bCollection\b|\bComplete\.?(Series|Season|Collection)\b|\bBoxset\b)', required=True),
    ],
    'Non-Latin-Title': [
        spec('Non-Latin-Title', '[\u0400-\u04ff\u4e00-\u9fff\u3040-\u30ff\u0600-\u06ff]', required=True),
    ],
    'Cam-Laundered': [
        spec('Cam-Laundered', r'(?i)\b(HDTS|HDCAM|TELESYNC|TELECINE|\bTS\b|\bCAM\b|WORKPRINT|SCREENER|DVDSCR)\b', required=True),
    ],
    'Upscaled': [
        spec('Upscaled', r'(?i)\b(UPSCALE[DS]?|AI.?UPSCALE|RIFE|TOPAZ)\b', required=True),
    ],
    'Sample': [
        spec('Sample', r'(?i)\bsample\b', required=True),
    ],
    'Audio-Description': [
        spec('Audio-Description', r'(?i)(\baudio.?description\b|\bdescriptive.?audio\b|\bnarrated\b|\bwith.?AD\b|\bAD\..*\bWEB)', required=True),
    ],
    '3D-or-SBS': [
        spec('3D-or-SBS', r'(?i)\b(3D|HSBS|H-?SBS|SBS|HOU|H-?OU|Half-?OU|Anaglyph)\b', required=True),
    ],
    'HEVC-x265': [
        spec('HEVC-x265', r'(?i)\b(x\.?265|h[\s._-]?265|hevc)\b', required=True),
    ],
    'HEVC-10bit': [
        spec('HEVC-10bit', r'(?i)(?=.*\b(x\.?265|h[\s._-]?265|hevc)\b)(?=.*\b10[\s._-]?bits?\b)', required=True),
    ],
    'AV1': [
        spec('AV1', r'\bAV1\b', required=True),
    ],
    'Hi10P': [
        spec('Hi10P', r'(?i)\bHi10P?\b|10.?bit.*[hx].?264', required=True),
    ],
    'Chinese Audio': [
        spec('Chinese Audio', r'(?i)\bCHI\b|\bMandarin\b|\bCHS\b|\bCHT\b|\bCantonese\b', required=True),
        spec('Language is Chinese', 10, required=True, implementation='LanguageSpecification', exceptLanguage=False),
        spec('Language is Original', -2, required=True, implementation='LanguageSpecification', exceptLanguage=False),
    ],
}

NEW_CFS = {
    # Positive evidence of English subtitles. Replaces Multi-Subs + Text-Subs-Likely.
    "Eng-Sub-Evidence": [
        spec("sub tag", SUB_TAG),
        spec("subbing group", r"(?i)^\[(SubsPlease|Erai-raws|VARYG)\]|-VARYG\b"),
        spec("streaming WEB-DL",
             r"(?i)\b(AMZN|NF|DSNP|HMAX|MAX|ATVP|PCOK|HULU|CR|iQ)\b.*\bWEB[ ._-]?DL\b"),
    ],
    # Known raws and foreign-subbed releases. -750 cancels a streaming +250.
    # Absorbs No-English-Subs (Japanese Sub / SUBFRENCH / VOSTFR).
    "Raw-Release": [
        spec("raw tag",
             r"(?i)\bYT[ ._-]WEB|\bRAW\b|\bJapanese[ ._-]?Subs?\b|\bSUBFRENCH\b|\bVOSTFR\b"),
    ],
    # "JPN" names the audio. With no sub tag beside it, it is a raw (Beerus E04's
    # file was AMZN.WEB-DL.JPN...-ToonsHub). With "MSubs" beside it, it is fine.
    "JPN-Unsubbed": [
        spec("JPN audio", JPN_ALONE, required=True),
        spec("no sub tag", SUB_TAG, required=True, negate=True),
    ],
    # ToonsHub posts both raws and subbed copies. Only "(Multi-Subs)" ones have English.
    "ToonsHub-Unsubbed": [
        spec("ToonsHub", r"(?i)\[ToonsHub\]|-ToonsHub\b", required=True),
        spec("no sub tag", SUB_TAG, required=True, negate=True),
    ],
    # Third-language dub REPLACING the original. The v1 format also fired on
    # multi-audio packs that merely list Hindi beside Japanese and English
    # (Super Hero, Monster House), hard-rejecting releases we wanted.
    "Foreign-Dub-Only-v2": [
        # "GERMAN.Dubbed.DL" = German + original, no English (Chainsaw Man, 2026-11-09).
        spec("foreign dub",
             r"(?i)\b(TRUEFRENCH|VFF|VFQ|iTALiAN|ITA\.AC3|RUS|HINDI|TAMIL|TELUGU"
             r"|GERMAN[ ._-](Dubbed[ ._-])?DL"
             r"|DUBBED\.(SPA|FRE|GER|ITA))\b", required=True),
        spec("not multi-audio",
             r"(?i)\bDual[ ._-]?Audio\b|\bMulti[ ._-]?Audio\b|\bMULTi\b(?![ ._-]?subs?)"
             r"|\bEnglish\b|\bENG\b|\bJapanese\b|\bJPN\b", required=True, negate=True),
    ],
    # English dub with no original track. Replaces English Audio, which rewarded it.
    "Dub-Only": [
        spec("dub tag", r"(?i)\bDUBBED\b|\bENG(LISH)?[ ._-]?DUB\b", required=True),
        spec("not dual", r"(?i)\bDual[ ._-]?Audio\b|\bDUAL\b|\bMULTi\b(?![ ._-]?subs?)",
             required=True, negate=True),
    ],
    # 720p and 1080p share one quality group, so resolution is scored instead of
    # ranked: language decides first. -300 is the only band that works both ways:
    # it must exceed 250 so a 720p subbed file (-50) stays below cutoff and still
    # upgrades to 1080p subbed, and stay under 500 so a 720p original (-300) beats
    # a 1080p English dub (-800). Cost: 1080p subbed (250) beats 720p dual (200).
    "Res-720p": [
        spec("720p", 720, required=True, implementation="ResolutionSpecification"),
    ],
    # Dual Audio plus the MULTi audio tag (but not MULTi-Subs).
    "Dual-Audio-v2": [
        spec("dual", r"(?i)\bDual[ ._-]?Audio\b|\bDUAL\b|\bMULTi\b(?![ ._-]?subs?)"
                     r"|\bMulti[ ._-]?Audio\b|\bJPN[ ._-]ENG\b|\bENG[ ._-]JPN\b"),
    ],
    # A dual pack of English plus a THIRD language, without the original: "Ne Zha
    # DUAL ENG ITA" scored +500 and would have replaced a Mandarin file. An Italian
    # film's ENG/ITA dual keeps its bonus (Italian is its original), and a bare
    # "DUAL" naming no languages (Birdboy) is not touched.
    "Dual-Wrong-Language": [
        spec("dual", r"(?i)\bDual[ ._-]?Audio\b|\bDUAL\b|\bMULTi\b(?![ ._-]?subs?)"
                     r"|\bMulti[ ._-]?Audio\b", required=True),
        spec("third language", r"(?i)\b(ITA|iTALiAN|GER|GERMAN|FRE|FRENCH|VFF|RUS|RUSSIAN"
                               r"|HIN|HINDI|TAMIL|TELUGU|POL|POLISH|TUR|TURKISH)\b", required=True),
        spec("original missing", ORIGINAL_LANGUAGE, required=True, negate=True,
             implementation="LanguageSpecification", exceptLanguage=False),
    ],
    # A dual pack whose second track is a third language, original present: on an
    # English film "Dual Audio Hindi ORG ... English" is English + Hindi, and the
    # +500 picked those packs (thin, fake-seeded swarms) over plain English
    # BluRays -- Paddington stalled twice on them (2026-11-25). Scored -500 only on
    # the English-original profiles, cancelling the dual bonus there; Foreign and
    # Anime keep 0 (Italian film ENG/ITA, anime JP/EN/Hindi multi-packs).
    "Dual-Extra-Language": [
        spec("dual", r"(?i)\bDual[ ._-]?Audio\b|\bDUAL\b|\bMULTi\b(?![ ._-]?subs?)"
                     r"|\bMulti[ ._-]?Audio\b", required=True),
        spec("third language", r"(?i)\b(ITA|iTALiAN|GER|GERMAN|FRE|FRENCH|VFF|RUS|RUSSIAN"
                               r"|HIN|HINDI|TAMIL|TELUGU|POL|POLISH|TUR|TURKISH)\b", required=True),
    ],
    # Same idea without a dual tag: "1080p WEBMux ITA ENG Subs" (Daredevil
    # 2026-11-25, 30-day swarms). Stacks with Dual-Extra-Language, so any
    # extra-language pack lands at -500 on the English-original profiles.
    "Extra-Language": [
        spec("third language", r"(?i)\b(ITA|iTALiAN|GER|GERMAN|FRE|FRENCH|VFF|RUS|RUSSIAN"
                               r"|POL|POLISH|TUR|TURKISH)\b", required=True),
        spec("not dual", r"(?i)\bDual[ ._-]?Audio\b|\bDUAL\b|\bMULTi\b(?![ ._-]?subs?)"
                         r"|\bMulti[ ._-]?Audio\b", required=True, negate=True),
    ],
    # Indian-language audio in any form, dual packs included. Only English, Japanese,
    # Chinese and Spanish matter (user, 2026-11-25), and Hindi dual packs were the
    # ones with fake-seeded dead swarms. Hard reject; this supersedes the v2 note
    # above about keeping JP+EN+Hindi multi-packs.
    "Indic-Language": [
        spec("indic", r"(?i)\b(HINDI|HIN|TAMIL|TELUGU|MALAYALAM|KANNADA|BENGALI|PUNJABI|MARATHI)\b"),
    ],
    # A bare DUAL / MULTi names no languages, and the scene uses it for any pair:
    # French groups' MULTi is French + original (The Secret Agent "MULTI ... -LOST"),
    # "DuaL-TURKO" is Turkish + original. Only English + original is wanted, so the
    # +500 needs English evidence: an ENG/English token, the anime "Dual Audio"
    # convention (JP + EN), or a streaming Multi-Audio/Multi-Dub. -400 leaves an
    # unverified dual at +100: above an unlabelled original, below original + subs.
    "Dual-Unverified": [
        spec("bare dual tag", r"(?i)\bDUAL\b(?![ ._-]?Audio)|\bMULTi\b(?![ ._-]?(subs?|Audio|Dub))",
             required=True),
        spec("no English evidence",
             r"(?i)\bENG\b|\bEnglish\b|\bEN\b|\bDual[ ._-]?Audio\b|\bMulti[ ._-]?(Audio|Dub)\b",
             required=True, negate=True),
    ],
}

# Everything `install` creates. Formats retired in v2 (scored 0 below) are left out:
# a fresh install has no use for them.
ALL_CFS = {**BASE_CFS, **NEW_CFS}

HARD_REJECT = ["HDR-or-DV", "VC1", "Hardcoded-Subs", "Multi-File-Bundle", "Foreign-Dub-Only-v2",
               "Non-Latin-Title", "Indic-Language", "Cam-Laundered", "Upscaled", "Sample", "Audio-Description",
               "3D-or-SBS"]

V2_SCORES = {
    "Dual-Audio-v2": 500,
    "Eng-Sub-Evidence": 250,
    # Only needs to beat an untagged copy. At 250 a "CHI ESub" release tied dual audio.
    "Chinese Audio": 100,
    "Raw-Release": -750,
    "JPN-Unsubbed": -750,
    "ToonsHub-Unsubbed": -750,
    "Dub-Only": -800,
    "Res-720p": -300,
    "Dual-Wrong-Language": -1000,
    "Dual-Unverified": -400,
    "Dual-Extra-Language": -500,
    "Extra-Language": -500,
    "HEVC-x265": -300,
    "HEVC-10bit": -150,
    "AV1": -500,
    "Hi10P": -500,
    **{n: -10000 for n in HARD_REJECT},
    # retired: kept in the apps for history, scored 0
    "Dual Audio": 0, "English Audio": 0, "Multi-Subs": 0, "Text-Subs-Likely": 0,
    "No-English-Subs": 0, "Opus Audio": 0, "Lossless-Audio": 0, "Foreign-Dub-Only": 0,
}

# Only the -10000 hard rejects are refused. Raw penalties stack (a ToonsHub YT raw
# hits three formats, -2250), and a raw is still the agreed fallback.
V2_MIN_FORMAT_SCORE = -5000
V2_CUTOFF_FORMAT_SCORE = 0
DELAY_MINUTES = 120
DELAY_BYPASS_SCORE = 250
MIN_SEEDERS = 3
INDEXER_PRIORITY = 25
ANIME_INDEXERS = ("Nyaa.si", "Tokyo Toshokan", "SubsPlease", "Anime Tosho", "Bangumi Moe")


# Foreign-original movies and non-anime series ("Foreign 1080p"). The user wants
# the English dub added whenever one appears, so the cutoff is dual audio (500)
# and the dub outranks the codec: dual HEVC 10-bit (500-150 = 350) replaces
# original + subs x264 (250). HEVC direct-plays on the TV and phone apps; only
# browsers transcode it. AV1/Hi10P stay at -500, which almost nothing decodes.
FOREIGN_SCORES = dict(V2_SCORES, **{"HEVC-x265": -100, "HEVC-10bit": -50,
                                    "Dual-Extra-Language": 0, "Extra-Language": 0})
FOREIGN_CUTOFF_FORMAT_SCORE = 500
FOREIGN_PROFILE = {"radarr": ("Mobile 1080p", "Foreign 1080p"),
                   "sonarr": ("TV 1080p", "Foreign 1080p")}
FOREIGN_TAG = "foreign"


# Per-profile deviations from V2_SCORES (the Foreign profile uses FOREIGN_SCORES).
PROFILE_SCORES = {"Anime 1080p": dict(V2_SCORES, **{"Dual-Extra-Language": 0,
                                                     "Extra-Language": 0}),
                  "Foreign 1080p": FOREIGN_SCORES}


def scores_for(profile):
    return PROFILE_SCORES.get(profile, V2_SCORES)


def v2_score(cf_names, scores=V2_SCORES):
    return sum(scores.get(n, 0) for n in cf_names)


# ---- the rest of the setup `apply-filter-policy.py install` writes ----------

# Quality profiles per app. Foreign 1080p is derived from the first entry's app
# (FOREIGN_PROFILE); Anime 1080p differs from TV 1080p only in PROFILE_SCORES.
PROFILES = {"radarr": ("Mobile 1080p", "Foreign 1080p"),
            "sonarr": ("Anime 1080p", "TV 1080p", "Foreign 1080p")}

# File size limits, in MB per minute of runtime (the apps multiply by runtime, so a
# cap is a constant bitrate: MB/min x 8 / 60 = Mbps). The ONE knob is
# MAX_MB_PER_MIN; every ceiling and preferred size below scales with it:
#
#     MAX_MB_PER_MIN    2 h 1080p film    bitrate
#          60             ~7 GB           8 Mbps
#         110            ~13 GB          14.7 Mbps   (default; direct-plays on a Pi 5)
#         200            ~24 GB          26.7 Mbps
#
# A 50 GB 1080p file is a Remux (~55 Mbps); Remux and 2160p are not in any profile,
# so they are refused whatever this is set to.
MAX_MB_PER_MIN = 110
_BASE_MAX = 110   # the value the table below was written against


def _size(lo, pref, hi):
    k = MAX_MB_PER_MIN / _BASE_MAX
    hi = round(hi * k)
    return (lo, min(round(pref * k), hi), hi)


# (min, preferred, max) at the default; min floors reject low-bitrate rips and do not scale.
SIZES = {
    "radarr": {q: _size(*v) for q, v in {
        "HDTV-720p": (0, 95, 100), "WEBDL-720p": (0, 95, 100), "WEBRip-720p": (0, 95, 100),
        "Bluray-720p": (0, 95, 100), "HDTV-1080p": (0, 95, 100),
        "WEBDL-1080p": (20, 95, 100), "WEBRip-1080p": (20, 95, 100),
        "Bluray-1080p": (20, 95, 110), "Remux-1080p": (0, 95, 110)}.items()},
    "sonarr": {q: _size(*v) for q, v in {
        "HDTV-720p": (3, 95, 125), "WEBRip-720p": (3, 95, 130), "WEBDL-720p": (3, 95, 130),
        "Bluray-720p": (4, 95, 130), "HDTV-1080p": (4, 95, 110),
        "WEBRip-1080p": (4, 95, 110), "WEBDL-1080p": (4, 95, 110),
        "Bluray-1080p": (4, 95, 110), "Bluray-1080p Remux": (35, 95, 110)}.items()},
}

# Tags and the auto-tagging rules that apply them. Language ids: 1 English,
# 8 Japanese, 10 Chinese, 21 Korean; Sonarr series type 2 = Anime.
ANIME_TAG = {"sonarr": "anime", "radarr": "jp-cn-kr"}   # anime indexers + delay profile
AUTOTAGS = {
    "radarr": [{"name": "auto: jp-cn-kr", "tag": "jp-cn-kr", "specifications": [
        {"name": n, "implementation": "OriginalLanguageSpecification", "negate": False,
         "required": False, "fields": [{"name": "value", "value": v}]}
        for n, v in (("Japanese", 8), ("Chinese", 10), ("Korean", 21))]}],
    "sonarr": [{"name": "auto: anime", "tag": "anime", "specifications": [
        {"name": "series type anime", "implementation": "SeriesTypeSpecification",
         "negate": False, "required": False, "fields": [{"name": "value", "value": 2}]}]}],
}
# (auto: foreign is built by the install from FOREIGN_TAG.)

# Release titles refused outright, as one release profile per app. Short terms must
# be /\bregex\b/: a bare "TS" is a substring match and rejected "Jujutsu".
IGNORED_TERMS = {
    "radarr": ("Block fakes (exe/archives)", [".exe", r"/\.(zip|rar|7z|iso)\b/i"]),
    "sonarr": ("Anime Preferred", [r"/\bCAM\b/", r"/\bTS\b/", "3D", "HDCAM", "HDTS", "TELESYNC",
                                   "TELECINE", "WORKPRINT", "KORSUB", ".exe", "password",
                                   r"/\.(zip|rar|7z|iso)\b/i"]),
}

# qBittorrent never downloads these files, even inside a wanted torrent. Sent to
# the Web API one pattern per line: comma-separated it stores ONE pattern that
# matches nothing (the filter was silently off 2026-11-08 to 11-10).
QBIT_EXCLUDED = ["*.exe", "*.bat", "*.cmd", "*.com", "*.scr", "*.pif", "*.lnk", "*.msi",
                 "*.ps1", "*.vbs", "*.vbe", "*.js", "*.jse", "*.wsf", "*.wsh", "*.hta",
                 "*.cpl", "*.reg", "*.jar", "*.apk", "*.zip", "*.rar", "*.7z", "*.iso"]
QBIT_URL = "http://127.0.0.1:8080"   # reached from inside the gluetun container

# Prowlarr app sync profile that carries MIN_SEEDERS (set it here, not in the
# apps: Prowlarr re-syncs and overwrites the per-app value).
PROWLARR_APP_PROFILE = "Standard"

# Radarr's built-in profiles still allow Remux and 4K on a fresh install. A request
# that lands on one (Seerr's default can be "Any") is how a 50 GB file gets in, so
# these qualities are switched off there too.
BANNED_QUALITIES = {"Any": {"Remux-1080p", "Remux-2160p", "Bluray-2160p", "BR-DISK",
                            "HDTV-2160p", "WEBDL-2160p", "WEBRip-2160p"},
                    "HD-1080p": {"Remux-1080p"},
                    "HD - 720p/1080p": {"Remux-1080p"},
                    "Mobile 1080p": {"Remux-1080p", "Remux-2160p", "Bluray-2160p"}}

MEDIA_MANAGEMENT = {"importExtraFiles": False, "recycleBin": "/data/.recyclebin"}
