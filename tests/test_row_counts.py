"""Row-count and integrity checks against the loaded database.

Skipped automatically when Postgres is unreachable or has not been loaded, so
`pytest` still passes on a fresh clone.  CI loads the database first.
"""
import csv
import json

import pytest
from sqlalchemy import text

from etl import config
from etl.export import EXPORTS
from etl.load import get_engine


@pytest.fixture(scope="module")
def conn():
    try:
        engine = get_engine()
        connection = engine.connect()
        loaded = connection.execute(text("SELECT to_regclass('public.fact_stocking')")).scalar()
        if loaded is None or connection.execute(text("SELECT count(*) FROM fact_stocking")).scalar() == 0:
            pytest.skip("database is empty - run `make load` first")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"database not reachable: {exc}")
    yield connection
    connection.close()


def scalar(conn, sql):
    return conn.execute(text(sql)).scalar_one()


@pytest.fixture(scope="module")
def dq():
    path = config.PROCESSED_DIR / "dq_metrics.json"
    if not path.exists():
        pytest.skip("no dq_metrics.json - run `make transform` first")
    return json.loads(path.read_text())


# --- facts neither lose nor duplicate staging rows ---------------------------
@pytest.mark.parametrize(
    "fact, staging",
    [
        ("fact_stocking", "stg.stocking"),
        ("fact_species_presence", "stg.ara_species"),
        ("fact_access_point", "stg.access_point"),
        ("fact_regulation", "stg.regulation"),
        ("fact_advisory", "stg.advisory"),
        ("dim_species", "stg.species"),
        ("dim_fmz", "stg.fmz"),
    ],
)
def test_fact_row_count_equals_staging(conn, fact, staging):
    assert scalar(conn, f"SELECT count(*) FROM {fact}") == scalar(conn, f"SELECT count(*) FROM {staging}")


def test_staging_counts_match_transform_metrics(conn, dq):
    assert scalar(conn, "SELECT count(*) FROM stg.stocking") == dq["stocking"]["rows_out"]
    assert scalar(conn, "SELECT count(*) FROM stg.ara_summary") == dq["ara"]["summaries"]
    assert scalar(conn, "SELECT count(*) FROM stg.advisory") == dq["advisory"]["rows_out"]
    assert scalar(conn, "SELECT count(*) FROM stg.regulation") == dq["regulations"]["rows_out"]


def test_extract_fetched_everything_the_server_reported():
    manifests = sorted(config.RAW_DIR.glob("*/_manifest.json"))
    if not manifests:
        pytest.skip("no raw data - run `make extract` first")
    for path in manifests:
        m = json.loads(path.read_text())
        if "expected_count" in m:
            assert m["fetched_count"] == m["expected_count"], m["source"]


# --- minimum volumes: a refresh that silently returns almost nothing fails ----
@pytest.mark.parametrize(
    "table, minimum",
    [
        ("dim_fmz", 20), ("dim_species", 200), ("dim_waterbody", 30_000),
        ("fact_stocking", 150_000), ("fact_species_presence", 100_000),
        ("fact_access_point", 3_000), ("fact_regulation", 3_000), ("fact_advisory", 80_000),
        ("bridge_regulation_waterbody", 10_000), ("mv_lake_report_card", 10_000),
    ],
)
def test_minimum_row_counts(conn, table, minimum):
    assert scalar(conn, f"SELECT count(*) FROM {table}") >= minimum


def test_exactly_twenty_zones(conn):
    assert scalar(conn, "SELECT count(*) FROM dim_fmz") == 20
    assert scalar(conn, "SELECT min(fmz_id) || '-' || max(fmz_id) FROM dim_fmz") == "1-20"


# --- keys ---------------------------------------------------------------------
@pytest.mark.parametrize(
    "table, key",
    [
        ("dim_waterbody", "waterbody_lid"),
        ("dim_species", "species_name"),
        ("fact_stocking", "source, source_record_id"),
        ("fact_species_presence", "ara_summary_id, species_key"),
        ("fact_access_point", "ogf_id"),
        ("fact_advisory", "guide_location_id, species_key, population_type, length_category"),
        ("mv_lake_report_card", "waterbody_lid"),
        ("vw_waterbody_species", "waterbody_lid, species_name"),
        ("vw_advisory_summary", "guide_location_id, species_name"),
        ("vw_species_diversity_by_fmz", "fmz_id"),
    ],
)
def test_grain_is_unique(conn, table, key):
    dupes = scalar(conn, f"SELECT count(*) FROM (SELECT {key} FROM {table} GROUP BY {key} HAVING count(*) > 1) t")
    assert dupes == 0


def test_every_species_spelling_resolves(conn):
    missing = scalar(conn, """
        SELECT count(*) FROM stg.stocking s
        WHERE NOT EXISTS (SELECT 1 FROM species_alias a WHERE a.raw_name = btrim(s.species_raw))""")
    assert missing == 0


def test_waterbody_identifiers_are_canonical(conn):
    assert scalar(conn, r"SELECT count(*) FROM dim_waterbody WHERE waterbody_lid !~ '^\d{2}-\d{4}-\d{5}$'") == 0


def test_stocking_with_identifier_always_resolves(conn):
    orphans = scalar(conn, """
        SELECT count(*) FROM stg.stocking s
        JOIN fact_stocking f USING (source, source_record_id)
        WHERE s.waterbody_lid IS NOT NULL AND f.waterbody_key IS NULL""")
    assert orphans == 0


# --- measures survive the model ----------------------------------------------
def test_fish_totals_are_preserved_through_the_views(conn):
    staged = scalar(conn, "SELECT sum(fish_count) FROM stg.stocking")
    assert scalar(conn, "SELECT sum(fish_count) FROM fact_stocking") == staged
    assert scalar(conn, "SELECT sum(fish_stocked) FROM vw_stocking_by_year_species") == staged
    assert scalar(conn, "SELECT sum(fish_count) FROM vw_stocking_events") == staged


def test_report_card_does_not_fan_out(conn):
    """Rolling up five facts must not multiply stocking events."""
    card = scalar(conn, "SELECT sum(stocking_events) FROM mv_lake_report_card")
    fact = scalar(conn, "SELECT count(*) FROM fact_stocking WHERE waterbody_key IS NOT NULL")
    assert card == fact


# --- spatial sanity -----------------------------------------------------------
def test_geometries_are_inside_ontario(conn):
    outside = scalar(conn, """
        SELECT count(*) FROM dim_waterbody
        WHERE geom_point IS NOT NULL
          AND NOT (ST_Y(geom_point) BETWEEN 41.5 AND 57 AND ST_X(geom_point) BETWEEN -95.5 AND -74)""")
    assert outside == 0


def test_spatial_matches_respect_the_radius(conn):
    assert scalar(conn, "SELECT COALESCE(max(match_distance_m), 0) FROM fact_access_point") <= config.MATCH_RADIUS_M
    assert scalar(conn, """SELECT COALESCE(max(match_distance_m), 0) FROM fact_advisory
                           WHERE match_method = 'spatial'""") <= config.MATCH_RADIUS_M


def test_match_rates_have_not_collapsed(conn):
    access = scalar(conn, "SELECT avg((waterbody_key IS NOT NULL)::int) FROM fact_access_point")
    advisory = scalar(conn, "SELECT avg((waterbody_key IS NOT NULL)::int) FROM fact_advisory")
    assert access > 0.9 and advisory > 0.9


# --- exports ------------------------------------------------------------------
@pytest.mark.parametrize("name", list(EXPORTS))
def test_export_csv_matches_its_view(conn, name):
    path = config.EXPORT_DIR / f"{name}.csv"
    if not path.exists():
        pytest.skip("exports not written - run `make export` first")
    with path.open(encoding="utf-8", newline="") as fh:
        rows = sum(1 for _ in csv.reader(fh)) - 1
    assert rows == scalar(conn, f"SELECT count(*) FROM {EXPORTS[name][0]}")
