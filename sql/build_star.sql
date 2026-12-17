-- =============================================================================
-- ontario-fish-finder :: populate the star schema from stg.*
-- Run by etl/load.py after the staging tables are loaded.
-- The spatial match radius comes from the custom setting
-- fishfinder.match_radius_m (default 500 m, see .env).
-- =============================================================================

-- ---------------------------------------------------------------------------
-- dim_fmz
-- ---------------------------------------------------------------------------
INSERT INTO dim_fmz (fmz_id, fmz_name, area_km2, geom)
SELECT fmz_id,
       'FMZ ' || fmz_id,
       round((ST_Area(geometry::geography) / 1e6)::numeric, 1),
       ST_Multi(ST_CollectionExtract(ST_MakeValid(geometry), 3))
FROM stg.fmz
ORDER BY fmz_id;

CREATE INDEX IF NOT EXISTS dim_fmz_geom_gix ON dim_fmz USING gist (geom);

-- FMZ polygons are province-scale; subdividing them makes point-in-polygon
-- lookups for ~200k points fast.
DROP TABLE IF EXISTS tmp_fmz_parts;
CREATE TEMP TABLE tmp_fmz_parts AS
SELECT fmz_key, ST_Subdivide(geom, 256) AS geom FROM dim_fmz;
CREATE INDEX ON tmp_fmz_parts USING gist (geom);
ANALYZE tmp_fmz_parts;

-- ---------------------------------------------------------------------------
-- dim_species + alias lookup
-- ---------------------------------------------------------------------------
INSERT INTO dim_species (species_name, species_name_fr, species_group, is_sport_fish,
                         is_taxon_group, advisory_species_code)
SELECT species_name, species_name_fr, species_group, is_sport_fish, is_taxon_group,
       advisory_species_code
FROM stg.species
ORDER BY species_name;

INSERT INTO species_alias (raw_name, species_key)
SELECT a.species_raw, s.species_key
FROM stg.species_alias a
JOIN dim_species s USING (species_name)
UNION
SELECT species_name, species_key FROM dim_species      -- canonical names resolve to themselves
ON CONFLICT (raw_name) DO NOTHING;

-- ---------------------------------------------------------------------------
-- dim_waterbody
-- One row per Waterbody Location Identifier seen in ANY source.  The official
-- identifier layer is the backbone; LIDs that only appear in ARA, stocking or
-- the regulations are kept (in_registry = false) so facts are never orphaned.
-- ---------------------------------------------------------------------------
WITH registry AS (
    SELECT * FROM stg.waterbody_registry
),
ara AS (            -- best ARA summary per LID: lake polygons first, then largest
    SELECT DISTINCT ON (waterbody_lid) *
    FROM stg.ara_summary
    WHERE waterbody_lid IS NOT NULL
    ORDER BY waterbody_lid, (segment_type = 'polygon') DESC, surface_area_ha DESC NULLS LAST
),
ara_geom AS (
    SELECT waterbody_lid,
           ST_Multi(ST_CollectionExtract(ST_UnaryUnion(ST_Collect(geometry)), 3)) AS geom
    FROM stg.ara_polygon
    GROUP BY waterbody_lid
),
stock AS (
    SELECT DISTINCT ON (waterbody_lid)
           waterbody_lid, official_name, unofficial_name, latitude, longitude
    FROM stg.stocking
    WHERE waterbody_lid IS NOT NULL
    ORDER BY waterbody_lid, (official_name IS NOT NULL) DESC, stocking_year DESC
),
reg AS (
    SELECT DISTINCT ON (waterbody_lid)
           waterbody_lid, official_name, unofficial_name, latitude, longitude
    FROM stg.regulation_area_waterbody
    ORDER BY waterbody_lid, (official_name IS NOT NULL) DESC
),
lids AS (
    SELECT waterbody_lid FROM registry
    UNION SELECT waterbody_lid FROM ara
    UNION SELECT waterbody_lid FROM stock
    UNION SELECT waterbody_lid FROM reg
),
merged AS (
    SELECT l.waterbody_lid,
           COALESCE(r.official_name, a.official_name, s.official_name, g.official_name)        AS official_name,
           r.french_name,
           replace(COALESCE(r.unofficial_name, s.unofficial_name, g.unofficial_name, a.corporate_name),
                   ' (Unofficial Name)', '')                                                   AS unofficial_name,
           COALESCE(r.entity_type, a.waterbody_type)                                           AS entity_type,
           r.township, r.district,
           a.fmz_id                                                                            AS ara_fmz_id,
           a.surface_area_ha, a.max_depth_m, a.mean_depth_m, a.secchi_depth_m,
           NULLIF(a.thermal_regime, 'Unknown')                                                 AS thermal_regime,
           r.waterbody_lid IS NOT NULL                                                         AS in_registry,
           CASE WHEN r.waterbody_lid IS NOT NULL THEN 'waterbody_identifier'
                WHEN a.waterbody_lid IS NOT NULL THEN 'ara'
                WHEN s.waterbody_lid IS NOT NULL THEN 'stocking'
                ELSE 'regulations' END                                                         AS first_seen_in,
           COALESCE(
               NULLIF(ST_Multi(ST_CollectionExtract(ST_MakeValid(r.geometry), 3)), 'MULTIPOLYGON EMPTY'::geometry),
               NULLIF(ag.geom, 'MULTIPOLYGON EMPTY'::geometry))                                AS geom,
           COALESCE(r.latitude,  s.latitude,  g.latitude)                                      AS lat,
           COALESCE(r.longitude, s.longitude, g.longitude)                                     AS lon
    FROM lids l
    LEFT JOIN registry r USING (waterbody_lid)
    LEFT JOIN ara      a USING (waterbody_lid)
    LEFT JOIN ara_geom ag USING (waterbody_lid)
    LEFT JOIN stock    s USING (waterbody_lid)
    LEFT JOIN reg      g USING (waterbody_lid)
),
located AS (
    SELECT m.*,
           CASE WHEN lat IS NOT NULL AND lon IS NOT NULL THEN ST_SetSRID(ST_MakePoint(lon, lat), 4326)
                WHEN geom IS NOT NULL THEN ST_PointOnSurface(geom)
           END AS geom_point
    FROM merged m
)
INSERT INTO dim_waterbody (
    waterbody_lid, display_name, official_name, french_name, unofficial_name, entity_type,
    is_named, township, district, latitude, longitude, surface_area_ha, max_depth_m,
    mean_depth_m, secchi_depth_m, thermal_regime, has_polygon, in_registry, first_seen_in,
    geom_point, geom, fmz_key)
SELECT waterbody_lid,
       COALESCE(official_name, unofficial_name, 'Unnamed waterbody ' || waterbody_lid),
       official_name, french_name, unofficial_name, entity_type,
       COALESCE(official_name, unofficial_name) IS NOT NULL,
       township, district,
       ST_Y(geom_point), ST_X(geom_point),
       surface_area_ha, max_depth_m, mean_depth_m, secchi_depth_m, thermal_regime,
       geom IS NOT NULL, in_registry, first_seen_in, geom_point, geom,
       (SELECT fmz_key FROM dim_fmz f WHERE f.fmz_id = located.ara_fmz_id)   -- provisional
FROM located
ORDER BY waterbody_lid;

-- FMZ assignment: point-in-polygon wins; the ARA attribute is the fallback.
UPDATE dim_waterbody w
SET fmz_key = p.fmz_key
FROM tmp_fmz_parts p
WHERE w.geom_point IS NOT NULL
  AND ST_Intersects(p.geom, w.geom_point)
  AND w.fmz_key IS DISTINCT FROM p.fmz_key;

-- Geography lookup used for nearest-waterbody matching (polygon when we have
-- one, otherwise the reference point).
--
-- The identifier layer nests features: group features ("Kawartha Lakes",
-- 27,000 ha) overlap the individual lakes inside them, and parts of a lake
-- (bays, narrows, arms) overlap the lake itself.  "Nearest" alone is therefore
-- ambiguous - a boat launch on Chemong Lake is 0 m from two waterbodies.
-- Candidates are ranked by distance in 25 m bands; within a band a whole
-- waterbody beats a part, a part beats a group, then the smallest polygon wins.
DROP TABLE IF EXISTS tmp_waterbody_geog;
CREATE TEMP TABLE tmp_waterbody_geog AS
SELECT waterbody_key, COALESCE(geom, geom_point)::geography AS geog,
       lower(official_name) AS name_key,
       CASE WHEN geom IS NOT NULL THEN ST_Area(geom::geography) END AS area_m2,
       CASE WHEN entity_type IN ('Lake', 'Lac', 'River', 'Creek', 'Brook', 'Stream', 'Pond',
                                 'Reservoir', 'Lake or Pond', 'Stream or River', 'Combination') THEN 1
            WHEN entity_type IN ('Lakes', 'Ponds', 'Rivers', 'Creeks', 'Streams', 'Brooks') THEN 3
            ELSE 2 END AS match_rank
FROM dim_waterbody
WHERE COALESCE(geom, geom_point) IS NOT NULL;
CREATE INDEX ON tmp_waterbody_geog USING gist (geog);
CREATE INDEX ON tmp_waterbody_geog (name_key);
ANALYZE tmp_waterbody_geog;

-- ---------------------------------------------------------------------------
-- fact_stocking
-- ---------------------------------------------------------------------------
INSERT INTO fact_stocking (
    source, source_record_id, waterbody_key, species_key, fmz_key, stocking_year, stocking_date,
    fish_count, developmental_stage, stocking_purpose, stock_strain, mean_weight_g, district,
    waterbody_name_raw, possible_duplicate, geom)
SELECT s.source, s.source_record_id, w.waterbody_key, sp.species_key, w.fmz_key,
       s.stocking_year, s.stocking_date, s.fish_count, s.developmental_stage,
       s.stocking_purpose, s.stock_strain, s.mean_weight_g, s.district, s.waterbody_name_raw,
       s.possible_duplicate,
       CASE WHEN s.latitude IS NOT NULL
            THEN ST_SetSRID(ST_MakePoint(s.longitude, s.latitude), 4326)
            ELSE w.geom_point END
FROM stg.stocking s
JOIN dim_species sp USING (species_name)
LEFT JOIN dim_waterbody w USING (waterbody_lid)
ORDER BY s.stocking_year, s.source_record_id;

UPDATE fact_stocking f                -- events with coordinates but no waterbody match
SET fmz_key = p.fmz_key
FROM tmp_fmz_parts p
WHERE f.fmz_key IS NULL AND f.geom IS NOT NULL AND ST_Intersects(p.geom, f.geom);

-- ---------------------------------------------------------------------------
-- fact_species_presence
-- ---------------------------------------------------------------------------
INSERT INTO fact_species_presence (
    ara_summary_id, ara_ident, segment_type, waterbody_type, waterbody_key, species_key, fmz_key)
SELECT a.ara_summary_id, a.ara_ident, a.segment_type, a.waterbody_type,
       w.waterbody_key, sp.species_key, COALESCE(f.fmz_key, w.fmz_key)
FROM stg.ara_species x
JOIN stg.ara_summary a USING (ara_summary_id)
JOIN dim_species sp USING (species_name)
LEFT JOIN dim_waterbody w ON w.waterbody_lid = a.waterbody_lid
LEFT JOIN dim_fmz f ON f.fmz_id = a.fmz_id;

-- ---------------------------------------------------------------------------
-- fact_access_point  (no waterbody ID in the source -> nearest waterbody)
-- ---------------------------------------------------------------------------
INSERT INTO fact_access_point (
    ogf_id, site_name, access_type, has_parking, has_user_fee, is_accessible, ownership_type,
    material_type, waterbody_key, match_distance_m, fmz_key, geom)
SELECT a.ogf_id, a.site_name, a.access_type, a.has_parking, a.has_user_fee, a.is_accessible,
       a.ownership_type, a.material_type, n.waterbody_key, round(n.dist::numeric, 1),
       (SELECT p.fmz_key FROM tmp_fmz_parts p WHERE ST_Intersects(p.geom, a.geometry) LIMIT 1),
       a.geometry
FROM stg.access_point a
LEFT JOIN LATERAL (
    SELECT g.waterbody_key, ST_Distance(g.geog, a.geometry::geography) AS dist
    FROM tmp_waterbody_geog g
    WHERE ST_DWithin(g.geog, a.geometry::geography,
                     current_setting('fishfinder.match_radius_m')::int)
    ORDER BY floor(ST_Distance(g.geog, a.geometry::geography) / 25),
             g.match_rank, g.area_m2 NULLS LAST, dist, g.waterbody_key
    LIMIT 1
) n ON true;

-- ---------------------------------------------------------------------------
-- fact_regulation + bridge to waterbodies
-- ---------------------------------------------------------------------------
INSERT INTO fact_regulation (
    scope, fmz_key, regulation_area_id, area_description, species_key, species_raw, season_text,
    season_open_md, season_close_md, is_open_all_year, is_closed_all_year, limit_text, limit_type,
    sport_limit, conservation_limit, size_limit_text, bait_restriction, gear_restriction,
    other_restriction, effective_date, expiry_date)
SELECT r.scope, f.fmz_key, r.regulation_area_id, r.area_description, sp.species_key, r.species_raw,
       r.season_text, r.season_open_md, r.season_close_md, r.is_open_all_year, r.is_closed_all_year,
       r.limit_text, r.limit_type, r.sport_limit, r.conservation_limit, r.size_limit_text,
       r.bait_restriction, r.gear_restriction, r.other_restriction, r.effective_date, r.expiry_date
FROM stg.regulation r
LEFT JOIN dim_fmz f ON f.fmz_id = r.fmz_id
LEFT JOIN dim_species sp ON sp.species_name = r.species_name
ORDER BY r.scope, r.fmz_id, r.regulation_area_id, r.species_name;

INSERT INTO bridge_regulation_waterbody (regulation_area_id, waterbody_key, match_method)
SELECT DISTINCT a.regulation_area_id, w.waterbody_key, 'lid'
FROM stg.regulation_area_waterbody a
JOIN dim_waterbody w USING (waterbody_lid);

-- Fish sanctuaries only publish a point: attach the nearest waterbody.
INSERT INTO bridge_regulation_waterbody (regulation_area_id, waterbody_key, match_method)
SELECT DISTINCT s.regulation_area_id, n.waterbody_key, 'spatial'
FROM stg.sanctuary_location s
JOIN LATERAL (
    SELECT g.waterbody_key
    FROM tmp_waterbody_geog g
    WHERE ST_DWithin(g.geog, ST_SetSRID(ST_MakePoint(s.longitude, s.latitude), 4326)::geography,
                     current_setting('fishfinder.match_radius_m')::int)
    ORDER BY floor(ST_Distance(g.geog, ST_SetSRID(ST_MakePoint(s.longitude, s.latitude), 4326)::geography) / 25),
             g.match_rank, g.area_m2 NULLS LAST, g.waterbody_key
    LIMIT 1
) n ON true
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------------------
-- fact_advisory  (no waterbody ID in the source)
-- Pass 1: nearest waterbody within the match radius.
-- Pass 2: same official name within 10 km (large lakes whose advisory point
--         sits far from the registry's reference point).
-- ---------------------------------------------------------------------------
DROP TABLE IF EXISTS tmp_advisory_location;
CREATE TEMP TABLE tmp_advisory_location AS
WITH loc AS (
    SELECT DISTINCT ON (guide_location_id)
           guide_location_id, location_name,
           lower(btrim(regexp_replace(location_name, '\s*\(.*$', ''))) AS name_key,
           CASE WHEN latitude IS NOT NULL
                THEN ST_SetSRID(ST_MakePoint(longitude, latitude), 4326) END AS geom
    FROM stg.advisory
    ORDER BY guide_location_id
)
SELECT l.guide_location_id, l.geom,
       COALESCE(sp.waterbody_key, nm.waterbody_key)                          AS waterbody_key,
       CASE WHEN sp.waterbody_key IS NOT NULL THEN 'spatial'
            WHEN nm.waterbody_key IS NOT NULL THEN 'name' END                AS match_method,
       COALESCE(sp.dist, nm.dist)                                            AS dist,
       (SELECT p.fmz_key FROM tmp_fmz_parts p WHERE ST_Intersects(p.geom, l.geom) LIMIT 1) AS fmz_key
FROM loc l
LEFT JOIN LATERAL (
    SELECT g.waterbody_key, ST_Distance(g.geog, l.geom::geography) AS dist
    FROM tmp_waterbody_geog g
    WHERE ST_DWithin(g.geog, l.geom::geography, current_setting('fishfinder.match_radius_m')::int)
    ORDER BY (g.name_key = l.name_key) DESC NULLS LAST,       -- prefer a same-named neighbour
             floor(ST_Distance(g.geog, l.geom::geography) / 25),
             g.match_rank, g.area_m2 NULLS LAST, dist, g.waterbody_key
    LIMIT 1
) sp ON true
LEFT JOIN LATERAL (
    SELECT g.waterbody_key, ST_Distance(g.geog, l.geom::geography) AS dist
    FROM tmp_waterbody_geog g
    WHERE sp.waterbody_key IS NULL
      AND g.name_key = l.name_key
      AND ST_DWithin(g.geog, l.geom::geography, 10000)
    ORDER BY dist, g.waterbody_key
    LIMIT 1
) nm ON true;

INSERT INTO fact_advisory (
    guide_year, guide_location_id, location_name, location_description, waterbody_key,
    match_method, match_distance_m, fmz_key, species_key, population_type, length_category,
    length_min_cm, length_max_cm, meals_per_month, advisory_cause, geom)
SELECT a.guide_year, a.guide_location_id, a.location_name, a.location_description,
       l.waterbody_key, l.match_method, round(l.dist::numeric, 1), l.fmz_key,
       sp.species_key, a.population_type, a.length_category, a.length_min_cm, a.length_max_cm,
       a.meals_per_month, a.advisory_cause, l.geom
FROM stg.advisory a
JOIN dim_species sp USING (species_name)
JOIN tmp_advisory_location l USING (guide_location_id)
ORDER BY a.guide_location_id, sp.species_key, a.population_type, a.length_min_cm;
