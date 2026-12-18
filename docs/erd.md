# Entity relationship diagram

Star schema with three conformed dimensions. Two things depart from a textbook star, both on
purpose:

- **`bridge_regulation_waterbody`** - a regulation applies to a *regulation area*, and one area
  can cover thousands of waterbodies, so regulations reach waterbodies through a bridge.
- **`species_alias`** - maps every raw spelling found in a source to its canonical species.

```mermaid
erDiagram
    dim_fmz ||--o{ dim_waterbody : "contains"
    dim_fmz ||--o{ fact_stocking : ""
    dim_fmz ||--o{ fact_species_presence : ""
    dim_fmz ||--o{ fact_access_point : ""
    dim_fmz ||--o{ fact_regulation : ""
    dim_fmz ||--o{ fact_advisory : ""

    dim_waterbody ||--o{ fact_stocking : "stocked in"
    dim_waterbody ||--o{ fact_species_presence : "recorded in"
    dim_waterbody ||--o{ fact_access_point : "nearest to"
    dim_waterbody ||--o{ fact_advisory : "matched to"
    dim_waterbody ||--o{ bridge_regulation_waterbody : ""
    fact_regulation }o--o{ bridge_regulation_waterbody : "regulation_area_id"

    dim_species ||--o{ species_alias : "spelled as"
    dim_species ||--o{ fact_stocking : ""
    dim_species ||--o{ fact_species_presence : ""
    dim_species |o--o{ fact_regulation : "NULL = all species"
    dim_species ||--o{ fact_advisory : ""

    dim_fmz {
        smallint fmz_key PK
        smallint fmz_id UK "zone number 1-20"
        text fmz_name
        numeric area_km2
        geometry geom "MultiPolygon 4326"
    }
    dim_species {
        int species_key PK
        text species_name UK "canonical"
        text species_name_fr
        text species_group
        boolean is_sport_fish
        boolean is_taxon_group
        int advisory_species_code
    }
    species_alias {
        text raw_name PK
        int species_key FK
    }
    dim_waterbody {
        int waterbody_key PK
        text waterbody_lid UK "ZZ-EEEE-NNNNN"
        text display_name
        text entity_type
        smallint fmz_key FK
        numeric surface_area_ha
        numeric max_depth_m
        text thermal_regime
        boolean has_polygon
        boolean in_registry
        geometry geom_point "Point 4326"
        geometry geom "MultiPolygon 4326"
    }
    fact_stocking {
        bigint stocking_key PK
        text source "recent | historical"
        text source_record_id
        int waterbody_key FK "nullable"
        int species_key FK
        smallint fmz_key FK
        smallint stocking_year
        date stocking_date
        bigint fish_count
        text developmental_stage
        boolean possible_duplicate
        geometry geom
    }
    fact_species_presence {
        bigint presence_key PK
        bigint ara_summary_id
        text segment_type "polygon | line"
        int waterbody_key FK "nullable"
        int species_key FK
        smallint fmz_key FK
    }
    fact_access_point {
        int access_point_key PK
        bigint ogf_id UK
        text access_type
        text has_parking
        int waterbody_key FK "nearest within 500 m"
        numeric match_distance_m
        smallint fmz_key FK
        geometry geom
    }
    fact_regulation {
        int regulation_key PK
        text scope "zone_wide | waterbody_exception | additional_opportunity | fish_sanctuary"
        smallint fmz_key FK
        bigint regulation_area_id "NULL for zone-wide"
        int species_key FK "nullable"
        text season_text
        text season_open_md
        text season_close_md
        smallint sport_limit
        smallint conservation_limit
    }
    bridge_regulation_waterbody {
        bigint regulation_area_id PK
        int waterbody_key PK
        text match_method "lid | spatial"
    }
    fact_advisory {
        bigint advisory_key PK
        bigint guide_location_id
        int waterbody_key FK "nullable"
        text match_method "spatial | name"
        int species_key FK
        smallint fmz_key FK
        text population_type
        text length_category
        smallint meals_per_month "0 = do not eat"
        geometry geom
    }
```

## Grain of each fact

| Table | One row is | Rows |
|-------|-----------|------|
| `fact_stocking` | one stocking event (one source record) | ~173k |
| `fact_species_presence` | one species recorded in one ARA survey summary | ~139k |
| `fact_access_point` | one fishing access point | ~3.8k |
| `fact_regulation` | one rule for one species in one zone or regulation area | ~4k |
| `fact_advisory` | one advisory: location x species x population x length class | ~111k |
