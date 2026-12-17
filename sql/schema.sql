-- =============================================================================
-- ontario-fish-finder :: star schema
-- Rebuilt from scratch on every load (the pipeline is a full refresh).
-- Geometry is stored in EPSG:4326; cast to geography for metre distances.
-- =============================================================================
CREATE EXTENSION IF NOT EXISTS postgis;

CREATE SCHEMA IF NOT EXISTS stg;   -- cleaned source tables, written by etl/load.py

DROP TABLE IF EXISTS
    fact_advisory, fact_regulation, bridge_regulation_waterbody,
    fact_access_point, fact_species_presence, fact_stocking,
    species_alias, dim_waterbody, dim_species, dim_fmz
    CASCADE;

-- ---------------------------------------------------------------------------
-- Dimensions
-- ---------------------------------------------------------------------------
CREATE TABLE dim_fmz (
    fmz_key      smallint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    fmz_id       smallint NOT NULL UNIQUE,          -- zone number 1..20
    fmz_name     text     NOT NULL,                 -- 'FMZ 15'
    area_km2     numeric(12,1),
    geom         geometry(MultiPolygon, 4326)
);

CREATE TABLE dim_species (
    species_key           integer PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    species_name          text NOT NULL UNIQUE,     -- canonical English common name
    species_name_fr       text,
    species_group         text NOT NULL,            -- Trout & Salmon, Bass & Sunfish, ...
    is_sport_fish         boolean NOT NULL DEFAULT false,
    is_taxon_group        boolean NOT NULL DEFAULT false, -- 'Salmo sp.', 'Sunfishes', 'Unknown'
    advisory_species_code integer                   -- code used by the Guide to Eating Ontario Fish
);

-- Every raw spelling seen in any source, mapped to its canonical species.
CREATE TABLE species_alias (
    raw_name     text PRIMARY KEY,
    species_key  integer NOT NULL REFERENCES dim_species
);

CREATE TABLE dim_waterbody (
    waterbody_key    integer PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    waterbody_lid    text NOT NULL UNIQUE           -- Ontario Waterbody Location Identifier
                     CHECK (waterbody_lid ~ '^\d{2}-\d{4}-\d{5}$'),
    display_name     text NOT NULL,                 -- official, else unofficial, else 'Unnamed (LID)'
    official_name    text,
    french_name      text,
    unofficial_name  text,
    entity_type      text,                          -- Lake, River, Creek, ...
    is_named         boolean NOT NULL,
    township         text,
    district         text,
    fmz_key          smallint REFERENCES dim_fmz,
    latitude         double precision,
    longitude        double precision,
    surface_area_ha  numeric(14,2),
    max_depth_m      numeric(8,2),
    mean_depth_m     numeric(8,2),
    secchi_depth_m   numeric(8,2),
    thermal_regime   text,
    has_polygon      boolean NOT NULL DEFAULT false,
    in_registry      boolean NOT NULL,              -- present in the official identifier layer
    first_seen_in    text NOT NULL,                 -- source that contributed the row
    geom_point       geometry(Point, 4326),
    geom             geometry(MultiPolygon, 4326)   -- ARA polygon(s), ~20 m generalised
);

-- ---------------------------------------------------------------------------
-- Facts
-- ---------------------------------------------------------------------------
-- Grain: one stocking event (one source record).
CREATE TABLE fact_stocking (
    stocking_key        bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    source              text NOT NULL CHECK (source IN ('recent', 'historical')),
    source_record_id    text NOT NULL,
    waterbody_key       integer REFERENCES dim_waterbody,   -- NULL = no usable LID
    species_key         integer NOT NULL REFERENCES dim_species,
    fmz_key             smallint REFERENCES dim_fmz,
    stocking_year       smallint NOT NULL,
    stocking_date       date,
    fish_count          bigint NOT NULL CHECK (fish_count >= 0),
    developmental_stage text,                               -- harmonised: Egg/Fry/Fingerling/Yearling/Sub-adult/Adult
    stocking_purpose    text,
    stock_strain        text,
    mean_weight_g       numeric(12,2),
    district            text,
    waterbody_name_raw  text,
    possible_duplicate  boolean NOT NULL DEFAULT false,     -- identical to an earlier record apart from its ID
    geom                geometry(Point, 4326),
    UNIQUE (source, source_record_id)
);

-- Grain: one species recorded in one Aquatic Resource Area (ARA) summary.
CREATE TABLE fact_species_presence (
    presence_key    bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    ara_summary_id  bigint NOT NULL,
    ara_ident       text,
    segment_type    text NOT NULL CHECK (segment_type IN ('polygon', 'line')),
    waterbody_type  text,
    waterbody_key   integer REFERENCES dim_waterbody,       -- NULL = ARA has no LID
    species_key     integer NOT NULL REFERENCES dim_species,
    fmz_key         smallint REFERENCES dim_fmz,
    UNIQUE (ara_summary_id, species_key)
);

-- Grain: one fishing access point.
CREATE TABLE fact_access_point (
    access_point_key  integer PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    ogf_id            bigint NOT NULL UNIQUE,
    site_name         text,
    access_type       text,
    has_parking       text,
    has_user_fee      text,
    is_accessible     text,
    ownership_type    text,
    material_type     text,
    waterbody_key     integer REFERENCES dim_waterbody,     -- nearest waterbody within the match radius
    match_distance_m  numeric(8,1),
    fmz_key           smallint REFERENCES dim_fmz,
    geom              geometry(Point, 4326) NOT NULL
);

-- Grain: one rule (season/limit/restriction) for one species in one zone or
-- regulation area.  Waterbody exceptions apply to a *regulation area* that can
-- cover many waterbodies, so they reach dim_waterbody through the bridge.
CREATE TABLE fact_regulation (
    regulation_key         integer PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    scope                  text NOT NULL CHECK (scope IN
                             ('zone_wide', 'waterbody_exception', 'additional_opportunity', 'fish_sanctuary')),
    fmz_key                smallint REFERENCES dim_fmz,
    regulation_area_id     bigint,                           -- OGF ID; NULL for zone-wide rules
    area_description       text,
    species_key            integer REFERENCES dim_species,   -- NULL = applies to all species
    species_raw            text,
    season_text            text,
    season_open_md         text,                             -- 'MM-DD', parsed when a single range
    season_close_md        text,
    is_open_all_year       boolean,
    is_closed_all_year     boolean,
    limit_text             text,
    limit_type             text,
    sport_limit            smallint,                         -- 'S - n'
    conservation_limit     smallint,                         -- 'C - n'
    size_limit_text        text,
    bait_restriction       text,
    gear_restriction       text,
    other_restriction      text,
    effective_date         date,
    expiry_date            date
);

CREATE TABLE bridge_regulation_waterbody (
    regulation_area_id  bigint  NOT NULL,
    waterbody_key       integer NOT NULL REFERENCES dim_waterbody,
    match_method        text    NOT NULL,                    -- 'lid' | 'spatial'
    PRIMARY KEY (regulation_area_id, waterbody_key)
);

-- Grain: one consumption advisory = location x species x population x length class.
CREATE TABLE fact_advisory (
    advisory_key          bigint PRIMARY KEY GENERATED ALWAYS AS IDENTITY,
    guide_year            smallint NOT NULL,
    guide_location_id     bigint NOT NULL,                   -- 'Waterbody Group' in the source
    location_name         text NOT NULL,
    location_description  text,
    waterbody_key         integer REFERENCES dim_waterbody,  -- spatial / name match
    match_method          text,                              -- 'spatial' | 'name' | NULL
    match_distance_m      numeric(8,1),
    fmz_key               smallint REFERENCES dim_fmz,
    species_key           integer NOT NULL REFERENCES dim_species,
    population_type       text NOT NULL,                     -- General | Sensitive
    length_category       text NOT NULL,
    length_min_cm         smallint,
    length_max_cm         smallint,
    meals_per_month       smallint NOT NULL,                 -- advisory level; 0 = do not eat
    advisory_cause        text,
    geom                  geometry(Point, 4326)
);
