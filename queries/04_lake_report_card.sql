-- =============================================================================
-- 04 · Lake report card: everything the warehouse knows about one waterbody.
--
-- Technique: one fact per CTE rolled up to the waterbody grain, then joined -
--            avoids the fan-out you get from joining five facts directly.
--            Regulations arrive through bridge_regulation_waterbody (many-to-many).
-- Parameter (psql):  -v lake="'Lake Nipissing'"      Default: Lake Simcoe.
-- =============================================================================
\if :{?lake} \else \set lake '''Lake Simcoe''' \endif

-- 1) Headline card ------------------------------------------------------------
SELECT waterbody_name, waterbody_lid, fmz_id, surface_area_ha, max_depth_m, thermal_regime,
       species_count, sport_species_count,
       stocking_events, last_stocked_year, fish_stocked_recent,
       access_points, boat_launches,
       exception_rules, has_sanctuary,
       advisory_species, avg_meals_general, pct_do_not_eat,
       score_species, score_stocking, score_access, score_eating, fishing_score, grade
FROM mv_lake_report_card
WHERE lower(waterbody_name) = lower(:lake)
ORDER BY fishing_score DESC
LIMIT 1
\gset card_
\x on
SELECT * FROM mv_lake_report_card WHERE waterbody_lid = :'card_waterbody_lid';
\x off

-- 2) Sport fish: present? stocked? season? safe to eat? ------------------------
WITH lake AS (
    SELECT waterbody_key, fmz_key FROM dim_waterbody WHERE waterbody_lid = :'card_waterbody_lid'
),
present AS (
    SELECT DISTINCT p.species_key
    FROM fact_species_presence p JOIN lake USING (waterbody_key)
),
stocked AS (
    SELECT f.species_key, max(f.stocking_year) AS last_stocked, sum(f.fish_count) AS fish_stocked
    FROM fact_stocking f JOIN lake USING (waterbody_key)
    GROUP BY f.species_key
),
zone_rule AS (
    SELECT r.species_key,
           string_agg(DISTINCT r.season_text, ' / ')  AS zone_season,
           max(r.sport_limit)                         AS sport_limit,
           max(r.conservation_limit)                  AS conservation_limit
    FROM fact_regulation r JOIN lake USING (fmz_key)
    WHERE r.scope = 'zone_wide' AND r.species_key IS NOT NULL
    GROUP BY r.species_key
),
exception AS (
    SELECT r.species_key, count(*) AS exception_rules
    FROM bridge_regulation_waterbody b
    JOIN lake USING (waterbody_key)
    JOIN fact_regulation r USING (regulation_area_id)
    WHERE r.scope = 'waterbody_exception'
    GROUP BY r.species_key
),
eating AS (
    SELECT a.species_key,
           round(avg(a.meals_per_month) FILTER (WHERE a.population_type = 'General'), 1) AS avg_meals_month,
           min(a.length_min_cm) FILTER (WHERE a.population_type = 'General' AND a.meals_per_month = 0)
                                                                                         AS do_not_eat_from_cm
    FROM fact_advisory a JOIN lake USING (waterbody_key)
    GROUP BY a.species_key
)
SELECT s.species_name,
       (p.species_key IS NOT NULL)          AS recorded,
       st.last_stocked,
       st.fish_stocked,
       z.zone_season,
       z.sport_limit,
       z.conservation_limit,
       COALESCE(e.exception_rules, 0)       AS lake_exceptions,
       ea.avg_meals_month,
       ea.do_not_eat_from_cm
FROM dim_species s
LEFT JOIN present   p  USING (species_key)
LEFT JOIN stocked   st USING (species_key)
LEFT JOIN zone_rule z  USING (species_key)
LEFT JOIN exception e  USING (species_key)
LEFT JOIN eating    ea USING (species_key)
WHERE s.is_sport_fish
  AND (p.species_key IS NOT NULL OR st.species_key IS NOT NULL OR ea.species_key IS NOT NULL)
ORDER BY recorded DESC, s.species_name;
