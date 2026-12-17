# Tableau Public dashboards

Four dashboards built on the CSVs in [`/exports`](../exports). This file is the build spec; the
published links are in the main [README](../README.md).

> **Status:** the dashboards have not been published yet and `screenshots/` is empty. The specs
> below are ready to build from. After publishing, save a PNG of each dashboard to
> `tableau/screenshots/` using the file names given and replace the placeholder links in the README.

## Connecting the data

1. Tableau Public -> Connect -> Text file -> pick a CSV from `/exports`.
2. Set `latitude` / `longitude` to geographic roles (Latitude, Longitude).
3. Set `fmz_id`, `stocking_year` and `decade` to **Dimension** (Tableau imports them as measures).
4. Relate tables on `waterbody_lid` (and `fmz_id` for zone tables). Use relationships, not joins,
   so row-level stocking does not multiply the report card.

Tableau Public caps a data source at 15 million rows; the largest extract here is about 173,000.

## 1. Find a lake  (`screenshots/01_find_a_lake.png`)

**Question:** where should I fish for a given species near me?

- **Data:** `lake_report_card.csv` related to `waterbody_species.csv` and `access_points.csv`
- **Map:** one mark per lake, colour = `grade`, size = `sport_species_count`
- **Filters:** `species_name` (from `waterbody_species`), `fmz_id`, `grade`, "has access point"
  (`access_points > 0`), "recently stocked" (`stocking_events_recent > 0`)
- **Tooltip:** name, area, sport species list, last stocked year, access points, average meals a month
- **Side panel:** a bar of the four component scores for the selected lake
- **Caption:** the score is a project heuristic, not an official rating

## 2. A century of stocking  (`screenshots/02_stocking_history.png`)

**Question:** how has Ontario's stocking programme changed?

- **Data:** `stocking_by_year_species.csv`, `stocking_events.csv`
- **Area chart:** `fish_stocked` by `stocking_year`, stacked by `species_group`
- **Line:** `stocking_events` by year on a second axis - events hold steady while fish counts fall
- **Bar:** life-stage share by `decade` (from `stocking_events`) - the shift from fry to yearlings
  explains the fall
- **Map:** stocking events, with a `decade` page control to animate
- **Filters:** `species_name`, `fmz_id`
- **Annotation:** counts before the 1970s are dominated by eggs and fry and are not comparable
  fish-for-fish with modern numbers

## 3. Hidden gems  (`screenshots/03_hidden_gems.png`)

**Question:** which stocked waters have no mapped public access?

- **Data:** `hidden_gems.csv`, `access_points.csv`
- **Map:** hidden gems (size = `fish_stocked_recent`, colour = `remoteness_quartile`) over access
  points drawn as small grey marks
- **Ranked table:** top waters by zone with `species_stocked_recent`, `nearest_access_km`,
  `last_stocked_year`
- **Scatter:** `nearest_access_km` against `fish_stocked_recent`
- **Filters:** `fmz_id`, species stocked
- **Caption:** "no mapped access" means none in the provincial access-point dataset; many of these
  waters are reached by road or trail that is simply not recorded

## 4. Zones, rules and what is safe to eat  (`screenshots/04_zones_and_advisories.png`)

**Question:** how do the zones differ in fish, rules and eating advice?

- **Data:** `species_diversity_by_fmz.csv`, `zone_regulations.csv`, `advisory_summary.csv`
- **Bar:** `species_richness` by zone, with `surveyed_waters` beside it to show survey effort
- **Highlight table:** zone x species, text = `season_text`, colour = `sport_limit`
- **Map:** advisory locations for one selected species, colour = `avg_meals_general`
  (red = 0, green = 16 or more)
- **Filters:** `species_name` (drives both the table and the map), `fmz_id`
- **Caption:** summary only - always check the official regulations and the Guide to Eating
  Ontario Fish before fishing or eating your catch

## Attribution on every dashboard

Place this line in each dashboard's footer:

> Contains information licensed under the Open Government Licence – Ontario. Independent project,
> not affiliated with or endorsed by the Government of Ontario.
