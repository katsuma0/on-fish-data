-- =============================================================================
-- 06 · Where is <species> safest to eat - and how does size change the answer?
--
-- Technique: crosstab with FILTER (size class pivot), grouping sets for a
--            province-wide benchmark row, HAVING to require real coverage.
-- meals_per_month: 0 = do not eat ... 32 = least restrictive.
-- Parameter (psql):  -v species="'Lake Trout'"      Default: Walleye.
-- =============================================================================
\if :{?species} \else \set species '''Walleye''' \endif

SELECT COALESCE(a.location_name, '== Ontario average ==')                              AS location,
       z.fmz_id,
       count(DISTINCT a.length_category)                                               AS size_classes,
       round(avg(a.meals_per_month) FILTER (WHERE a.length_max_cm <= 45), 1)           AS meals_under_45cm,
       round(avg(a.meals_per_month) FILTER (WHERE a.length_min_cm BETWEEN 45 AND 60), 1) AS meals_45_65cm,
       round(avg(a.meals_per_month) FILTER (WHERE a.length_min_cm >= 65), 1)           AS meals_over_65cm,
       round(avg(a.meals_per_month), 1)                                                AS avg_meals,
       min(a.length_min_cm) FILTER (WHERE a.meals_per_month = 0)                       AS do_not_eat_from_cm,
       mode() WITHIN GROUP (ORDER BY a.advisory_cause)                                 AS main_contaminant
FROM fact_advisory a
JOIN dim_species s USING (species_key)
LEFT JOIN dim_fmz z USING (fmz_key)
WHERE s.species_name = :species
  AND a.population_type = 'General'
GROUP BY GROUPING SETS ((a.guide_location_id, a.location_name, z.fmz_id), ())
HAVING count(DISTINCT a.length_category) >= 5 OR GROUPING(a.guide_location_id) = 1
ORDER BY GROUPING(a.guide_location_id) DESC, avg_meals DESC, location
LIMIT 16;
