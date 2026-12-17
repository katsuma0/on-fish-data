"""Pure, unit-tested normalisation helpers (no I/O)."""
from __future__ import annotations

import re

import pandas as pd

# ---------------------------------------------------------------------------
# Waterbody Location Identifier (LID): UTM zone - easting/100 - northing/100
# ---------------------------------------------------------------------------
LID_RE = re.compile(r"^(\d{2})\D*(\d{4})\D*(\d{5})$")
_NULLS = {"", "none", "nan", "null", "n/a", "na", "unknown", "<na>"}


def is_null(value) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip().casefold() in _NULLS


def normalize_lid(value) -> str | None:
    """Return a canonical 'ZZ-EEEE-NNNNN' identifier or None if unusable.

    Accepts stray whitespace and missing/odd separators ('17 6778 50060',
    '176778-50060'); rejects anything that is not 11 digits in a 2-4-5 pattern
    or whose UTM zone is outside Ontario (15-18).
    """
    if is_null(value):
        return None
    m = LID_RE.match(str(value).strip())
    if not m:
        return None
    zone, easting, northing = m.groups()
    if not 15 <= int(zone) <= 18:
        return None
    return f"{zone}-{easting}-{northing}"


# ---------------------------------------------------------------------------
# Species names
# ---------------------------------------------------------------------------
# casefolded raw spelling -> canonical name (applied after whitespace cleanup)
SPECIES_ALIASES = {
    "lake herring": "Cisco",
    "lake herring (cisco)": "Cisco",
    "cisco (lake herring)": "Cisco",
    "burbot (ling)": "Burbot",
    "ling": "Burbot",
    "yellow pickerel": "Walleye",
    "pickerel": "Walleye",
    "speckled trout": "Brook Trout",
    "salmon & trout subfamily": "Salmon and Trout subfamily",
    "unknown": "Unknown",
    "unidentifiable": "Unknown",
    "any species": "Unknown",
    "catfishes": "North American Catfishes",
    "redhorse sucker": "Moxostoma sp.",
    "johnny darter x tesselated darter": "Johnny Darter x Tessellated Darter",
    "bowfins": "Bowfin",
}

# Regulation "species" that are really groups -> member species they cover.
REGULATION_SPECIES_GROUPS = {
    "Largemouth and Smallmouth Bass or any combination": ["Largemouth Bass", "Smallmouth Bass"],
    "Walleye and Sauger or any combination": ["Walleye", "Sauger"],
    "Pacific Salmon": ["Chinook Salmon", "Coho Salmon", "Pink Salmon"],
    "Crappie": ["Black Crappie", "White Crappie"],
    "Sunfish": ["Bluegill", "Pumpkinseed", "Green Sunfish", "Northern Sunfish"],
}
ALL_SPECIES_LABELS = {"all species"}

_LOWER_WORDS = {"x", "sp.", "and", "hybrids", "subfamily", "or"}
_GROUP_NAMES = {
    "Unknown", "Baitfish", "Carps and Minnows", "Sculpins", "Suckers", "Sticklebacks",
    "Perches", "North American Catfishes", "Sunfishes", "Pikes", "Lampreys", "Chub",
    "Smelts", "Trout-Perches", "Herrings", "Gobies", "Mooneyes", "New World Silversides",
    "Temperate Basses", "Drums", "Gars", "Cods", "Paddlefishes",
}
_GROUP_SUFFIX = re.compile(r"( sp\.| hybrids| subfamily)$")

# (group, include keywords, exclude keywords) - first match wins
_SPECIES_GROUP_RULES = [
    ("Temperate Bass", ["white bass", "striped bass", "white perch", "temperate bass", "morone"], []),
    ("Suckers", ["sucker", "redhorse", "buffalo", "quillback", "catostomus", "moxostoma"], []),
    ("Trout, Salmon & Whitefish",
     ["trout", "salmon", "char", "splake", "whitefish", "cisco", "bloater", "grayling",
      "oncorhynchus", "salmo ", "salvelinus", "coregonus"], ["trout-perch"]),
    ("Bass & Sunfish",
     ["bass", "sunfish", "crappie", "bluegill", "pumpkinseed", "lepomis", "micropterus",
      "pomoxis", "centrarchidae"], []),
    ("Perch, Walleye & Darters",
     ["walleye", "sauger", "saugeye", "yellow perch", "perches", "darter", "logperch",
      "blue pike", "sander", "etheostoma"], []),
    ("Pike & Muskellunge", ["pike", "muskellunge", "pickerel", "esox"], []),
    ("Catfish", ["catfish", "bullhead", "madtom", "stonecat", "ameiurus", "ictalurus", "noturus"], []),
    ("Minnows & Carp",
     ["shiner", "dace", "chub", "minnow", "carp", "goldfish", "stoneroller", "fallfish",
      "rudd", "tench", "baitfish", "cyprinidae", "notropis", "chrosomus", "luxilus",
      "rhinichthys", "nocomis", "semotilus", "pimephales"], []),
]


def clean_text(value) -> str | None:
    """Collapse whitespace; map null-ish strings to None."""
    if is_null(value):
        return None
    s = re.sub(r"\s+", " ", str(value).replace("_", " ")).strip()
    return s or None


def _title_word(word: str) -> str:
    if word.casefold() in _LOWER_WORDS:
        return word.casefold()
    return "-".join(part[:1].upper() + part[1:].lower() for part in word.split("-"))


def normalize_species(value) -> str | None:
    """Canonical English common name for any raw species spelling."""
    s = clean_text(value)
    if s is None:
        return None
    if s.casefold() in SPECIES_ALIASES:
        return SPECIES_ALIASES[s.casefold()]
    name = " ".join(_title_word(w) for w in s.split(" "))
    return SPECIES_ALIASES.get(name.casefold(), name)


def split_species_summary(value) -> list[str]:
    """'Walleye,Northern  Pike,walleye' -> ['Walleye', 'Northern Pike'] (order kept, de-duplicated)."""
    if is_null(value):
        return []
    seen: dict[str, None] = {}
    for part in str(value).split(","):
        name = normalize_species(part)
        if name:
            seen.setdefault(name)
    return list(seen)


def expand_regulation_species(value) -> list[str | None]:
    """Regulation species label -> list of canonical species ([None] = all species)."""
    s = clean_text(value)
    if s is None or s.casefold() in ALL_SPECIES_LABELS:
        return [None]
    if s in REGULATION_SPECIES_GROUPS:
        return list(REGULATION_SPECIES_GROUPS[s])
    return [normalize_species(s)]


def is_taxon_group(name: str) -> bool:
    """True for family/genus level or unidentified entries rather than a single species."""
    return name in _GROUP_NAMES or bool(_GROUP_SUFFIX.search(name))


def species_group(name: str) -> str:
    key = name.casefold() + " "
    for group, include, exclude in _SPECIES_GROUP_RULES:
        if any(k in key for k in include) and not any(k in key for k in exclude):
            return group
    return "Other"


# ---------------------------------------------------------------------------
# Stocking
# ---------------------------------------------------------------------------
_STAGE_RULES = [
    ("egg", "Egg"),
    ("fry", "Fry"),
    ("fingerling", "Fingerling"),
    ("yearling", "Yearling"),
    ("sub-adult", "Sub-adult"),
    ("subadult", "Sub-adult"),
    ("juvenile", "Juvenile/Adult"),
    ("adult", "Adult"),
]


def normalize_stage(value) -> str | None:
    """Harmonise ~20 developmental-stage spellings to 7 classes."""
    s = clean_text(value)
    if s is None:
        return None
    key = s.casefold()
    for needle, label in _STAGE_RULES:
        if needle in key:
            return label
    return s


def parse_year(value, lo: int = 1900, hi: int = 2100) -> int | None:
    """First plausible 4-digit year in the value ('1992-1996' -> 1992)."""
    if is_null(value):
        return None
    m = re.search(r"(?<!\d)(\d{4})(?!\d)", str(value))
    if not m:
        return None
    year = int(m.group(1))
    return year if lo <= year <= hi else None


def decade(year: int) -> int:
    return year // 10 * 10


# Generous Ontario bounding box; coordinates outside are treated as missing.
ON_LAT = (41.5, 57.0)
ON_LON = (-95.5, -74.0)


def valid_coord(lat, lon) -> bool:
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return ON_LAT[0] <= lat <= ON_LAT[1] and ON_LON[0] <= lon <= ON_LON[1]


def dms_int_to_decimal(value, negative: bool = False) -> float | None:
    """Packed degrees-minutes-seconds integer (420908 = 42 deg 09' 08") to decimal degrees."""
    if is_null(value):
        return None
    v = int(float(value))
    sign = -1 if (negative or v < 0) else 1
    v = abs(v)
    deg, minutes, seconds = v // 10000, v // 100 % 100, v % 100
    if minutes > 60 or seconds > 60:  # the source does contain 60" / 60' roll-overs
        return None
    return round(sign * (deg + minutes / 60 + seconds / 3600), 6)


# ---------------------------------------------------------------------------
# Regulations
# ---------------------------------------------------------------------------
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_FIXED_DATE = r"([A-Za-z]{3,9})\.?\s*(\d{1,2})"
_SINGLE_RANGE = re.compile(rf"^(?:open\s+)?{_FIXED_DATE}\s*(?:-|to)\s*{_FIXED_DATE}$", re.I)


def parse_season(value) -> dict:
    """Parse a season string.

    Returns open_md / close_md ('MM-DD') only when the season is a single range
    between two fixed calendar dates.  Relative dates ('3rd Sat. in May',
    'Labour Day') and split seasons stay as text and are flagged instead.
    """
    out = {
        "season_open_md": None, "season_close_md": None,
        "is_open_all_year": None, "is_closed_all_year": None,
    }
    s = clean_text(value)
    if s is None:
        return out
    key = s.casefold()
    if key.startswith("refer to"):
        return out
    out["is_open_all_year"] = "open all year" in key
    out["is_closed_all_year"] = "closed all year" in key
    m = _SINGLE_RANGE.match(s)
    if m:
        m1, d1, m2, d2 = m.groups()
        mo1, mo2 = _MONTHS.get(m1[:3].casefold()), _MONTHS.get(m2[:3].casefold())
        if mo1 and mo2:
            out["season_open_md"] = f"{mo1:02d}-{int(d1):02d}"
            out["season_close_md"] = f"{mo2:02d}-{int(d2):02d}"
    elif out["is_open_all_year"] and key == "open all year":
        out["season_open_md"], out["season_close_md"] = "01-01", "12-31"
    return out


_LIMIT = re.compile(r"\b([SC])\s*[-\u2013]\s*(\d+)")  # hyphen or en dash


def parse_limit(value) -> dict:
    """'S - 4, not more than 1 greater than 46 cm' -> {'sport_limit': 4, 'conservation_limit': None}."""
    out = {"sport_limit": None, "conservation_limit": None}
    s = clean_text(value)
    if s is None:
        return out
    for kind, n in _LIMIT.findall(s):
        field = "sport_limit" if kind == "S" else "conservation_limit"
        if out[field] is None:
            out[field] = int(n)
    return out


_LEN_RANGE = re.compile(r"^(\d+)\s*-\s*(\d+)\s*cm$")
_LEN_OVER = re.compile(r"^>\s*(\d+)\s*cm$")


def parse_length_category(value) -> tuple[int | None, int | None]:
    """'15-20 cm' -> (15, 20); '>75 cm' -> (75, None)."""
    s = clean_text(value)
    if s is None:
        return (None, None)
    m = _LEN_RANGE.match(s)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    m = _LEN_OVER.match(s)
    if m:
        return (int(m.group(1)), None)
    return (None, None)
