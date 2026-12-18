-- =============================================================================
-- ontario-fish-finder :: analytical views (the Tableau Public extracts)
-- Every view here is exported to exports/<view name without prefix>.csv
-- =============================================================================
DROP MATERIALIZED VIEW IF EXISTS mv_lake_report_card CASCADE;
DROP VIEW IF EXISTS vw_stocking_events, vw_stocking_by_year_species, vw_waterbody_species,
                    vw_species_diversity_by_fmz, vw_access_points, vw_advisory_summary,
                    vw_zone_regulations, vw_hidden_gems CASCADE;

-- ---------------------------------------------------------------------------
-- Stocking: one row per event, flattened for mapping
-- ---------------------------------------------------------------------------
CREATE VIEW vw_stocking_events AS
SELECT f.stocking_key,
       f.source,
       f.stocking_year,
       f.stocking_year / 10 * 10            AS decade,
       f.stocking_date,
       sp.species_name,
       sp.species_group,
       f.fish_count,
       f.developmental_stage,
       f.stocking_purpose,
       w.waterbody_lid,
       COALESCE(w.display_name, f.waterbody_name_raw, 'Unknown waterbody') AS waterbody_name,
       z.fmz_id,
       f.district,
       round(ST_Y(f.geom)::numeric, 5)      AS latitude,
       round(ST_X(f.geom)::numeric, 5)      AS longitude
FROM fact_stocking f
JOIN dim_species sp USING (species_key)
LEFT JOIN dim_waterbody w USING (waterbody_key)
LEFT JOIN dim_fmz z ON z.fmz_key = f.fmz_key;

-- Stocking trend: year x species x zone
CREATE VIEW vw_stocking_by_year_species AS
SELECT f.stocking_year,
       f.stocking_year / 10 * 10            AS decade,
       sp.species_name,
       sp.species_group,
       z.fmz_id,
       count(*)                             AS stocking_events,
       count(DISTINCT f.waterbody_key)      AS waterbodies_stocked,
       sum(f.fish_count)                    AS fish_stocked
FROM fact_stocking f
JOIN dim_species sp USING (species_key)
LEFT JOIN dim_fmz z ON z.fmz_key = f.fmz_key
GROUP BY 1, 2, 3, 4, 5;

-- ---------------------------------------------------------------------------
-- Species presence: one row per identified waterbody x species
-- (ARA summaries without a waterbody ID are excluded here but still count in
--  the zone-level diversity view.)
-- ---------------------------------------------------------------------------
CREATE VIEW vw_waterbody_species AS
SELECT DISTINCT
       w.waterbody_lid,
       w.display_name                       AS waterbody_name,
       w.entity_type,
       z.fmz_id,
       sp.species_name,
       sp.species_group,
       sp.is_sport_fish,
       round(w.latitude::numeric, 5)        AS latitude,
       round(w.longitude::numeric, 5)       AS longitude
FROM fact_species_presence p
JOIN dim_waterbody w USING (waterbody_key)
JOIN dim_species sp USING (species_key)
LEFT JOIN dim_fmz z ON z.fmz_key = w.fmz_key
WHERE NOT sp.is_taxon_group;

-- ---------------------------------------------------------------------------
-- Species diversity by Fisheries Management Zone
-- ---------------------------------------------------------------------------
CREATE VIEW vw_species_diversity_by_fmz AS
WITH per_zone AS (
    SELECT p.fmz_key,
           count(DISTINCT p.ara_summary_id)                                  AS surveyed_waters,
           count(DISTINCT p.species_key) FILTER (WHERE NOT sp.is_taxon_group) AS species_richness,
           count(DISTINCT p.species_key) FILTER (WHERE sp.is_sport_fish)      AS sport_species,
           count(*) FILTER (WHERE NOT sp.is_taxon_group)                      AS occurrences
    FROM fact_species_presence p
    JOIN dim_species sp USING (species_key)
    WHERE p.fmz_key IS NOT NULL
    GROUP BY p.fmz_key
),
freq AS (       -- occurrences of each species in each zone
    SELECT p.fmz_key, p.species_key, count(*)::numeric AS n
    FROM fact_species_presence p
    JOIN dim_species sp USING (species_key)
    WHERE p.fmz_key IS NOT NULL AND NOT sp.is_taxon_group
    GROUP BY 1, 2
),
shannon AS (    -- Shannon index H' = -sum(p_i * ln p_i)
    SELECT fmz_key,
           -sum((n / total) * ln(n / total)) AS shannon_index
    FROM (SELECT f.*, sum(n) OVER (PARTITION BY fmz_key) AS total FROM freq f) t
    GROUP BY fmz_key
),
top_species AS (
    SELECT fmz_key, string_agg(species_name, ', ' ORDER BY n DESC) AS top_5_species
    FROM (
        SELECT f.fmz_key, sp.species_name, f.n,
               row_number() OVER (PARTITION BY f.fmz_key ORDER BY f.n DESC, sp.species_name) AS rn
        FROM freq f JOIN dim_species sp USING (species_key)
    ) r
    WHERE rn <= 5
    GROUP BY fmz_key
)
SELECT z.fmz_id,
       z.fmz_name,
       z.area_km2,
       pz.surveyed_waters,
       pz.species_richness,
       pz.sport_species,
       round(s.shannon_index, 3)                                        AS shannon_index,
       round(s.shannon_index / NULLIF(ln(pz.species_richness::numeric), 0), 3)   AS evenness,
       round(pz.occurrences::numeric / pz.surveyed_waters, 2)           AS avg_species_per_water,
       dense_rank() OVER (ORDER BY pz.species_richness DESC)            AS richness_rank,
       t.top_5_species
FROM dim_fmz z
JOIN per_zone pz USING (fmz_key)
JOIN shannon s USING (fmz_key)
JOIN top_species t USING (fmz_key);

-- ---------------------------------------------------------------------------
-- Access points
-- ---------------------------------------------------------------------------
CREATE VIEW vw_access_points AS
SELECT a.ogf_id,
       COALESCE(a.site_name, 'Unnamed access point') AS site_name,
       a.access_type,
       a.has_parking,
       a.has_user_fee,
       a.is_accessible,
       a.ownership_type,
       w.waterbody_lid,
       w.display_name                       AS waterbody_name,
       a.match_distance_m,
       z.fmz_id,
       round(ST_Y(a.geom)::numeric, 5)      AS latitude,
       round(ST_X(a.geom)::numeric, 5)      AS longitude
FROM fact_access_point a
LEFT JOIN dim_waterbody w USING (waterbody_key)
LEFT JOIN dim_fmz z ON z.fmz_key = a.fmz_key;

-- ---------------------------------------------------------------------------
-- Consumption advisories: one row per guide location x species
-- meals_per_month: 0 = do not eat ... 32 = least restrictive
-- ---------------------------------------------------------------------------
CREATE VIEW vw_advisory_summary AS
SELECT a.guide_location_id,
       a.location_name,
       w.waterbody_lid,
       z.fmz_id,
       sp.species_name,
       sp.species_group,
       count(DISTINCT a.length_category)                                         AS length_classes_tested,
       min(a.meals_per_month) FILTER (WHERE a.population_type = 'General')       AS min_meals_general,
       max(a.meals_per_month) FILTER (WHERE a.population_type = 'General')       AS max_meals_general,
       round(avg(a.meals_per_month) FILTER (WHERE a.population_type = 'General'), 1) AS avg_meals_general,
       min(a.meals_per_month) FILTER (WHERE a.population_type = 'Sensitive')     AS min_meals_sensitive,
       round(avg(a.meals_per_month) FILTER (WHERE a.population_type = 'Sensitive'), 1) AS avg_meals_sensitive,
       -- smallest size class at which the general population should not eat the fish
       min(a.length_min_cm) FILTER (WHERE a.population_type = 'General' AND a.meals_per_month = 0)
                                                                                 AS do_not_eat_from_cm,
       mode() WITHIN GROUP (ORDER BY a.advisory_cause)                           AS main_cause,
       round(ST_Y(a.geom)::numeric, 5)                                           AS latitude,
       round(ST_X(a.geom)::numeric, 5)                                           AS longitude
FROM fact_advisory a
JOIN dim_species sp USING (species_key)
LEFT JOIN dim_waterbody w USING (waterbody_key)
LEFT JOIN dim_fmz z ON z.fmz_key = a.fmz_key
GROUP BY a.guide_location_id, a.location_name, w.waterbody_lid, z.fmz_id,
         sp.species_name, sp.species_group, a.geom;

-- ---------------------------------------------------------------------------
-- Zone-wide seasons and limits: one row per zone x species x season
-- ---------------------------------------------------------------------------
CREATE VIEW vw_zone_regulations AS
SELECT z.fmz_id,
       sp.species_name,
       r.species_raw                                AS regulation_label,
       r.season_text,
       r.season_open_md,
       r.season_close_md,
       bool_or(r.is_open_all_year)                  AS is_open_all_year,
       bool_or(r.is_closed_all_year)                AS is_closed_all_year,
       max(r.sport_limit)                           AS sport_limit,
       max(r.conservation_limit)                    AS conservation_limit,
       string_agg(DISTINCT r.limit_text, ' | ')     AS limit_text
FROM fact_regulation r
JOIN dim_fmz z USING (fmz_key)
JOIN dim_species sp USING (species_key)
WHERE r.scope = 'zone_wide'
GROUP BY 1, 2, 3, 4, 5, 6;

-- ---------------------------------------------------------------------------
-- Lake report card: one row per waterbody that has at least one fact
-- Materialized because five fact tables are rolled up; refreshed on each load.
-- "Recent" = the last 10 stocking years present in the data.
-- ---------------------------------------------------------------------------
CREATE MATERIALIZED VIEW mv_lake_report_card AS
WITH bounds AS (
    SELECT max(stocking_year) AS max_year FROM fact_stocking
),
species AS (
    SELECT p.waterbody_key,
           count(DISTINCT p.species_key) FILTER (WHERE NOT sp.is_taxon_group) AS species_count,
           count(DISTINCT p.species_key) FILTER (WHERE sp.is_sport_fish)      AS sport_species_count,
           string_agg(DISTINCT sp.species_name, ', ') FILTER (WHERE sp.is_sport_fish) AS sport_species
    FROM fact_species_presence p
    JOIN dim_species sp USING (species_key)
    WHERE p.waterbody_key IS NOT NULL
    GROUP BY p.waterbody_key
),
stocking AS (
    SELECT f.waterbody_key,
           count(*)                                                           AS stocking_events,
           sum(f.fish_count)                                                  AS fish_stocked_total,
           min(f.stocking_year)                                               AS first_stocked_year,
           max(f.stocking_year)                                               AS last_stocked_year,
           count(*) FILTER (WHERE f.stocking_year > b.max_year - 10)          AS stocking_events_recent,
           COALESCE(sum(f.fish_count) FILTER (WHERE f.stocking_year > b.max_year - 10), 0)
                                                                              AS fish_stocked_recent,
           string_agg(DISTINCT sp.species_name, ', ')
               FILTER (WHERE f.stocking_year > b.max_year - 10)               AS species_stocked_recent
    FROM fact_stocking f
    CROSS JOIN bounds b
    JOIN dim_species sp USING (species_key)
    WHERE f.waterbody_key IS NOT NULL
    GROUP BY f.waterbody_key
),
access AS (
    SELECT waterbody_key,
           count(*)                                                AS access_points,
           count(*) FILTER (WHERE access_type ILIKE '%boat%')      AS boat_launches,
           bool_or(has_parking = 'Yes')                            AS has_parking
    FROM fact_access_point
    WHERE waterbody_key IS NOT NULL
    GROUP BY waterbody_key
),
regs AS (
    SELECT b.waterbody_key,
           count(*) FILTER (WHERE r.scope = 'waterbody_exception')         AS exception_rules,
           bool_or(r.scope = 'fish_sanctuary')                             AS has_sanctuary,
           bool_or(r.scope = 'additional_opportunity')                     AS has_additional_opportunity
    FROM bridge_regulation_waterbody b
    JOIN fact_regulation r USING (regulation_area_id)
    GROUP BY b.waterbody_key
),
advisory AS (
    SELECT waterbody_key,
           count(DISTINCT species_key)                                             AS advisory_species,
           round(avg(meals_per_month) FILTER (WHERE population_type = 'General'), 1) AS avg_meals_general,
           round(100.0 * count(*) FILTER (WHERE population_type = 'General' AND meals_per_month = 0)
                 / NULLIF(count(*) FILTER (WHERE population_type = 'General'), 0), 1) AS pct_do_not_eat
    FROM fact_advisory
    WHERE waterbody_key IS NOT NULL
    GROUP BY waterbody_key
),
base AS (
    SELECT w.waterbody_key, w.waterbody_lid, w.display_name AS waterbody_name, w.is_named,
           w.entity_type, z.fmz_id, w.district, w.township,
           round(w.latitude::numeric, 5) AS latitude, round(w.longitude::numeric, 5) AS longitude,
           w.surface_area_ha, w.max_depth_m, w.mean_depth_m, w.thermal_regime,
           COALESCE(s.species_count, 0)        AS species_count,
           COALESCE(s.sport_species_count, 0)  AS sport_species_count,
           s.sport_species,
           COALESCE(st.stocking_events, 0)     AS stocking_events,
           COALESCE(st.fish_stocked_total, 0)  AS fish_stocked_total,
           st.first_stocked_year, st.last_stocked_year,
           COALESCE(st.stocking_events_recent, 0) AS stocking_events_recent,
           COALESCE(st.fish_stocked_recent, 0)    AS fish_stocked_recent,
           st.species_stocked_recent,
           COALESCE(a.access_points, 0)        AS access_points,
           COALESCE(a.boat_launches, 0)        AS boat_launches,
           COALESCE(a.has_parking, false)      AS has_parking,
           COALESCE(r.exception_rules, 0)      AS exception_rules,
           COALESCE(r.has_sanctuary, false)    AS has_sanctuary,
           COALESCE(r.has_additional_opportunity, false) AS has_additional_opportunity,
           COALESCE(ad.advisory_species, 0)    AS advisory_species,
           ad.avg_meals_general, ad.pct_do_not_eat
    FROM dim_waterbody w
    LEFT JOIN dim_fmz z USING (fmz_key)
    LEFT JOIN species  s  USING (waterbody_key)
    LEFT JOIN stocking st USING (waterbody_key)
    LEFT JOIN access   a  USING (waterbody_key)
    LEFT JOIN regs     r  USING (waterbody_key)
    LEFT JOIN advisory ad USING (waterbody_key)
    WHERE s.waterbody_key IS NOT NULL OR st.waterbody_key IS NOT NULL
       OR a.waterbody_key IS NOT NULL OR ad.waterbody_key IS NOT NULL
),
scored AS (
    -- Four 0-100 component scores (percentile within the scored population).
    SELECT b.*,
           round(100 * percent_rank() OVER (ORDER BY sport_species_count))::int                 AS score_species,
           round(100 * percent_rank() OVER (ORDER BY stocking_events_recent, fish_stocked_recent))::int AS score_stocking,
           LEAST(100, access_points * 40 + boat_launches * 20 + CASE WHEN has_parking THEN 20 ELSE 0 END) AS score_access,
           -- no advisory data = neutral 50, otherwise scaled meals/month (16+ = 100)
           CASE WHEN avg_meals_general IS NULL THEN 50
                ELSE LEAST(100, round(avg_meals_general * 100 / 16.0))::int END                 AS score_eating
    FROM base b
)
SELECT s.*,
       round(0.35 * score_species + 0.25 * score_stocking + 0.20 * score_access + 0.20 * score_eating)::int
           AS fishing_score,
       CASE WHEN 0.35 * score_species + 0.25 * score_stocking + 0.20 * score_access + 0.20 * score_eating >= 70 THEN 'A'
            WHEN 0.35 * score_species + 0.25 * score_stocking + 0.20 * score_access + 0.20 * score_eating >= 55 THEN 'B'
            WHEN 0.35 * score_species + 0.25 * score_stocking + 0.20 * score_access + 0.20 * score_eating >= 40 THEN 'C'
            WHEN 0.35 * score_species + 0.25 * score_stocking + 0.20 * score_access + 0.20 * score_eating >= 25 THEN 'D'
            ELSE 'E' END AS grade
FROM scored s;

CREATE UNIQUE INDEX mv_lake_report_card_pk  ON mv_lake_report_card (waterbody_key);
CREATE INDEX mv_lake_report_card_lid_ix     ON mv_lake_report_card (waterbody_lid);
CREATE INDEX mv_lake_report_card_name_ix    ON mv_lake_report_card (lower(waterbody_name));

-- ---------------------------------------------------------------------------
-- Hidden gems: recently stocked waters with no mapped access point,
-- ranked inside each zone by how heavily they were stocked.
-- ---------------------------------------------------------------------------
CREATE VIEW vw_hidden_gems AS
WITH candidates AS (
    SELECT c.*,
           round((c.fish_stocked_recent / NULLIF(c.surface_area_ha, 0))::numeric, 1) AS fish_per_ha_recent,
           n.nearest_access_km
    FROM mv_lake_report_card c
    JOIN dim_waterbody w USING (waterbody_key)
    LEFT JOIN LATERAL (     -- KNN: distance to the closest access point anywhere
        SELECT round((ST_Distance(a.geom::geography, w.geom_point::geography) / 1000)::numeric, 1)
                   AS nearest_access_km
        FROM fact_access_point a
        ORDER BY a.geom <-> w.geom_point
        LIMIT 1
    ) n ON true
    WHERE c.stocking_events_recent >= 2
      AND c.access_points = 0
      AND c.fmz_id IS NOT NULL
),
ranked AS (
    SELECT c.*,
           rank()         OVER (PARTITION BY fmz_id ORDER BY fish_stocked_recent DESC)      AS rank_in_fmz,
           ntile(4)       OVER (PARTITION BY fmz_id ORDER BY nearest_access_km DESC)        AS remoteness_quartile,
           round(100.0 * fish_stocked_recent
                 / sum(fish_stocked_recent) OVER (PARTITION BY fmz_id), 2)                  AS pct_of_fmz_hidden_stocking,
           count(*)       OVER (PARTITION BY fmz_id)                                        AS candidates_in_fmz
    FROM candidates c
)
SELECT fmz_id, rank_in_fmz, waterbody_lid, waterbody_name, district, latitude, longitude,
       surface_area_ha, species_stocked_recent, stocking_events_recent, fish_stocked_recent,
       fish_per_ha_recent, last_stocked_year, nearest_access_km, remoteness_quartile,
       pct_of_fmz_hidden_stocking, candidates_in_fmz, sport_species_count, fishing_score
FROM ranked
WHERE rank_in_fmz <= 25;
