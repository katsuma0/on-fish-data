-- =============================================================================
-- 01 · Where can I catch <species> within <radius> km of a point?
--
-- Technique: ST_DWithin on geography (metres, index-assisted by
--            dim_waterbody_point_geog_gix) + EXISTS semi-join on species presence.
-- Parameters (psql):  -v lat=44.3 -v lon=-78.32 -v radius_km=40 -v species="'Walleye'"
-- Defaults: Peterborough, 40 km, Walleye.
-- =============================================================================
\if :{?lat}       \else \set lat 44.30 \endif
\if :{?lon}       \else \set lon -78.32 \endif
\if :{?radius_km} \else \set radius_km 40 \endif
\if :{?species}   \else \set species '''Walleye''' \endif

WITH origin AS (
    SELECT ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography AS geog
)
SELECT c.waterbody_name,
       c.fmz_id,
       round((ST_Distance(w.geom_point::geography, o.geog) / 1000)::numeric, 1) AS distance_km,
       c.surface_area_ha,
       c.sport_species_count,
       c.access_points,
       c.boat_launches,
       c.last_stocked_year,
       c.avg_meals_general            AS avg_meals_per_month,   -- NULL = not in the eating guide
       c.fishing_score,
       c.grade
FROM dim_waterbody w
CROSS JOIN origin o
JOIN mv_lake_report_card c USING (waterbody_key)
WHERE ST_DWithin(w.geom_point::geography, o.geog, :radius_km * 1000)
  AND EXISTS (                       -- the species has been recorded in this waterbody
        SELECT 1
        FROM fact_species_presence p
        JOIN dim_species s USING (species_key)
        WHERE p.waterbody_key = w.waterbody_key
          AND s.species_name = :species)
ORDER BY c.fishing_score DESC, distance_km
LIMIT 15;
