"""Unit tests for the pure normalisation helpers."""
import math

import pytest

from etl import normalize as nz


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("17-6778-50060", "17-6778-50060"),
        ("  17-6778-50060 ", "17-6778-50060"),
        ("17 6778 50060", "17-6778-50060"),
        ("17677850060", "17-6778-50060"),
        ("17_6778_50060", "17-6778-50060"),
        ("19-6778-50060", None),      # UTM zone outside Ontario
        ("17-678-50060", None),       # too few digits
        ("17-6778-500600", None),     # too many digits
        ("None", None),
        ("", None),
        (None, None),
        (float("nan"), None),
    ],
)
def test_normalize_lid(raw, expected):
    assert nz.normalize_lid(raw) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Lake  Whitefish", "Lake Whitefish"),          # double space seen in historical stocking
        (" brook trout ", "Brook Trout"),
        ("WALLEYE", "Walleye"),
        ("WHITE_SUCKER", "White Sucker"),
        ("Lake Herring", "Cisco"),
        ("Lake Herring (Cisco)", "Cisco"),
        ("Cisco (Lake Herring)", "Cisco"),
        ("Burbot (Ling)", "Burbot"),
        ("Salmon & Trout Subfamily", "Salmon and Trout subfamily"),
        ("Salmon and Trout subfamily", "Salmon and Trout subfamily"),
        ("Micropterus sp.", "Micropterus sp."),
        ("CYPRINIDAE hybrids", "Cyprinidae hybrids"),
        ("Pumpkinseed x Bluegill", "Pumpkinseed x Bluegill"),
        ("Trout-Perch", "Trout-Perch"),
        ("Unidentifiable", "Unknown"),
        ("Any species", "Unknown"),
        ("None", None),
        (None, None),
    ],
)
def test_normalize_species(raw, expected):
    assert nz.normalize_species(raw) == expected


def test_normalize_species_is_idempotent():
    for raw in ["Lake  Whitefish", "lake herring", "CYPRINIDAE hybrids", "Johnny Darter x Tesselated Darter"]:
        once = nz.normalize_species(raw)
        assert nz.normalize_species(once) == once


def test_split_species_summary_dedupes_and_keeps_order():
    assert nz.split_species_summary("Walleye,Northern  Pike, walleye,,Lake Herring") == [
        "Walleye", "Northern Pike", "Cisco",
    ]
    assert nz.split_species_summary(None) == []


def test_expand_regulation_species():
    assert nz.expand_regulation_species("Walleye and Sauger or any combination") == ["Walleye", "Sauger"]
    assert nz.expand_regulation_species("Pacific Salmon") == ["Chinook Salmon", "Coho Salmon", "Pink Salmon"]
    assert nz.expand_regulation_species("Lake Herring (Cisco)") == ["Cisco"]
    assert nz.expand_regulation_species("All Species") == [None]
    assert nz.expand_regulation_species(None) == [None]


@pytest.mark.parametrize(
    "name, group",
    [
        ("Brook Trout", "Trout, Salmon & Whitefish"),
        ("Cisco", "Trout, Salmon & Whitefish"),
        ("Trout-Perch", "Other"),
        ("Smallmouth Bass", "Bass & Sunfish"),
        ("White Bass", "Temperate Bass"),
        ("White Perch", "Temperate Bass"),
        ("Yellow Perch", "Perch, Walleye & Darters"),
        ("Blue Pike", "Perch, Walleye & Darters"),
        ("Northern Pike", "Pike & Muskellunge"),
        ("Brown Bullhead", "Catfish"),
        ("Creek Chub", "Minnows & Carp"),
        ("Lake Chubsucker", "Suckers"),
        ("White Sucker", "Suckers"),
        ("Bowfin", "Other"),
    ],
)
def test_species_group(name, group):
    assert nz.species_group(name) == group


def test_is_taxon_group():
    assert nz.is_taxon_group("Salmo sp.")
    assert nz.is_taxon_group("Sunfishes")
    assert nz.is_taxon_group("Cyprinidae hybrids")
    assert nz.is_taxon_group("Unknown")
    assert not nz.is_taxon_group("Walleye")
    assert not nz.is_taxon_group("Pumpkinseed x Bluegill")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Yearling (10-19 Months)", "Yearling"),
        ("Yearling (10-19 months)", "Yearling"),
        ("Yearlings", "Yearling"),
        ("Fingerlings (3-9 Months)", "Fingerling"),
        ("Sac Fry (0-1 month)", "Fry"),
        ("Eyed eggs (> 50% eyed eggs)", "Egg"),
        ("Subadult (>19 Months, Immature)", "Sub-adult"),
        ("Sub-adult (>= 20 months, but immature)", "Sub-adult"),
        ("Juvenile / Adult (unknown age)", "Juvenile/Adult"),
        ("Adult (Mature)", "Adult"),
        (None, None),
    ],
)
def test_normalize_stage(raw, expected):
    assert nz.normalize_stage(raw) == expected


def test_parse_year_and_decade():
    assert nz.parse_year("1993") == 1993
    assert nz.parse_year(2017) == 2017
    assert nz.parse_year("1992-1996") == 1992
    assert nz.parse_year("0") is None
    assert nz.parse_year("abcd") is None
    assert nz.parse_year(None) is None
    assert nz.decade(1999) == 1990
    assert nz.decade(2000) == 2000


def test_valid_coord():
    assert nz.valid_coord(45.19, -78.74)
    assert not nz.valid_coord(0, 0)               # zero coordinates in historical stocking
    assert not nz.valid_coord(-78.74, 45.19)      # swapped
    assert not nz.valid_coord(None, None)


def test_dms_int_to_decimal():
    assert math.isclose(nz.dms_int_to_decimal(420908), 42 + 9 / 60 + 8 / 3600, abs_tol=1e-6)
    assert math.isclose(nz.dms_int_to_decimal(830720, negative=True), -(83 + 7 / 60 + 20 / 3600), abs_tol=1e-6)
    assert nz.dms_int_to_decimal(427508) is None  # 75 minutes is not a coordinate
    assert math.isclose(nz.dms_int_to_decimal(430260), 43.05, abs_tol=1e-6)  # 60" roll-over in source
    assert nz.dms_int_to_decimal(None) is None


@pytest.mark.parametrize(
    "text, open_md, close_md, all_year, closed",
    [
        ("Open all year", "01-01", "12-31", True, False),
        ("open all year", "01-01", "12-31", True, False),
        ("Closed all year", None, None, False, True),
        ("Jan. 1 - Sept. 30", "01-01", "09-30", False, False),
        ("January 1 to May 10", "01-01", "05-10", False, False),
        ("Open Jan. 1 - Labour Day", None, None, False, False),            # relative date
        ("4th Sat. in Apr. - Sept. 30", None, None, False, False),         # relative date
        ("Jan. 1 - Mar. 31 & 3rd Sat. in May - Dec. 31", None, None, False, False),  # split season
        ("Refer to zone-wide seasons and limits", None, None, None, None),
        (None, None, None, None, None),
    ],
)
def test_parse_season(text, open_md, close_md, all_year, closed):
    out = nz.parse_season(text)
    assert (out["season_open_md"], out["season_close_md"]) == (open_md, close_md)
    assert out["is_open_all_year"] is all_year
    assert out["is_closed_all_year"] is closed


@pytest.mark.parametrize(
    "text, sport, conservation",
    [
        ("S - 4, not more than 1 greater than 46 cm (18.1 in.)", 4, None),
        ("C - 2", None, 2),
        ("C-0", None, 0),
        ("C \u2013 2", None, 2),          # en dash in the source
        ("S-1; must be greater than 137 cm", 1, None),
        ("Refer to zone-wide seasons and limits", None, None),
        (None, None, None),
    ],
)
def test_parse_limit(text, sport, conservation):
    assert nz.parse_limit(text) == {"sport_limit": sport, "conservation_limit": conservation}


def test_parse_length_category():
    assert nz.parse_length_category("15-20 cm") == (15, 20)
    assert nz.parse_length_category(">75 cm") == (75, None)
    assert nz.parse_length_category("big") == (None, None)
