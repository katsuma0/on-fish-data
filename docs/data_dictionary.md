# Data dictionary

Three layers: **staging** (`stg.*`, cleaned source tables), the **star schema** (`dim_*`, `fact_*`)
and the **views** that are exported to `exports/*.csv` for Tableau Public. Diagram: [erd.md](erd.md).
Known issues per source: [data_quality.md](data_quality.md).

## Sources

| Source | Publisher endpoint | Format | Feeds |
|--------|--------------------|--------|-------|
| Fish stocking data for recreational purposes | `services1.arcgis.com/TJH5KDher0W13Kgo/.../FishStockingDataForRecreationalPurposes/FeatureServer/0` | ArcGIS REST | `fact_stocking` |
| Historical fish stocking data | `services1.arcgis.com/TJH5KDher0W13Kgo/.../Historical_Fish_Stocking_Data/FeatureServer/0` | ArcGIS REST | `fact_stocking` |
| Aquatic resource area polygon segment | `ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA/LIO_Open07/MapServer/2` | ArcGIS REST (GeoJSON) | `fact_species_presence`, `dim_waterbody` |
| Aquatic resource area line segment | `.../LIO_Open07/MapServer/1` | ArcGIS REST (attributes only) | `fact_species_presence` |
| Fishing access point | `.../LIO_Open07/MapServer/15` | ArcGIS REST (GeoJSON) | `fact_access_point` |
| Fisheries management zone | `.../LIO_Open07/MapServer/14` | ArcGIS REST (GeoJSON) | `dim_fmz` |
| Ontario waterbody location identifier | `.../LIO_Open08/MapServer/17` | ArcGIS REST (GeoJSON) | `dim_waterbody` |
| Recreational fishing regulations data | `data.ontario.ca/dataset/recreational-fishing-regulations-data` | XLSX (no REST service) | `fact_regulation`, bridge |
| Guide to Eating Ontario Fish: advisory database | `data.ontario.ca/dataset/guide-to-eating-ontario-fish-advisory-database` | CSV (no REST service) | `fact_advisory` |

The exact URLs live in [`etl/config.py`](../etl/config.py). The two file sources are resolved
through the data.ontario.ca catalogue API at run time because the file name changes every year.

## Dimensions

### `dim_waterbody` - one row per Waterbody Location Identifier

| Column | Type | Description |
|--------|------|-------------|
| `waterbody_key` | int | Surrogate key |
| `waterbody_lid` | text | Ontario Waterbody Location Identifier, `ZZ-EEEE-NNNNN` (UTM zone, easting, northing). Natural key |
| `display_name` | text | Official name, else unofficial name, else `Unnamed waterbody <lid>` |
| `official_name`, `french_name`, `unofficial_name` | text | Names as published |
| `entity_type` | text | Lake, River, Creek, ... (identifier layer), else the ARA waterbody type |
| `is_named` | boolean | False when only the placeholder name exists |
| `township`, `district` | text | Geographic township; territorial district, else county / region |
| `fmz_key` | smallint | Zone containing the reference point; ARA's zone attribute as fallback |
| `latitude`, `longitude` | double | Reference point, WGS84 |
| `surface_area_ha`, `max_depth_m`, `mean_depth_m`, `secchi_depth_m` | numeric | From the ARA survey summary; NULL for most waters |
| `thermal_regime` | text | Cold / Cool / Warm (ARA) |
| `has_polygon` | boolean | A polygon is stored in `geom` |
| `in_registry` | boolean | Present in the official identifier layer |
| `first_seen_in` | text | Source that contributed the row: `waterbody_identifier`, `ara`, `stocking`, `regulations` |
| `geom_point` | geometry(Point, 4326) | Reference point |
| `geom` | geometry(MultiPolygon, 4326) | Outline, generalised to ~20 m |

### `dim_species` - one row per canonical species name

| Column | Type | Description |
|--------|------|-------------|
| `species_key` | int | Surrogate key |
| `species_name` | text | Canonical English common name |
| `species_name_fr` | text | French name where a source supplies one |
| `species_group` | text | Project classification: Trout, Salmon & Whitefish; Bass & Sunfish; Pike & Muskellunge; Perch, Walleye & Darters; Catfish; Minnows & Carp; Suckers; Temperate Bass; Other |
| `is_sport_fish` | boolean | Has a zone-wide season in the regulations |
| `is_taxon_group` | boolean | Family, genus, hybrid group or unknown rather than one species |
| `advisory_species_code` | int | Species code used by the Guide to Eating Ontario Fish |

`species_alias (raw_name, species_key)` maps every raw spelling to its canonical species.

### `dim_fmz` - one row per Fisheries Management Zone

| Column | Type | Description |
|--------|------|-------------|
| `fmz_key` | smallint | Surrogate key |
| `fmz_id` | smallint | Zone number, 1-20 |
| `fmz_name` | text | `FMZ 15` |
| `area_km2` | numeric | Geodesic area |
| `geom` | geometry(MultiPolygon, 4326) | Zone boundary, generalised to ~100 m |

## Facts

### `fact_stocking`

| Column | Type | Description |
|--------|------|-------------|
| `source` | text | `recent` (2016 onward layer) or `historical` (1905-2015 layer) |
| `source_record_id` | text | `ObjectId` (recent) or `Stocking_ID` (historical); unique with `source` |
| `waterbody_key` | int | Stocked waterbody; NULL when the record has no identifier |
| `species_key`, `fmz_key` | int | Dimension keys |
| `stocking_year` | smallint | Year; first year when the source gives a range |
| `stocking_date` | date | Historical layer only |
| `fish_count` | bigint | Number of fish (or eggs) released |
| `developmental_stage` | text | Harmonised: Egg, Fry, Fingerling, Yearling, Sub-adult, Juvenile/Adult, Adult |
| `stocking_purpose`, `stock_strain`, `mean_weight_g` | | Historical layer only |
| `district` | text | MNR district as published |
| `waterbody_name_raw` | text | Name from the stocking record (useful when `waterbody_key` is NULL) |
| `possible_duplicate` | boolean | Identical to an earlier record apart from its ID |
| `geom` | geometry(Point) | Stocking coordinates, else the waterbody reference point |

### `fact_species_presence`

| Column | Type | Description |
|--------|------|-------------|
| `ara_summary_id` | bigint | ARA survey summary; unique with `species_key` |
| `ara_ident` | text | ARA identifier, e.g. `AP-0034-PEC` |
| `segment_type` | text | `polygon` (lakes, wide rivers) or `line` (streams) |
| `waterbody_type` | text | Lake or Pond, Stream or River, Combination, Drain, Wetland |
| `waterbody_key` | int | NULL when the summary has no identifier (most streams) |
| `species_key`, `fmz_key` | int | Dimension keys |

Presence means "recorded at least once". Absence of a row is **not** evidence of absence.

### `fact_access_point`

| Column | Type | Description |
|--------|------|-------------|
| `ogf_id` | bigint | Publisher's feature ID |
| `site_name`, `access_type` | text | Name; Boat Launch, Shore Fishing, ... |
| `has_parking`, `has_user_fee`, `is_accessible` | text | Yes / No / Unknown (mostly Unknown) |
| `ownership_type`, `material_type` | text | As published |
| `waterbody_key` | int | Nearest waterbody within `MATCH_RADIUS_M` (500 m) |
| `match_distance_m` | numeric | Distance to that waterbody |
| `fmz_key` | smallint | Zone containing the point |
| `geom` | geometry(Point) | Location |

### `fact_regulation`

| Column | Type | Description |
|--------|------|-------------|
| `scope` | text | `zone_wide`, `waterbody_exception`, `additional_opportunity`, `fish_sanctuary` |
| `fmz_key` | smallint | Zone the rule belongs to |
| `regulation_area_id` | bigint | OGF ID of the regulation area or sanctuary; NULL for zone-wide rules |
| `area_description` | text | Publisher's description of the area |
| `species_key` | int | NULL = applies to all species |
| `species_raw` | text | Label as published (may be a group, e.g. `Pacific Salmon`) |
| `season_text` | text | Season exactly as published; for sanctuaries, the closure text |
| `season_open_md`, `season_close_md` | text | `MM-DD`, only for a single range between fixed dates |
| `is_open_all_year`, `is_closed_all_year` | boolean | Parsed flags |
| `limit_text`, `limit_type` | text | Limit as published and the licence it applies to |
| `sport_limit`, `conservation_limit` | smallint | Parsed from `S - n` / `C - n` |
| `size_limit_text`, `bait_restriction`, `gear_restriction`, `other_restriction` | text | As published |
| `effective_date`, `expiry_date` | date | Regulation year |

`bridge_regulation_waterbody (regulation_area_id, waterbody_key, match_method)` links areas to
waterbodies: `lid` from the workbook's location sheet, `spatial` for sanctuaries.

### `fact_advisory`

| Column | Type | Description |
|--------|------|-------------|
| `guide_year` | smallint | Edition of the guide |
| `guide_location_id` | bigint | The guide's own location code |
| `location_name`, `location_description` | text | As published |
| `waterbody_key` | int | Matched waterbody; NULL if unmatched |
| `match_method`, `match_distance_m` | | `spatial` (within 500 m) or `name` (same name within 10 km) |
| `species_key`, `fmz_key` | int | Dimension keys |
| `population_type` | text | `General` or `Sensitive` (children, people who may become pregnant) |
| `length_category`, `length_min_cm`, `length_max_cm` | | Fish length class |
| `meals_per_month` | smallint | Advised maximum: 0 (do not eat), 1, 2, 4, 8, 12, 16, 32 |
| `advisory_cause` | text | Contaminant driving the advice (Mercury, PCB, PFAS, ...) |

## Exports (Tableau extracts)

| File | Source view | One row is |
|------|-------------|-----------|
| `lake_report_card.csv` | `mv_lake_report_card` | a waterbody with at least one fact |
| `stocking_events.csv` | `vw_stocking_events` | a stocking event |
| `stocking_by_year_species.csv` | `vw_stocking_by_year_species` | year x species x zone |
| `waterbody_species.csv` | `vw_waterbody_species` | waterbody x species |
| `species_diversity_by_fmz.csv` | `vw_species_diversity_by_fmz` | a zone |
| `hidden_gems.csv` | `vw_hidden_gems` | a top-25-in-zone stocked water with no mapped access |
| `access_points.csv` | `vw_access_points` | an access point |
| `advisory_summary.csv` | `vw_advisory_summary` | guide location x species |
| `zone_regulations.csv` | `vw_zone_regulations` | zone x species x season |

### `lake_report_card.csv`

| Column | Description |
|--------|-------------|
| `waterbody_lid`, `waterbody_name`, `is_named`, `entity_type`, `fmz_id`, `district`, `township`, `latitude`, `longitude` | Identity and location |
| `surface_area_ha`, `max_depth_m`, `mean_depth_m`, `thermal_regime` | Physical attributes (often NULL) |
| `species_count` | Distinct species recorded (taxon groups excluded) |
| `sport_species_count`, `sport_species` | Sport fish recorded, and their names |
| `stocking_events`, `fish_stocked_total`, `first_stocked_year`, `last_stocked_year` | All-time stocking |
| `stocking_events_recent`, `fish_stocked_recent`, `species_stocked_recent` | Last 10 stocking years in the data |
| `access_points`, `boat_launches`, `has_parking` | Matched access points |
| `exception_rules`, `has_sanctuary`, `has_additional_opportunity` | Lake-specific regulations |
| `advisory_species`, `avg_meals_general`, `pct_do_not_eat` | Eating advisories (general population) |
| `score_species` | 0-100 percentile of `sport_species_count` |
| `score_stocking` | 0-100 percentile of recent stocking |
| `score_access` | 0-100: 40 per access point, +20 per boat launch, +20 for parking, capped |
| `score_eating` | 0-100: average meals a month scaled so 16+ = 100; 50 when no advisory data |
| `fishing_score` | 0.35 species + 0.25 stocking + 0.20 access + 0.20 eating |
| `grade` | A (70+), B (55+), C (40+), D (25+), E |

`fishing_score` and `grade` are a **project heuristic** for ranking and filtering. They are not an
official rating of any waterbody.

### Other exports

- **`stocking_events.csv`** - `source`, `stocking_year`, `decade`, `stocking_date`, `species_name`,
  `species_group`, `fish_count`, `developmental_stage`, `stocking_purpose`, `waterbody_lid`,
  `waterbody_name`, `fmz_id`, `district`, `latitude`, `longitude`.
- **`stocking_by_year_species.csv`** - `stocking_year`, `decade`, `species_name`, `species_group`,
  `fmz_id`, `stocking_events`, `waterbodies_stocked`, `fish_stocked`.
- **`waterbody_species.csv`** - `waterbody_lid`, `waterbody_name`, `entity_type`, `fmz_id`,
  `species_name`, `species_group`, `is_sport_fish`, `latitude`, `longitude`.
- **`species_diversity_by_fmz.csv`** - `fmz_id`, `fmz_name`, `area_km2`, `surveyed_waters`,
  `species_richness`, `sport_species`, `shannon_index` (H' = -sum p ln p), `evenness` (H' / ln S),
  `avg_species_per_water`, `richness_rank`, `top_5_species`.
- **`hidden_gems.csv`** - `fmz_id`, `rank_in_fmz`, `waterbody_lid`, `waterbody_name`, `district`,
  `latitude`, `longitude`, `surface_area_ha`, `species_stocked_recent`, `stocking_events_recent`,
  `fish_stocked_recent`, `fish_per_ha_recent`, `last_stocked_year`, `nearest_access_km`,
  `remoteness_quartile` (1 = most remote), `pct_of_fmz_hidden_stocking`, `candidates_in_fmz`,
  `sport_species_count`, `fishing_score`.
- **`access_points.csv`** - `ogf_id`, `site_name`, `access_type`, `has_parking`, `has_user_fee`,
  `is_accessible`, `ownership_type`, `waterbody_lid`, `waterbody_name`, `match_distance_m`,
  `fmz_id`, `latitude`, `longitude`.
- **`advisory_summary.csv`** - `guide_location_id`, `location_name`, `waterbody_lid`, `fmz_id`,
  `species_name`, `species_group`, `length_classes_tested`, `min_meals_general`,
  `max_meals_general`, `avg_meals_general`, `min_meals_sensitive`, `avg_meals_sensitive`,
  `do_not_eat_from_cm`, `main_cause`, `latitude`, `longitude`.
- **`zone_regulations.csv`** - `fmz_id`, `species_name`, `regulation_label`, `season_text`,
  `season_open_md`, `season_close_md`, `is_open_all_year`, `is_closed_all_year`, `sport_limit`,
  `conservation_limit`, `limit_text`.

`exports/manifest.json` records when the files were generated and their row counts.
