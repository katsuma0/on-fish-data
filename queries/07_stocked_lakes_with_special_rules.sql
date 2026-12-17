-- =============================================================================
-- 07 · Which recently stocked lakes carry a lake-specific rule for the very
--      species being stocked?  (i.e. read the fine print before you go.)
--
-- Technique: many-to-many join through bridge_regulation_waterbody, matching
--            on species (NULL species_key = rule applies to all species).
-- =============================================================================
WITH bounds AS (
    SELECT max(stocking_year) AS max_year FROM fact_stocking
),
recent AS (
    SELECT f.waterbody_key, f.species_key,
           count(*) AS events, sum(f.fish_count) AS fish, max(f.stocking_year) AS last_year
    FROM fact_stocking f CROSS JOIN bounds b
    WHERE f.waterbody_key IS NOT NULL AND f.stocking_year > b.max_year - 5
    GROUP BY 1, 2
)
SELECT w.display_name              AS waterbody,
       z.fmz_id,
       s.species_name              AS stocked_species,
       r.last_year,
       r.fish                      AS fish_last_5y,
       g.scope,
       g.season_text,
       g.limit_text,
       COALESCE(g.size_limit_text, g.gear_restriction, g.bait_restriction) AS fine_print
FROM recent r
JOIN dim_waterbody w USING (waterbody_key)
JOIN dim_species s USING (species_key)
LEFT JOIN dim_fmz z USING (fmz_key)
JOIN bridge_regulation_waterbody b USING (waterbody_key)
JOIN fact_regulation g
  ON g.regulation_area_id = b.regulation_area_id
 AND g.scope IN ('waterbody_exception', 'additional_opportunity')
 AND (g.species_key = r.species_key OR g.species_key IS NULL)
ORDER BY r.fish DESC, waterbody, g.scope
LIMIT 20;
