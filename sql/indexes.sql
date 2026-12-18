-- =============================================================================
-- ontario-fish-finder :: indexes (created after the bulk load)
-- =============================================================================
-- Spatial
CREATE INDEX IF NOT EXISTS dim_waterbody_geom_gix        ON dim_waterbody USING gist (geom);
CREATE INDEX IF NOT EXISTS dim_waterbody_point_gix       ON dim_waterbody USING gist (geom_point);
-- geography index so ST_DWithin(..., metres) in queries/01 can use it
CREATE INDEX IF NOT EXISTS dim_waterbody_point_geog_gix  ON dim_waterbody USING gist ((geom_point::geography));
CREATE INDEX IF NOT EXISTS fact_access_point_geom_gix    ON fact_access_point USING gist (geom);
CREATE INDEX IF NOT EXISTS fact_access_point_geog_gix    ON fact_access_point USING gist ((geom::geography));
CREATE INDEX IF NOT EXISTS fact_stocking_geom_gix        ON fact_stocking USING gist (geom);
CREATE INDEX IF NOT EXISTS fact_advisory_geom_gix        ON fact_advisory USING gist (geom);

-- Foreign keys / common filters
CREATE INDEX IF NOT EXISTS dim_waterbody_fmz_ix          ON dim_waterbody (fmz_key);
CREATE INDEX IF NOT EXISTS dim_waterbody_name_ix         ON dim_waterbody (lower(display_name));
CREATE INDEX IF NOT EXISTS fact_stocking_waterbody_ix    ON fact_stocking (waterbody_key);
CREATE INDEX IF NOT EXISTS fact_stocking_species_year_ix ON fact_stocking (species_key, stocking_year);
CREATE INDEX IF NOT EXISTS fact_stocking_year_ix         ON fact_stocking (stocking_year);
CREATE INDEX IF NOT EXISTS fact_presence_waterbody_ix    ON fact_species_presence (waterbody_key);
CREATE INDEX IF NOT EXISTS fact_presence_species_ix      ON fact_species_presence (species_key);
CREATE INDEX IF NOT EXISTS fact_presence_fmz_ix          ON fact_species_presence (fmz_key);
CREATE INDEX IF NOT EXISTS fact_access_waterbody_ix      ON fact_access_point (waterbody_key);
CREATE INDEX IF NOT EXISTS fact_regulation_area_ix       ON fact_regulation (regulation_area_id);
CREATE INDEX IF NOT EXISTS fact_regulation_fmz_species_ix ON fact_regulation (fmz_key, species_key);
CREATE INDEX IF NOT EXISTS bridge_reg_waterbody_ix       ON bridge_regulation_waterbody (waterbody_key);
CREATE INDEX IF NOT EXISTS fact_advisory_waterbody_ix    ON fact_advisory (waterbody_key);
CREATE INDEX IF NOT EXISTS fact_advisory_species_ix      ON fact_advisory (species_key);
CREATE INDEX IF NOT EXISTS fact_advisory_location_ix     ON fact_advisory (guide_location_id);

ANALYZE;
