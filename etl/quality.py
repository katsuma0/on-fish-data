"""Quality: regenerate docs/data_quality.md from the latest run.

Combines the counters collected during transform (data/processed/dq_metrics.json)
with match-rate queries against the loaded star schema, so the document always
describes the data that is actually in the exports.

Usage:
    python -m etl.quality
"""
from __future__ import annotations

import json
import logging
from datetime import date

from sqlalchemy import text

from etl import config
from etl.load import get_engine

log = logging.getLogger("quality")

DB_METRICS = {
    "wb_total": "SELECT count(*) FROM dim_waterbody",
    "wb_not_in_registry": "SELECT count(*) FROM dim_waterbody WHERE NOT in_registry",
    "wb_from_stocking": "SELECT count(*) FROM dim_waterbody WHERE first_seen_in = 'stocking'",
    "wb_from_ara": "SELECT count(*) FROM dim_waterbody WHERE first_seen_in = 'ara'",
    "wb_from_regs": "SELECT count(*) FROM dim_waterbody WHERE first_seen_in = 'regulations'",
    "wb_no_fmz": "SELECT count(*) FROM dim_waterbody WHERE fmz_key IS NULL",
    "wb_no_point": "SELECT count(*) FROM dim_waterbody WHERE geom_point IS NULL",
    "wb_polygon": "SELECT count(*) FROM dim_waterbody WHERE has_polygon",
    "wb_group_features": """SELECT count(*) FROM dim_waterbody
                            WHERE entity_type IN ('Lakes', 'Ponds', 'Rivers', 'Creeks', 'Streams', 'Brooks')""",
    "wb_part_features": """SELECT count(*) FROM dim_waterbody
                           WHERE in_registry AND entity_type NOT IN (
                               'Lake', 'Lac', 'River', 'Creek', 'Brook', 'Stream', 'Pond', 'Reservoir',
                               'Lakes', 'Ponds', 'Rivers', 'Creeks', 'Streams', 'Brooks')""",
    "wb_unnamed": "SELECT count(*) FROM dim_waterbody WHERE NOT is_named",
    "wb_with_area": "SELECT count(*) FROM dim_waterbody WHERE surface_area_ha IS NOT NULL",
    "wb_shared_names": """SELECT count(*) FROM (SELECT display_name FROM dim_waterbody WHERE is_named
                          GROUP BY 1 HAVING count(*) > 1) t""",
    "wb_in_shared_names": """SELECT COALESCE(sum(n), 0) FROM (SELECT count(*) n FROM dim_waterbody WHERE is_named
                             GROUP BY display_name HAVING count(*) > 1) t""",
    "wb_top_name": """SELECT display_name || ' (' || count(*) || ')' FROM dim_waterbody WHERE is_named
                      GROUP BY display_name ORDER BY count(*) DESC, 1 LIMIT 1""",
    "stk_total": "SELECT count(*) FROM fact_stocking",
    "stk_no_wb": "SELECT count(*) FROM fact_stocking WHERE waterbody_key IS NULL",
    "stk_no_wb_hist": "SELECT count(*) FROM fact_stocking WHERE waterbody_key IS NULL AND source = 'historical'",
    "stk_no_geom": "SELECT count(*) FROM fact_stocking WHERE geom IS NULL",
    "stk_no_fmz": "SELECT count(*) FROM fact_stocking WHERE fmz_key IS NULL",
    "stk_no_wb_fish_pct": """SELECT round(100.0 * sum(fish_count) FILTER (WHERE waterbody_key IS NULL)
                             / sum(fish_count), 1) FROM fact_stocking""",
    "stk_max_event": """SELECT to_char(fish_count, 'FM999,999,999') || ' ' || s.species_name || ' (' ||
                        COALESCE(f.developmental_stage, 'stage unknown') || ', ' || stocking_year || ')'
                        FROM fact_stocking f JOIN dim_species s USING (species_key)
                        ORDER BY fish_count DESC LIMIT 1""",
    "stk_taxon_group": """SELECT count(*) FROM fact_stocking f JOIN dim_species s USING (species_key)
                          WHERE s.is_taxon_group""",
    "pres_total": "SELECT count(*) FROM fact_species_presence",
    "pres_no_wb": "SELECT count(*) FROM fact_species_presence WHERE waterbody_key IS NULL",
    "pres_no_fmz": "SELECT count(*) FROM fact_species_presence WHERE fmz_key IS NULL",
    "pres_taxon_group": """SELECT count(*) FROM fact_species_presence p JOIN dim_species s USING (species_key)
                           WHERE s.is_taxon_group""",
    "acc_total": "SELECT count(*) FROM fact_access_point",
    "acc_matched": "SELECT count(*) FROM fact_access_point WHERE waterbody_key IS NOT NULL",
    "acc_median_m": """SELECT round(percentile_cont(0.5) WITHIN GROUP (ORDER BY match_distance_m)::numeric, 1)
                       FROM fact_access_point""",
    "acc_p90_m": """SELECT round(percentile_cont(0.9) WITHIN GROUP (ORDER BY match_distance_m)::numeric, 1)
                    FROM fact_access_point""",
    "acc_over_100m": "SELECT count(*) FROM fact_access_point WHERE match_distance_m > 100",
    "adv_locations": "SELECT count(DISTINCT guide_location_id) FROM fact_advisory",
    "adv_spatial": "SELECT count(DISTINCT guide_location_id) FROM fact_advisory WHERE match_method = 'spatial'",
    "adv_name": "SELECT count(DISTINCT guide_location_id) FROM fact_advisory WHERE match_method = 'name'",
    "adv_unmatched": "SELECT count(DISTINCT guide_location_id) FROM fact_advisory WHERE waterbody_key IS NULL",
    "adv_unmatched_rows": "SELECT count(*) FROM fact_advisory WHERE waterbody_key IS NULL",
    "adv_shared_wb": """SELECT count(*) FROM (SELECT waterbody_key FROM fact_advisory WHERE waterbody_key IS NOT NULL
                        GROUP BY 1 HAVING count(DISTINCT guide_location_id) > 1) t""",
    "reg_rows": "SELECT count(*) FROM fact_regulation",
    "reg_areas": """SELECT count(DISTINCT regulation_area_id) FROM fact_regulation
                    WHERE scope IN ('waterbody_exception', 'additional_opportunity')""",
    "reg_areas_matched": """SELECT count(DISTINCT regulation_area_id) FROM fact_regulation
                            WHERE scope IN ('waterbody_exception', 'additional_opportunity')
                              AND regulation_area_id IN (SELECT regulation_area_id FROM bridge_regulation_waterbody)""",
    "sanct": "SELECT count(DISTINCT regulation_area_id) FROM fact_regulation WHERE scope = 'fish_sanctuary'",
    "sanct_matched": """SELECT count(DISTINCT regulation_area_id) FROM fact_regulation
                        WHERE scope = 'fish_sanctuary'
                          AND regulation_area_id IN (SELECT regulation_area_id FROM bridge_regulation_waterbody)""",
    "bridge_rows": "SELECT count(*) FROM bridge_regulation_waterbody",
    "report_card_rows": "SELECT count(*) FROM mv_lake_report_card",
}


def collect_db_metrics(engine) -> dict:
    with engine.connect() as conn:
        return {k: conn.execute(text(q)).scalar_one() for k, q in DB_METRICS.items()}


def pct(part, whole) -> str:
    return f"{100 * float(part) / float(whole):.1f}%" if whole else "n/a"


def render(m: dict, db: dict) -> str:
    s, a, r, adv, sp, wb, ap = (m["stocking"], m["ara"], m["regulations"], m["advisory"],
                                m["species"], m["waterbody_identifier"], m["access_point"])
    n = lambda v: f"{v:,}"  # noqa: E731
    remap = "\n".join(f"| `{k}` | {v} |" for k, v in sp["remapped_examples"].items())
    return f"""# Data quality notes

_Generated by `python -m etl.quality` on {date.today().isoformat()} from the most recent pipeline run.
Do not edit by hand - change `etl/quality.py` instead._

Every issue below was found in the published open data. Nothing is silently
dropped: a record is either kept and flagged, or its removal is counted here.

## Summary

| # | Issue | Affected | What the pipeline does |
|---|-------|----------|------------------------|
| 1 | Stocking events with no waterbody ID | {n(s["null_lid"])} of {n(s["raw_rows"])} ({pct(s["null_lid"], s["raw_rows"])}) | Kept with `waterbody_key = NULL`; excluded from lake-level views |
| 2 | Stocking events with zero / missing coordinates | {n(s["missing_or_invalid_coords"])} | Coordinates set to NULL; waterbody point used when the ID resolves |
| 3 | Possible duplicate stocking events | {n(s["possible_duplicate_events"])} | Kept, flagged `possible_duplicate = true` |
| 4 | Inconsistent life-stage labels | {s["stage_labels_raw"]} spellings | Harmonised to {s["stage_labels_clean"]} classes |
| 5 | Inconsistent species names across sources | {sp["raw_spellings"]} spellings | Mapped to {sp["canonical_species"]} canonical names via `species_alias` |
| 6 | Non-species entries (family, genus, hybrid group, unknown) | {sp["taxon_group_entries"]} entries | Kept, flagged `is_taxon_group`; excluded from richness counts |
| 7 | ARA attributes repeated on every map segment | {n(a["polygon_segments"] + a["line_segments"])} segments | Collapsed to {n(a["summaries"])} summaries |
| 8 | ARA summaries with no waterbody ID | {n(a["summaries_without_lid"])} ({pct(a["summaries_without_lid"], a["summaries"])}) | Kept for zone-level analysis; not attached to a waterbody |
| 9 | ARA summaries with no species list | {n(a["summaries_without_species"])} ({pct(a["summaries_without_species"], a["summaries"])}) | No presence rows produced |
| 10 | Invalid zone numbers in ARA (0 and 99) | {n(a["segments_invalid_fmz"])} segments | Set to NULL; zone re-derived by point-in-polygon where possible |
| 11 | Access points have no waterbody ID | {n(db["acc_total"])} | Nearest waterbody within {config.MATCH_RADIUS_M} m: {pct(db["acc_matched"], db["acc_total"])} matched |
| 12 | Advisory locations have no waterbody ID | {n(db["adv_locations"])} | Spatial then name match: {pct(db["adv_locations"] - db["adv_unmatched"], db["adv_locations"])} matched |
| 13 | Regulation seasons and limits are free text | {r["distinct_season_spellings"]} season spellings | Parsed where unambiguous ({pct(r["season_texts_fully_parsed"], r["season_texts"])} of seasons, {pct(r["limit_texts_parsed"], r["limit_texts"])} of limits); raw text always kept |
| 14 | Waterbody IDs missing from the official identifier layer | {db["wb_not_in_registry"]} | Added to `dim_waterbody` with `in_registry = false` |
| 15 | Waterbody names are not unique | {n(db["wb_shared_names"])} names shared by {n(db["wb_in_shared_names"])} waterbodies | Joins always use the identifier, never the name |

## 1. Waterbody identifiers

The Ontario Waterbody Location Identifier (`ZZ-EEEE-NNNNN`: UTM zone, easting, northing) is the
join key across stocking, ARA and regulations. `etl.normalize.normalize_lid` trims whitespace,
repairs separators and rejects anything that is not a 2-4-5 digit pattern in UTM zones 15-18.

| Check | Result |
|-------|--------|
| Rows in the official identifier layer | {n(wb["raw_rows"])} |
| Malformed identifiers in that layer | {wb["invalid_lid"]} |
| Duplicate identifiers in that layer | {wb["duplicate_lid_rows"]} |
| Identifier rows with no official name | {n(wb["no_official_name"])} |
| Malformed identifiers in stocking | {s["malformed_lid"]} |
| Malformed identifiers in ARA segments | {a["segments_malformed_lid"]} |
| Malformed identifiers in the regulation location sheet | {r["area_lid_invalid"]} |
| ARA summaries whose segments disagree on the identifier | {a["summaries_conflicting_lid"]} |

The identifiers themselves are clean. The real problem is **coverage**: where an identifier is
present it is well formed, but many records have none.

**Unmatched identifiers.** {db["wb_not_in_registry"]} identifiers used by other datasets do not exist in
the official layer ({db["wb_from_stocking"]} first seen in stocking, {db["wb_from_ara"]} in ARA,
{db["wb_from_regs"]} in the regulations). They are kept as `dim_waterbody` rows with
`in_registry = false` so that no fact is orphaned. {db["wb_no_point"]} of them have no coordinates
anywhere and so have no zone.

**Name ambiguity.** {n(db["wb_shared_names"])} names are shared by more than one waterbody (the most
common: {db["wb_top_name"]}). Any lookup by name - including `queries/04_lake_report_card.sql` -
can hit several lakes; that query picks the highest-scoring one and reports its identifier.

**Sparse lake attributes.** Only {n(db["wb_with_area"])} of {n(db["wb_total"])} waterbodies
({pct(db["wb_with_area"], db["wb_total"])}) have a surface area, because area and depth come from ARA
surveys. Per-hectare metrics are therefore NULL for most waters.

## 2. Fish stocking

Two layers are unioned: {n(s["raw_rows_historical"])} historical events and {n(s["raw_rows_recent"])}
recent ones, covering {s["year_min"]}-{s["year_max"]}. Years present in both layers:
{s["overlapping_years_between_layers"] or "none"}, so the union does not double count.

| Issue | Rows | Handling |
|-------|------|----------|
| No waterbody identifier | {n(s["null_lid"])} | `waterbody_key` NULL. All {n(db["stk_no_wb_hist"])} unresolved rows are historical |
| Coordinates missing or `0, 0` | {n(s["missing_or_invalid_coords"])} | Outside the Ontario bounding box -> NULL |
| No species | {s["null_species"]} | Dropped (cannot be placed on the fact table) |
| Year given as a range (`1992-1996`) with no date | {s["multi_year_labels"]} | First year of the range used |
| Zero fish stocked | {s["zero_fish_count"]} | Kept |
| No life stage | {n(s["null_stage"])} | Kept as NULL |
| No stocking purpose (historical) | {n(s["null_purpose_historical"])} | Kept as NULL; the recent layer has no purpose field at all |
| Same water, species, date, count, stage and strain under a different record ID | {n(s["possible_duplicate_events"])} | Flagged `possible_duplicate` |

After loading, {n(db["stk_no_wb"])} events ({pct(db["stk_no_wb"], db["stk_total"])}) have no waterbody
and {n(db["stk_no_geom"])} have no location at all. They carry {db["stk_no_wb_fish_pct"]}% of all fish
ever stocked, so province-wide totals include them while lake-level and map views cannot.

**Possible duplicates are not removed.** Pre-1974 records carry month-level dates, and hatcheries
routinely delivered identical lots to the same lake, so identical rows are plausible.
{n(s["possible_duplicate_events_with_lid"])} of the flagged rows have a waterbody identifier. Filter on
`possible_duplicate = false` for a conservative count.

**Fish counts are not comparable across eras.** The largest single event is
{db["stk_max_event"]}. Early stocking released eggs and fry by the million; modern stocking releases
far fewer yearlings. `queries/02_stocking_trend_by_decade.sql` reports the life-stage mix next to the
totals for this reason.

**Life stage** arrives in {s["stage_labels_raw"]} spellings (`Yearling (10-19 Months)`,
`Yearling (10-19 months)`, `Yearlings`, ...) and is harmonised to {s["stage_labels_clean"]}: Egg, Fry,
Fingerling, Yearling, Sub-adult, Juvenile/Adult, Adult.

**A typo in the source schema.** The recent layer's field is spelled `Unoffcial_Waterbody_Name`, and
unofficial names carry a literal ` (Unofficial Name)` suffix, which is stripped.

## 3. Species names

{sp["raw_spellings"]} distinct raw spellings across the four sources resolve to
{sp["canonical_species"]} canonical names ({sp["spellings_remapped"]} spellings changed).
Canonical species per source: ARA {sp["canonical_by_source"].get("ara")}, stocking
{sp["canonical_by_source"].get("stocking")}, advisories {sp["canonical_by_source"].get("advisory")},
regulations {sp["canonical_by_source"].get("regulations")}.

| Raw spelling | Canonical name |
|--------------|----------------|
{remap}

Other decisions:

- **Synonyms.** `Lake Herring`, `Lake Herring (Cisco)` and `Cisco (Lake Herring)` are one species
  (Cisco); `Burbot (Ling)` is Burbot.
- **Grouped regulation labels** are expanded to their member species so a lake's species list can be
  joined to its rules: `Walleye and Sauger or any combination`, `Largemouth and Smallmouth Bass or
  any combination`, `Pacific Salmon`, `Crappie`, `Sunfish`. {r["grouped_species_rules_expanded"]} rules
  were expanded; `species_raw` keeps the original label. The membership lists are my reading of the
  regulations summary, not a published lookup.
- **Not a species.** {sp["taxon_group_entries"]} entries are a family, genus, hybrid group or
  "unknown" (`Salmo sp.`, `Sunfishes`, `Cyprinidae hybrids`, `Unidentifiable`). They are flagged
  `is_taxon_group` and excluded from richness and diversity. They account for
  {n(db["pres_taxon_group"])} presence rows and {db["stk_taxon_group"]} stocking events.
- **Sport fish** ({sp["sport_fish"]}) are defined from the data: species that have a zone-wide season.
- **Species group** is a keyword classification written for this project; {sp["group_other"]} species
  fall into "Other".

## 4. Aquatic Resource Areas (species presence)

ARA is published as map segments: {n(a["polygon_segments"])} polygons and
{n(a["line_segments"])} lines that repeat the attributes of {n(a["summaries"])} survey summaries
(an average of {a["segments_per_summary"]} segments each). Counting segments would overstate species
occurrences several times over, so the fact table grain is summary x species
({n(a["species_rows"])} rows).

- {n(a["summaries_without_species"])} summaries ({pct(a["summaries_without_species"], a["summaries"])})
  have an empty species list. An empty list means "not surveyed or not recorded", **not** "no fish".
- {n(a["summaries_without_lid"])} summaries ({pct(a["summaries_without_lid"], a["summaries"])}) have
  no waterbody identifier - mostly streams. {n(db["pres_no_wb"])} presence rows
  ({pct(db["pres_no_wb"], db["pres_total"])}) therefore cannot be attached to a named waterbody.
- {n(a["segments_invalid_fmz"])} segments carry zone 0 or 99, which are not real zones. After
  falling back to the waterbody's zone, {n(db["pres_no_fmz"])} presence rows still have none.
- Stream geometry is not downloaded (species presence only), so streams without an identifier have
  no location in this warehouse.
- Species richness tracks **survey effort**. Zones with few surveyed waters look less diverse than
  they are; `vw_species_diversity_by_fmz` reports `surveyed_waters` beside every index.
- Lake polygons are generalised to about 20 m at download time. They are suitable for matching and
  display, not for measuring area.

## 5. Fishing access points

| Check | Result |
|-------|--------|
| Rows | {n(ap["raw_rows"])} |
| Duplicate OGF IDs | {ap["duplicate_ogf_id"]} |
| Missing geometry | {ap["missing_geometry"]} |
| No site name | {n(ap["no_site_name"])} ({pct(ap["no_site_name"], ap["raw_rows"])}) |
| Parking `Unknown` | {n(ap["unknown_has_parking"])} ({pct(ap["unknown_has_parking"], ap["raw_rows"])}) |
| User fee `Unknown` | {n(ap["unknown_has_user_fee"])} ({pct(ap["unknown_has_user_fee"], ap["raw_rows"])}) |
| Accessibility `Unknown` | {n(ap["unknown_is_accessible"])} ({pct(ap["unknown_is_accessible"], ap["raw_rows"])}) |

The amenity flags are mostly `Unknown`, so "has parking = No" cannot be told apart from "not
recorded". Dashboards should show them as known / unknown rather than yes / no.

**Matching.** Access points carry no waterbody identifier. Each is attached to the nearest
waterbody polygon within {config.MATCH_RADIUS_M} m: {n(db["acc_matched"])} of {n(db["acc_total"])}
match ({pct(db["acc_matched"], db["acc_total"])}), at a median of {db["acc_median_m"]} m and a 90th
percentile of {db["acc_p90_m"]} m. {db["acc_over_100m"]} matches are more than 100 m away and deserve
the least trust.

**Overlapping waterbodies.** The identifier layer nests features. {db["wb_group_features"]} group
features (entity type `Lakes`, `Ponds`, ... such as "Kawartha Lakes") overlap the individual lakes
inside them, and {n(db["wb_part_features"])} parts of a waterbody (`Bay`, `Narrows`, `Arm`, ...) overlap
the lake they belong to. A boat launch on Chemong Lake is therefore 0 m from two waterbodies.
Candidates are ranked by distance in 25 m bands; within a band a whole waterbody beats a part, a
part beats a group, then the smallest polygon wins. The same rule is used for sanctuaries and
advisory locations. The consequence: a launch in a named bay is credited to the lake, not the bay.

**Known limitation.** Only waterbodies in the identifier layer have polygons. An access point on a
lake that is not in that layer is either unmatched or attached to a neighbouring registered lake.
"No mapped access point" (used by the hidden-gems view) means none in this dataset, not that the
lake is unreachable.

## 6. Fishing regulations

Published as a workbook, not a service. Five of its sheets are modelled; `Non-Angling Methods` and
`Non-Canadian Regulations` are out of scope.

- **Free text.** {r["distinct_season_spellings"]} distinct season strings, mixing fixed dates
  (`Jan. 1 - Sept. 30`), relative dates (`3rd Sat. in May`, `Labour Day`), split seasons and spelled-out
  variants of the same rule. Only single ranges between two fixed dates are parsed to
  `season_open_md` / `season_close_md`: {n(r["season_texts_fully_parsed"])} of
  {n(r["season_texts"])} season values. Relative dates are left as text on purpose - resolving them
  needs a calendar year and getting a season wrong is worse than not parsing it.
- **Limits.** `S - n` / `C - n` (sport / conservation licence) are parsed for
  {n(r["limit_texts_parsed"])} of {n(r["limit_texts"])} values, tolerating `C-0` and an en dash.
  Size restrictions stay as text.
- **Exact duplicate rules:** {r["exact_duplicate_rules"]}, removed.
- **Many-to-many.** A rule applies to a regulation area, and one area covers up to
  {n(r["max_waterbodies_per_area"])} waterbodies. {n(r["area_lid_rows"])} area-waterbody pairs are
  stored in `bridge_regulation_waterbody`; joining rules to lakes without it would silently drop or
  multiply rows.
- **Rule areas with no location row:** {r["rule_areas_without_location"]}.
  {db["reg_areas_matched"]} of {db["reg_areas"]} exception / opportunity areas reach at least one waterbody.
- **Sanctuaries** have only a point. {db["sanct_matched"]} of {db["sanct"]} are attached to a waterbody
  within {config.MATCH_RADIUS_M} m. {r["sanctuaries_multi_zone_rows"]} sanctuary IDs appear more than
  once (different closure periods or zones) and are kept as separate rules.
- The workbook is the **current year only** (effective and expiry dates span one season). There is
  no regulation history.

## 7. Guide to Eating Ontario Fish

| Check | Result |
|-------|--------|
| Rows | {n(adv["raw_rows"])} |
| Locations | {n(adv["locations"])} |
| Duplicate rows at the grain (location x species x population x length) | {adv["duplicate_grain_rows"]} |
| Rows with coordinates that fail to parse | {adv["invalid_coords_rows"]} |
| Length classes that fail to parse | {adv["unparsed_length_category"]} |
| "Do not eat" rows (0 meals a month) | {n(adv["do_not_eat_rows"])} ({pct(adv["do_not_eat_rows"], adv["raw_rows"])}) |

- **Coordinates are packed degrees-minutes-seconds integers** (`420908` = 42 deg 09' 08") with the
  longitude sign omitted. Some values contain 60 seconds (`430260`), which is handled as a roll-over
  rather than rejected.
- **No waterbody identifier.** Locations are matched to the nearest waterbody within
  {config.MATCH_RADIUS_M} m ({db["adv_spatial"]} locations), then by identical official name within
  10 km ({db["adv_name"]} locations). {db["adv_unmatched"]} locations
  ({n(db["adv_unmatched_rows"])} rows) stay unmatched and appear only in the advisory map.
- **Several guide locations per waterbody.** {db["adv_shared_wb"]} waterbodies have more than one
  guide location (basins of a large lake, reaches of a river). The lake report card averages across
  them.
- {adv["location_names_reused"]} location names are used by more than one location, so the guide's
  own location ID is the key.
- Advice differs by fish length and by population (general / sensitive). An average over length
  classes is a summary for ranking, **not consumption advice**: always check the official guide.

## 8. What the tests enforce

`pytest` checks the normalisation rules above, the transform grain (no duplicate keys, no row loss
without a counter) and, when a database is available, that fact row counts equal their staging row
counts and that every exported CSV matches its view. See `tests/`.
"""


def run(engine=None) -> str:
    engine = engine or get_engine()
    metrics = json.loads((config.PROCESSED_DIR / "dq_metrics.json").read_text())
    db = collect_db_metrics(engine)
    out = render(metrics, db)
    config.DOCS_DIR.mkdir(exist_ok=True)
    (config.DOCS_DIR / "data_quality.md").write_text(out)
    log.info("wrote docs/data_quality.md")
    return out


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()


if __name__ == "__main__":
    main()
