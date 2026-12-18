"""Transform tests on small hand-built frames (no network, no database)."""
import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, Polygon

from etl import transform as tf


def _recent(**over):
    row = {
        "ObjectId": 1, "MNRF_District": "Bancroft District", "Stocking_Year": 2017,
        "Species": "Brook Trout", "Official_Waterbody_Name": None,
        "Official_French_Waterbody_Name": None,
        "Unoffcial_Waterbody_Name": "Rabbit Lake (Unofficial Name)",
        "Waterbody_Location_Identifier": "17-6778-50060", "Geographic_Township": "SHERBORNE",
        "Developmental_Stage": "Yearlings", "Number_of_Fish_Stocked": 427.0,
        "Latitude": 45.187, "Longitude": -78.736,
    }
    return {**row, **over}


def _hist(**over):
    row = {
        "Stocking_ID": "02389-1 (1992-1996)", "Species": "Chinook Salmon", "District": "Aurora",
        "Developmental_Stage": "Fingerlings (3-9 Months)", "Stock_Strain": "Lake Ontario (Wild)",
        "Stocked_Fish_Count": 45332, "Mean_Weight": 5.43, "Stocking_Purpose": "Put-Grow-and Take",
        "Stocking_Date": "05/04/1993", "Stocking_Year": "1993",
        "Stocked_Waterbody_Location_Identifier": "17-6144-48227",
        "Stocked_Waterbody_Official_Name": "Credit River",
        "Stocked_Waterbody_Unofficial_Name": None,
        "Stocked_Waterbody_Latitude": 43.5476, "Stocked_Waterbody_Longitude": -79.5807,
    }
    return {**row, **over}


@pytest.fixture
def stocking():
    recent = pd.DataFrame([_recent(), _recent(ObjectId=2, Species="Lake  Whitefish")])
    hist = pd.DataFrame(
        [
            _hist(),
            _hist(Stocking_ID="A1", Species=None),                                   # dropped: no species
            _hist(Stocking_ID="A2", Stocked_Waterbody_Location_Identifier=None,
                  Stocked_Waterbody_Latitude=0.0, Stocked_Waterbody_Longitude=0.0),  # kept, unlocated
            _hist(Stocking_ID="A3", Stocking_Year="1992-1996", Stocking_Date=None),  # range label
            _hist(Stocking_ID="A4"),                                                 # same event, new ID
            _hist(Stocking_ID="A5", Developmental_Stage="Yearling (10-19 months)"),
        ]
    )
    dq: dict = {}
    return tf.build_stocking(recent, hist, dq), dq


def test_stocking_unions_both_layers_and_counts_drops(stocking):
    df, dq = stocking
    m = dq["stocking"]
    assert m["raw_rows"] == 8
    assert m["rows_dropped"] == 1 and m["null_species"] == 1
    assert len(df) == m["rows_out"] == 7
    assert set(df.source) == {"recent", "historical"}
    # every input row is either output or counted as dropped
    assert m["raw_rows"] == m["rows_out"] + m["rows_dropped"]


def test_stocking_grain_is_unique(stocking):
    df, _ = stocking
    assert not df.duplicated(["source", "source_record_id"]).any()


def test_stocking_normalises_values(stocking):
    df, dq = stocking
    by_id = df.set_index("source_record_id")
    assert by_id.loc["2", "species_name"] == "Lake Whitefish"
    assert by_id.loc["1", "developmental_stage"] == "Yearling"
    assert by_id.loc["A5", "developmental_stage"] == "Yearling"
    assert by_id.loc["1", "district"] == "Bancroft"
    assert by_id.loc["1", "waterbody_name_raw"] == "Rabbit Lake"       # suffix stripped
    assert by_id.loc["A3", "stocking_year"] == 1992                    # first year of the range
    assert str(by_id.loc["02389-1 (1992-1996)", "stocking_date"]) == "1993-05-04"
    assert dq["stocking"]["multi_year_labels"] == 1


def test_stocking_zero_coordinates_become_null(stocking):
    df, dq = stocking
    row = df.set_index("source_record_id").loc["A2"]
    assert pd.isna(row.latitude) and pd.isna(row.longitude)
    assert row.waterbody_lid is None or pd.isna(row.waterbody_lid)
    assert dq["stocking"]["missing_or_invalid_coords"] == 1
    assert dq["stocking"]["null_lid"] == 1


def test_stocking_flags_possible_duplicates_without_removing_them(stocking):
    df, dq = stocking
    assert dq["stocking"]["possible_duplicate_events"] == 1
    assert bool(df.set_index("source_record_id").loc["A4", "possible_duplicate"])
    assert "A4" in set(df.source_record_id)


def _ara(summary, ident, lid, species, fmz=15, **extra):
    return {
        "ARA_SUMMARY_ID": summary, "ARA_IDENT": ident, "WATERBODY_LID": lid,
        "OFFICIAL_WATERBODY_NAME": None, "CORPORATE_WATERBODY_NAME": None,
        "WATERBODY_TYPE": "Lake or Pond", "FISHERIES_MANAGEMENT_ZONE_ID": fmz,
        "FISH_SPECIES_SUMMARY": species, "THERMAL_REGIME": "Cold",
        "SURFACE_AREA": 81.4, "MAXIMUM_DEPTH": 18.1, "MEAN_DEPTH": 9.0, "SECCHI_DEPTH": 6.3,
        **extra,
    }


@pytest.fixture
def ara():
    poly = pd.DataFrame(
        [
            _ara(1, "AP-1", "17-6789-50403", "Walleye,Northern Pike"),
            _ara(1, "AP-1", "17-6789-50403", "Walleye,Northern Pike"),   # second segment, same summary
            _ara(2, "AP-2", None, None, fmz=99),                         # no LID, no species, bad zone
        ]
    )
    line = pd.DataFrame(
        [
            _ara(3, "MH-3", None, "Brook Trout,Lake Herring,brook trout,Unidentifiable", fmz=0),
            _ara(1, "AP-1", "17-6789-50403", "Walleye,Northern Pike"),   # summary also has a line
        ]
    )[["ARA_SUMMARY_ID", "ARA_IDENT", "WATERBODY_LID", "OFFICIAL_WATERBODY_NAME",
       "CORPORATE_WATERBODY_NAME", "WATERBODY_TYPE", "FISHERIES_MANAGEMENT_ZONE_ID",
       "FISH_SPECIES_SUMMARY", "THERMAL_REGIME"]]
    dq: dict = {}
    summary = tf.build_ara_summary(poly, line, dq)
    species = tf.build_ara_species(summary, dq)
    return summary, species, dq


def test_ara_segments_collapse_to_one_row_per_summary(ara):
    summary, _, dq = ara
    assert len(summary) == 3 and summary.ara_summary_id.is_unique
    assert dq["ara"]["polygon_segments"] == 3 and dq["ara"]["line_segments"] == 2
    one = summary.set_index("ara_summary_id").loc[1]
    assert one.segment_type == "polygon"              # polygon wins over line
    assert one.waterbody_lid == "17-6789-50403"
    assert one.surface_area_ha == 81.4


def test_ara_invalid_zone_numbers_become_null(ara):
    summary, _, dq = ara
    by = summary.set_index("ara_summary_id")
    assert pd.isna(by.loc[2, "fmz_id"]) and pd.isna(by.loc[3, "fmz_id"])
    assert by.loc[1, "fmz_id"] == 15
    assert dq["ara"]["segments_invalid_fmz"] == 2


def test_ara_species_explodes_normalises_and_dedupes(ara):
    _, species, dq = ara
    assert not species.duplicated(["ara_summary_id", "species_name"]).any()
    got = species.groupby("ara_summary_id").species_name.apply(list).to_dict()
    assert got[1] == ["Walleye", "Northern Pike"]
    assert got[3] == ["Brook Trout", "Cisco", "Unknown"]     # 'brook trout' merged, synonym mapped
    assert 2 not in got                                      # empty list -> no rows
    assert dq["ara"]["species_rows"] == 5
    assert dq["ara"]["species_rows_merged_by_normalisation"] == 1
    assert dq["ara"]["summaries_without_species"] == 1


def test_ara_polygons_keep_only_segments_with_an_identifier():
    square = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    gdf = gpd.GeoDataFrame(
        {"WATERBODY_LID": ["17-6789-50403", None, "bad"]}, geometry=[square] * 3, crs="EPSG:4326"
    )
    dq = {"ara": {}}
    out = tf.build_ara_polygons(gdf, dq)
    assert list(out.waterbody_lid) == ["17-6789-50403"]


def test_waterbody_registry_dedupes_on_identifier():
    raw = pd.DataFrame(
        {
            "WATERBODY_IDENT": ["15-3549-56071", "15-3549-56071", "junk", "17-6327-49193"],
            "OFFICIAL_NAME": [None, "Alga Lake", "X", "Lake Simcoe"],
            "EQUIVALENT_FRENCH_NAME": [None, "lac Alga", None, "lac Simcoe"],
            "UNOFFICIAL_NAME": [None] * 4,
            "ENTITY_TYPE": ["Lake", "Lake", "Lake", "Lake (2)"],
            "GEOGRAPHIC_TOWNSHIP_NAME": [" ", " ", " ", " "],
            "TERRITORIAL_DISTRICT": ["DISTRICT OF KENORA", "DISTRICT OF KENORA", None, None],
            "UPPER_TIER_MUNICIPALITY": [None, None, None, "COUNTY OF SIMCOE"],
            "SINGLE_TIER_MUNICIPALITY": [None] * 4,
            "LATITUDE_DECIMAL_DEGREES": [50.6, 50.6, 45.0, 0.0],
            "LONGITUDE_DECIMAL_DEGREES": [-95.05, -95.05, -79.0, 0.0],
        }
    )
    dq: dict = {}
    out = tf.build_waterbody_registry(raw, dq).set_index("waterbody_lid")
    assert len(out) == 2
    assert out.loc["15-3549-56071", "official_name"] == "Alga Lake"     # named row preferred
    assert out.loc["15-3549-56071", "district"] == "District of Kenora"
    assert out.loc["17-6327-49193", "district"] == "County of Simcoe"   # falls back to the county
    assert pd.isna(out.loc["17-6327-49193", "latitude"])                # 0,0 is not in Ontario
    assert out.loc["17-6327-49193", "entity_type"] == "Lake"            # '(2)' suffix stripped
    m = dq["waterbody_identifier"]
    assert (m["invalid_lid"], m["duplicate_lid_rows"], m["rows_out"]) == (1, 1, 2)


def test_access_points_drop_duplicates_and_default_unknown():
    raw = gpd.GeoDataFrame(
        {
            "OGF_ID": [1, 1, 2], "SITE_NAME": ["Launch", "Launch", None],
            "FISHING_ACCESS_POINT_TYPE": ["Boat Launch", "Boat Launch", "Shore Fishing"],
            "PARKING_PRESENCE_FLG": ["Yes", "Yes", None], "USER_FEE_FLG": ["Unknown"] * 3,
            "ACCESSIBILITY_FLG": ["No"] * 3, "SITE_OWNERSHIP_TYPE": ["Unknown"] * 3,
            "MATERIAL_TYPE": ["Unknown"] * 3, "VISIBILITY_IND": ["Yes"] * 3,
        },
        geometry=[Point(-79.4, 44.6)] * 3, crs="EPSG:4326",
    )
    dq: dict = {}
    out = tf.build_access_points(raw, dq)
    assert list(out.ogf_id) == [1, 2]
    assert out.set_index("ogf_id").loc[2, "has_parking"] == "Unknown"
    assert dq["access_point"]["duplicate_ogf_id"] == 1
    assert dq["access_point"]["no_site_name"] == 1


@pytest.fixture
def reg_sheets():
    dates = {"Effective Date": "2026-01-01", "Expiry Date": "2026-12-31"}
    return {
        "Zone Wide Seasons and Limits": pd.DataFrame(
            [
                {"Zone Number": 15, "Species": "Brook Trout", "Season": "Jan. 1 - Sept. 30",
                 "Limit Description": "S - 5", "Limit Type": "Sport", **dates},
                {"Zone Number": 15, "Species": "Walleye and Sauger or any combination",
                 "Season": "3rd Sat. in May - Dec. 31",
                 "Limit Description": "C - 2, not more than 1 greater than 46 cm (18.1 in.)",
                 "Limit Type": "Conservation", **dates},
                {"Zone Number": 15, "Species": "Atlantic Salmon", "Season": "Closed all year",
                 "Limit Description": None, "Limit Type": None, **dates},
            ]
        ),
        "Zone Wide Regulations": pd.DataFrame(
            [{"Zone Number": 1, "General Catch and Possession Restriction": None,
              "Bait Restriction": "No live fish", "Gear Restriction": "One barbless hook", **dates}]
        ),
        "Waterbody Exceptions": pd.DataFrame(
            [
                {"Waterbody OGF ID": 125207755, "Zone Number": 5,
                 "Waterbody Description": "High Lake", "Species": None,
                 "Season": "Refer to zone-wide seasons and limits", "Size Limit Only": "No size limits",
                 "Limit": "Refer to zone-wide seasons and limits", "Bait Restriction": None,
                 "Gear Restriction": None, "Time of Day Restriction": "No angling at night.", **dates},
            ] * 2  # exact duplicate rule
        ),
        "Additional Fishing Opportunity": pd.DataFrame(
            [{"Waterbody OGF ID": 125207727, "Zone Number": 2, "Species": "Brook Trout",
              "Season": "Open all year", "Limit": "S - 5, no size limits",
              "Size Limit Only": "No size limits", "Waterbody Description": "Blue Lake", **dates}]
        ),
        "Fish Sanctuaries": pd.DataFrame(
            [{"Fish Sanctuary OGF ID": 107035516, "Zone Number": 2,
              "Waterbody Description": "Upper Twin Lake",
              "Fish Sanctuary": "Fish sanctuary - no fishing from Apr. 1 - June 14", **dates}]
        ),
        "Waterbody Location": pd.DataFrame(
            [
                {"Waterbody OGF ID": 125207755, "Waterbody Location Identifier": "15-3457-55073",
                 "Official Name": "High Lake", "Unofficial Name": None,
                 "Latitude": 49.7, "Longitude": -95.13},
                {"Waterbody OGF ID": 125207755, "Waterbody Location Identifier": "15-3457-55073",
                 "Official Name": "High Lake", "Unofficial Name": None,
                 "Latitude": 49.7, "Longitude": -95.13},
                {"Waterbody OGF ID": 125207755, "Waterbody Location Identifier": "15-3460-55080",
                 "Official Name": None, "Unofficial Name": None, "Latitude": 49.71, "Longitude": -95.1},
            ]
        ),
        "Fish Sanctuary Location": pd.DataFrame(
            [{"Fish Sanctuary OGF ID": 107035516, "Latitude": 42.71, "Longitude": -80.31}]
        ),
    }


def test_regulations_stack_all_scopes_and_expand_grouped_species(reg_sheets):
    dq: dict = {}
    df = tf.build_regulations(reg_sheets, dq)
    assert set(df.scope) == {"zone_wide", "waterbody_exception", "additional_opportunity", "fish_sanctuary"}
    assert dq["regulations"]["exact_duplicate_rules"] == 1
    assert dq["regulations"]["grouped_species_rules_expanded"] == 1
    walleye_rule = df[df.species_raw == "Walleye and Sauger or any combination"]
    assert sorted(walleye_rule.species_name) == ["Sauger", "Walleye"]
    assert set(walleye_rule.conservation_limit) == {2}
    # 3 zone seasons (+1 expansion) + 1 zone-wide restriction + 1 exception + 1 opportunity + 1 sanctuary
    assert len(df) == 8 == dq["regulations"]["rows_out"]


def test_regulations_parse_seasons_and_limits(reg_sheets):
    df = tf.build_regulations(reg_sheets, {})
    brook = df[(df.scope == "zone_wide") & (df.species_name == "Brook Trout")].iloc[0]
    assert (brook.season_open_md, brook.season_close_md, brook.sport_limit) == ("01-01", "09-30", 5)
    salmon = df[df.species_name == "Atlantic Salmon"].iloc[0]
    assert bool(salmon.is_closed_all_year)
    exception = df[df.scope == "waterbody_exception"].iloc[0]
    assert exception.species_name is None                    # applies to all species
    assert pd.isna(exception.is_open_all_year)               # "refer to zone-wide" is not a season
    assert exception.other_restriction == "No angling at night."
    sanctuary = df[df.scope == "fish_sanctuary"].iloc[0]
    assert pd.isna(sanctuary.season_open_md)                 # closure text is never read as a season


def test_regulation_area_lookup_is_deduplicated(reg_sheets):
    dq = {"regulations": {}}
    area, sanct = tf.build_regulation_areas(reg_sheets, dq)
    assert len(area) == 2 and not area.duplicated(["regulation_area_id", "waterbody_lid"]).any()
    assert dq["regulations"]["area_lid_duplicates"] == 1
    assert dq["regulations"]["max_waterbodies_per_area"] == 2
    assert dq["regulations"]["rule_areas_without_location"] == 1   # the opportunity area has no row
    assert len(sanct) == 1


@pytest.fixture
def advisory():
    def row(**over):
        base = {
            "Guide Year": 2026, "Waterbody Group": 42048308,
            "Guide Locname Eng": "Detroit River (Lower reach)", "Guide Locname Fr": "Rivière Détroit",
            "Guide Locdesc": "from Fighting Island to Lake Erie|entre le sud",
            "Latitude": 420908, "Longitude": 830720, "Species Code": 314, "Specname": "Bluegill",
            "Nom D Espece": "Crapet arlequin", "Population Type Desc": "General",
            "Length Category Label": "15-20 cm", "Adv Level": 4, "Adv Cause Multiple Name": "PFAS",
        }
        return {**base, **over}

    raw = pd.DataFrame(
        [
            row(),
            row(),                                                       # duplicate at the grain
            row(**{"Length Category Label": ">75 cm", "Adv Level": 0}),
            row(**{"Waterbody Group": 1, "Specname": "Cisco (Lake Herring)", "Species Code": 93,
                   "Latitude": 430260, "Longitude": 805209}),            # 60-second roll-over
        ]
    )
    dq: dict = {}
    return tf.build_advisory(raw, dq), dq


def test_advisory_grain_coordinates_and_lengths(advisory):
    df, dq = advisory
    assert len(df) == 3 and dq["advisory"]["duplicate_grain_rows"] == 1
    first = df.iloc[0]
    assert first.latitude == pytest.approx(42.152222, abs=1e-5)
    assert first.longitude == pytest.approx(-83.122222, abs=1e-5)       # west is negative
    assert first.location_description == "from Fighting Island to Lake Erie"
    assert dq["advisory"]["invalid_coords_rows"] == 0
    big = df[df.length_category == ">75 cm"].iloc[0]
    assert big.length_min_cm == 75 and pd.isna(big.length_max_cm)
    assert df[df.guide_location_id == 1].iloc[0].species_name == "Cisco"
    assert dq["advisory"]["do_not_eat_rows"] == 1


def test_species_dimension_is_built_from_every_source(stocking, ara, reg_sheets, advisory):
    stock, _ = stocking
    _, ara_species, _ = ara
    adv, _ = advisory
    regs = tf.build_regulations(reg_sheets, {})
    dq: dict = {}
    dim, alias = tf.build_species(stock, ara_species, regs, adv, dq)
    assert dim.species_name.is_unique and alias.species_raw.is_unique
    by = dim.set_index("species_name")
    assert {"Walleye", "Sauger", "Cisco", "Bluegill", "Chinook Salmon", "Unknown"} <= set(by.index)
    assert by.loc["Walleye", "is_sport_fish"] and by.loc["Sauger", "is_sport_fish"]
    assert not by.loc["Bluegill", "is_sport_fish"]            # no zone-wide season in this fixture
    assert by.loc["Unknown", "is_taxon_group"]
    assert by.loc["Bluegill", "advisory_species_code"] == 314
    assert by.loc["Bluegill", "species_name_fr"] == "Crapet arlequin"
    lookup = dict(alias.itertuples(index=False, name=None))
    assert lookup["Lake Herring"] == "Cisco" and lookup["Lake  Whitefish"] == "Lake Whitefish"
    # grouped regulation labels cover several species, so they must not become aliases
    assert "Walleye and Sauger or any combination" not in lookup
    # every alias points at a species that exists
    assert set(alias.species_name) <= set(dim.species_name)
