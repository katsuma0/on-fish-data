-- =============================================================================
-- 02 · How has Ontario's stocking programme changed, decade by decade?
--
-- Technique: conditional aggregation (FILTER), LAG() for decade-over-decade
--            change, and a ranked sub-query for each decade's top species.
-- Insight:   fish counts fall ~98% from the 1950s peak while events stay
--            level - the programme moved from billions of fry/eggs to far
--            fewer, far larger yearlings.
-- =============================================================================
WITH by_decade AS (
    SELECT f.stocking_year / 10 * 10                                        AS decade,
           count(*)                                                         AS events,
           count(DISTINCT f.waterbody_key)                                  AS waterbodies,
           count(DISTINCT f.species_key)                                    AS species,
           sum(f.fish_count)                                                AS fish,
           sum(f.fish_count) FILTER (WHERE f.developmental_stage IN ('Egg', 'Fry'))     AS fish_egg_fry,
           sum(f.fish_count) FILTER (WHERE f.developmental_stage = 'Yearling')          AS fish_yearling
    FROM fact_stocking f
    GROUP BY 1
),
top_species AS (
    SELECT decade, species_name
    FROM (
        SELECT f.stocking_year / 10 * 10 AS decade, s.species_name,
               row_number() OVER (PARTITION BY f.stocking_year / 10 * 10
                                  ORDER BY count(*) DESC) AS rn
        FROM fact_stocking f
        JOIN dim_species s USING (species_key)
        GROUP BY 1, 2
    ) r
    WHERE rn = 1
)
SELECT d.decade,
       d.events,
       d.waterbodies,
       d.species,
       round(d.fish / 1e6, 1)                                               AS fish_millions,
       round(100.0 * (d.fish - lag(d.fish) OVER w) / NULLIF(lag(d.fish) OVER w, 0), 0)
                                                                            AS pct_change_fish,
       round(100.0 * COALESCE(d.fish_egg_fry, 0) / NULLIF(d.fish, 0), 1)    AS pct_egg_fry,
       round(100.0 * COALESCE(d.fish_yearling, 0) / NULLIF(d.fish, 0), 1)   AS pct_yearling,
       round(d.fish::numeric / d.events)                                    AS fish_per_event,
       t.species_name                                                       AS most_stocked_species
FROM by_decade d
JOIN top_species t USING (decade)
WINDOW w AS (ORDER BY d.decade)
ORDER BY d.decade;
