# ontario-fish-finder

**Where should I fish in Ontario, what will I catch, what are the rules, and is it safe to eat?**

Ontario publishes the answers as nine separate open datasets in three formats, with no shared key
between half of them. This project pulls them all, cleans them, models them as a PostGIS star
schema and exports tidy tables for Tableau Public.

> **Independent project.** Not affiliated with, endorsed by or produced by the Government of
> Ontario. Nothing here is fishing or health advice: always check the official
> [fishing regulations](https://www.ontario.ca/document/ontario-fishing-regulations-summary) and the
> [Guide to Eating Ontario Fish](https://www.ontario.ca/page/guide-eating-ontario-fish) before you
> fish or eat your catch.
>
> Contains information licensed under the Open Government Licence – Ontario.

## What it does

| | |
|---|---|
| **Extract** | 7 ArcGIS REST layers (paged, retried, rate-limited) and 2 file datasets: about 720,000 source records |
| **Transform** | Normalises waterbody IDs and species names, harmonises 23 life-stage labels to 7, parses free-text seasons and limits |
| **Model** | 3 dimensions, 5 facts and a bridge in PostgreSQL + PostGIS; spatial matching for sources with no ID |
| **Analyse** | 7 commented SQL questions: `ST_DWithin`, KNN, window functions, Shannon diversity, grouping sets |
| **Export** | 9 CSVs for Tableau Public, rebuilt monthly by GitHub Actions |
| **Verify** | 154 pytest checks on transforms, pagination, row counts and exports |

## Interactive map

**[katsuma0.github.io/on-fish-data](https://katsuma0.github.io/on-fish-data/)** - every graded water, hidden gems, access points, eating advisories and fishing zones on one Leaflet map, served by GitHub Pages from [`docs/`](docs/index.html). Rebuild its data with `make map`.

## Dashboards

Tableau Public links (placeholders until published; build specs are in [`tableau/`](tableau/README.md)):

| Dashboard | Question | Link |
|-----------|----------|------|
| Find a lake | Where can I catch a species near me? | `https://public.tableau.com/app/profile/<your-profile>/viz/OntarioFishFinder/FindaLake` |
| A century of stocking | How has stocking changed since 1905? | `https://public.tableau.com/app/profile/<your-profile>/viz/OntarioFishFinder/StockingHistory` |
| Hidden gems | Which stocked waters have no mapped access? | `https://public.tableau.com/app/profile/<your-profile>/viz/OntarioFishFinder/HiddenGems` |
| Zones, rules and eating advice | How do the zones compare? | `https://public.tableau.com/app/profile/<your-profile>/viz/OntarioFishFinder/Zones` |

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Ontario open data"]
        A1["ArcGIS REST<br/>stocking x2, ARA x2,<br/>access points, zones,<br/>waterbody identifier"]
        A2["data.ontario.ca files<br/>regulations XLSX,<br/>eating guide CSV"]
    end
    subgraph ETL["Python ETL"]
        E["extract.py<br/>paging, retries,<br/>rate limit"]
        T["transform.py<br/>normalise, parse,<br/>count quality issues"]
        L["load.py<br/>COPY + to_postgis"]
    end
    subgraph DB["PostgreSQL + PostGIS"]
        S["stg.*"]
        W["star schema<br/>dim_* / fact_*"]
        V["views"]
    end
    A1 --> E
    A2 --> E
    E -->|"data/raw"| T
    T -->|"data/processed<br/>Parquet"| L
    L --> S
    S -->|"build_star.sql<br/>spatial matching"| W
    W --> V
    V -->|"export.py"| X["exports/*.csv"]
    X --> TP["Tableau Public"]
    T -.->|"dq_metrics.json"| Q["docs/data_quality.md"]
    W -.-> Q
    GH["GitHub Actions<br/>monthly"] -.-> E
```

The model is documented in [`docs/erd.md`](docs/erd.md) (Mermaid ERD) and
[`docs/data_dictionary.md`](docs/data_dictionary.md).

## How to run

Requires Docker, Python 3.11+ and `make`.

```bash
git clone https://github.com/katsuma0/on-fish-data.git
```

```bash
cd on-fish-data
```

```bash
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

```bash
cp .env.example .env
```

```bash
make up
```

```bash
make all
```

`make all` runs extract, transform, load, export and the quality report. Expect about 15 minutes
for the download (it pauses between requests to be polite to the public servers), 2 minutes for the
transform and 3 minutes for the load. Raw data is about 700 MB and is not committed.

| Target | What it does |
|--------|--------------|
| `make up` / `make down` | Start / stop Postgres + PostGIS |
| `make extract` | Download every source to `data/raw` (resumes if interrupted) |
| `make transform` | Clean and normalise to `data/processed` |
| `make load` | Transform, then build the star schema |
| `make export` | Write the Tableau CSVs to `exports/` |
| `make map` | Rebuild the web map data in `docs/map/data/` |
| `make quality` | Regenerate `docs/data_quality.md` |
| `make test` | Run pytest |
| `make queries` | Run every query in `queries/` |

Run one query with your own parameters:

```bash
psql postgresql://fish:fish@localhost:5432/fishfinder -v lat=46.49 -v lon=-80.99 -v radius_km=50 -v species="'Lake Trout'" -f queries/01_top_lakes_by_species_near_point.sql
```

## Repository layout

```
etl/        config.py, extract.py, normalize.py, transform.py, load.py, export.py, quality.py
sql/        schema.sql, build_star.sql, indexes.sql, views.sql
queries/    one commented .sql file per question
exports/    CSVs written from the views (the Tableau data sources)
tableau/    build spec for each dashboard, screenshots
docs/       erd.md, data_dictionary.md, data_quality.md
tests/      pytest: normalisation, transforms, pagination, row counts
.github/    refresh.yml (monthly rebuild), ci.yml (unit tests)
```

## Sample results

Real output from the current exports. Queries are in [`queries/`](queries).

### 01 · Walleye waters within 40 km of Peterborough

`ST_DWithin` on geography, with a semi-join on species presence.

| Waterbody | Distance (km) | Area (ha) | Sport species | Access points | Last stocked | Meals / month | Score | Grade |
|-----------|--------------:|----------:|--------------:|--------------:|-------------:|--------------:|------:|:-----:|
| Little Lake | 0.9 | 60 | 8 | 2 | 2017 | 10.0 | 89 | A |
| Chemong Lake | 11.4 | 2,481 | 8 | 4 | 1987 | 13.9 | 71 | A |
| Pigeon Lake | 23.6 | 5,345 | 9 | 2 | 1987 | 13.1 | 71 | A |
| Stony Lake | 32.9 | 2,825 | 11 | 2 | 1989 | 12.8 | 71 | A |
| Otonabee River | 17.7 | | 10 | 13 | 1991 | 11.6 | 69 | B |
| Lovesick Lake | 29.6 | 257 | 8 | 1 | 1989 | 13.8 | 67 | B |

Score and grade are this project's ranking heuristic, not an official rating.

### 02 · Stocking by decade

Fish counts fall 99% from the 1950s peak while the number of stocking events only halves. The
programme moved from releasing eggs and fry by the million to far fewer yearlings.

| Decade | Events | Waterbodies | Fish (millions) | % eggs and fry | % yearlings | Fish per event |
|-------:|-------:|------------:|----------------:|---------------:|------------:|---------------:|
| 1940 | 12,911 | 2,522 | 2,565.1 | 98.0 | 0.6 | 198,672 |
| 1950 | 34,958 | 4,290 | 3,089.5 | 97.1 | 1.1 | 88,378 |
| 1960 | 25,477 | 3,769 | 649.1 | 93.2 | 4.5 | 25,478 |
| 1970 | 17,919 | 3,118 | 170.3 | 70.7 | 20.3 | 9,504 |
| 1980 | 19,288 | 3,100 | 196.2 | 55.5 | 30.9 | 10,170 |
| 1990 | 17,604 | 3,032 | 167.8 | 39.8 | 39.5 | 9,534 |
| 2000 | 20,595 | 2,672 | 144.0 | 36.0 | 44.6 | 6,993 |
| 2010 | 16,550 | 2,374 | 79.6 | 19.7 | 54.1 | 4,809 |
| 2020 (to 2026) | 7,654 | 2,026 | 26.1 | 16.3 | 55.1 | 3,414 |

Brook Trout is the most-stocked species in every decade since the 1940s.

### 03 · Hidden gems: stocked, but no mapped access point

`RANK()` and a running share partitioned by zone, plus a KNN join for the nearest access point.

| Zone | Waterbody | District | Stocked (last 10 yrs) | Fish | Nearest access (km) | Rank in zone |
|-----:|-----------|----------|-----------------------|-----:|--------------------:|-------------:|
| 7 | Icicle Lake | Thunder Bay | Splake | 251,090 | 33.3 | 1 |
| 7 | Lukinto Lake | Thunder Bay | Splake | 248,074 | 37.8 | 2 |
| 7 | Margo Lake | Thunder Bay | Rainbow Trout, Splake | 200,805 | 38.5 | 3 |
| 16 | Chesley Lake | Bruce | Walleye | 687,508 | 10.4 | 1 |
| 16 | Gould Lake | Bruce | Walleye | 344,785 | 16.5 | 2 |

"No mapped access" means none in the provincial access-point dataset. Ramsey Lake in downtown
Sudbury ranks second in its zone, which says more about gaps in that dataset than about the lake.

### 05 · Species diversity by Fisheries Management Zone

Shannon index computed in SQL. Richness follows survey effort, so the surveyed-waters column
matters as much as the index.

| Zone | Surveyed waters | Species | Shannon H' | Evenness | Signature species (x province rate) |
|-----:|----------------:|--------:|-----------:|---------:|-------------------------------------|
| 16 | 2,690 | 148 | 4.00 | 0.80 | Least Darter (4.5x) |
| 17 | 364 | 120 | 4.01 | 0.84 | Atlantic Salmon (8.6x) |
| 18 | 1,432 | 112 | 3.76 | 0.80 | Bridle Shiner (9.0x) |
| 15 | 4,155 | 112 | 3.48 | 0.74 | Fallfish (2.8x) |
| 10 | 3,469 | 107 | 3.50 | 0.75 | Round Whitefish (3.8x) |

### 06 · Walleye: how fish size changes eating advice

Ontario-wide average advised meals a month for the general population: **10.5** for Walleye under
45 cm, **4.9** at 45 to 65 cm and **2.2** over 65 cm. Mercury is the main cause.

## Data sources

All from [Ontario GeoHub](https://geohub.lio.gov.on.ca) and the
[Ontario Data Catalogue](https://data.ontario.ca), under the
[Open Government Licence – Ontario](https://www.ontario.ca/page/open-government-licence-ontario).

| Dataset | Access | Records |
|---------|--------|--------:|
| Fish stocking data for recreational purposes (2016 onward) | ArcGIS FeatureServer | 12,832 |
| Historical fish stocking data (1905-2015) | ArcGIS FeatureServer | 160,304 |
| Aquatic resource area polygon segment | ArcGIS MapServer | 135,332 |
| Aquatic resource area line segment | ArcGIS MapServer | 369,469 |
| Fishing access point | ArcGIS MapServer | 3,750 |
| Fisheries management zone | ArcGIS MapServer | 20 |
| Ontario waterbody location identifier | ArcGIS MapServer | 38,007 |
| Recreational fishing regulations data | XLSX download | 9 sheets |
| Guide to Eating Ontario Fish: advisory database | CSV download | 110,502 |

Endpoints are in [`etl/config.py`](etl/config.py). The regulations and the eating guide are not
published as REST services, so they are downloaded as files; their current URLs are looked up
through the catalogue API because the file names change each year.

## Data quality

The interesting part of this project. Full write-up with counts from the latest run:
[`docs/data_quality.md`](docs/data_quality.md). Highlights:

- **14% of stocking events have no waterbody ID** and zero coordinates. They are kept for
  province-wide totals and excluded from lake-level views.
- **Three of the sources have no waterbody ID at all.** Access points, fish sanctuaries and eating
  advisories are attached to the nearest waterbody within 500 m (97%, 98% and 98% matched).
- **The waterbody layer nests features.** "Kawartha Lakes" overlaps Chemong Lake, and bays overlap
  their lake, so "nearest waterbody" is ambiguous. Matching prefers a whole waterbody over a part
  or a group.
- **ARA repeats its attributes on every map segment**: 504,801 segments are really 59,924 surveys.
  Counting segments would overstate species occurrences about eightfold.
- **Regulations are free text**: 194 spellings of a season. Fixed-date seasons are parsed; relative
  ones (`3rd Sat. in May`) are deliberately left as text.
- **Regulations are many-to-many**: one rule area covers up to 4,128 waterbodies, hence the bridge
  table.
- **20,436 possible duplicate stocking events** are flagged, not deleted.

## Design decisions

- **Full refresh, not incremental.** The sources have no change feed and the whole pipeline runs
  in about 20 minutes, so every run rebuilds from scratch. Simpler and always consistent.
- **Python cleans, SQL models.** Row-level cleaning lives in small pure functions with unit tests.
  Keys, joins and spatial matching live in SQL, where they are easier to read and verify.
- **Unmatched rows are kept.** A fact with no waterbody keeps a NULL key and still counts in
  totals; the quality report says how many.
- **Geometry is generalised at download** (about 20 m) to keep the pull polite and the database
  small. Fine for matching and maps, not for measuring area.
- **The lake score is a heuristic** for ranking and filtering, documented in the data dictionary.
  It is not an official rating.

## Limitations

- Species presence means "recorded at least once", from surveys of very different ages. A missing
  species is not evidence of absence.
- Only waterbodies in the provincial identifier layer (about 38,000) have polygons, so spatial
  matches favour registered lakes.
- Regulations are the current year only; there is no history.
- Tableau dashboards are specified but not yet published; the links above are placeholders.

## Licence and attribution

Contains information licensed under the Open Government Licence – Ontario.

This is an independent portfolio project. It is not affiliated with, endorsed by or produced by
the Government of Ontario, the Ministry of Natural Resources or the Ministry of the Environment,
Conservation and Parks. The data is provided as is, with no warranty.
