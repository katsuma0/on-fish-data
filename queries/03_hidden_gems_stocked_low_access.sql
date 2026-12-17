-- =============================================================================
-- 03 · Hidden gems: waters the province keeps stocking that have no mapped
--      public access point.
--
-- Technique: window functions over a per-waterbody roll-up -
--            RANK() and PERCENT_RANK() partitioned by zone, a running share of
--            the zone's "hidden" stocking, plus a KNN (<->) lateral join for
--            the distance to the nearest access point.
-- "Recent" = the last 10 stocking years in the data.
-- =============================================================================
WITH bounds AS (
    SELECT max(stocking_year) AS max_year FROM fact_stocking
),
recent AS (                         -- recent stocking per waterbody
    SELECT f.waterbody_key,
           count(*)                                   AS events,
           sum(f.fish_count)                          AS fish,
           max(f.stocking_year)                       AS last_year,
           string_agg(DISTINCT s.species_name, ', ')  AS species
    FROM fact_stocking f
    CROSS JOIN bounds b
    JOIN dim_species s USING (species_key)
    WHERE f.waterbody_key IS NOT NULL
      AND f.stocking_year > b.max_year - 10
    GROUP BY f.waterbody_key
    HAVING count(*) >= 2
),
no_access AS (                      -- anti-join: nothing mapped at the waterbody
    SELECT r.*
    FROM recent r
    WHERE NOT EXISTS (SELECT 1 FROM fact_access_point a WHERE a.waterbody_key = r.waterbody_key)
),
ranked AS (
    SELECT z.fmz_id,
           w.display_name                                                        AS waterbody_name,
           w.district,
           n.species, n.events, n.fish, n.last_year,
           near.km                                                               AS nearest_access_km,
           rank()         OVER (PARTITION BY z.fmz_id ORDER BY n.fish DESC)      AS rank_in_fmz,
           round((100 * percent_rank() OVER (PARTITION BY z.fmz_id ORDER BY near.km))::numeric)
                                                                                 AS remoteness_pctile,
           round(100.0 * sum(n.fish) OVER (PARTITION BY z.fmz_id ORDER BY n.fish DESC
                                           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
                 / sum(n.fish) OVER (PARTITION BY z.fmz_id), 1)                  AS cumulative_pct_of_fmz
    FROM no_access n
    JOIN dim_waterbody w USING (waterbody_key)
    JOIN dim_fmz z USING (fmz_key)
    CROSS JOIN LATERAL (
        SELECT round((ST_Distance(a.geom::geography, w.geom_point::geography) / 1000)::numeric, 1) AS km
        FROM fact_access_point a
        ORDER BY a.geom <-> w.geom_point
        LIMIT 1
    ) near
)
SELECT *
FROM ranked
WHERE rank_in_fmz <= 3
ORDER BY fmz_id, rank_in_fmz;
