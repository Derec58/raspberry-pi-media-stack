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
