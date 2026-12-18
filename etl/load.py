"""Load: cleaned Parquet -> stg.* tables, then build the star schema in SQL.

Steps
  1. sql/schema.sql      (drop + create dims/facts)
  2. data/processed/*.parquet -> stg.<name>   (COPY for tables, to_postgis for geometry)
  3. sql/build_star.sql  (dims, surrogate keys, spatial matching)
  4. sql/indexes.sql, sql/views.sql

Usage:
    python -m etl.load
"""
from __future__ import annotations

import csv
import io
import logging
from pathlib import Path

import geopandas as gpd
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from etl import config

log = logging.getLogger("load")

GEO_TABLES = {"fmz", "waterbody_registry", "ara_polygon", "access_point"}
TABLES = [
    "fmz", "waterbody_registry", "ara_summary", "ara_species", "ara_polygon",
    "stocking", "access_point", "regulation", "regulation_area_waterbody",
    "sanctuary_location", "advisory", "species", "species_alias",
]
STAR_TABLES = [
    "dim_fmz", "dim_species", "species_alias", "dim_waterbody", "fact_stocking",
    "fact_species_presence", "fact_access_point", "fact_regulation",
    "bridge_regulation_waterbody", "fact_advisory",
]


def get_engine(url: str | None = None) -> Engine:
    return create_engine(url or config.DATABASE_URL)


def run_sql_file(engine: Engine, path: Path) -> None:
    """Execute a multi-statement .sql file in one transaction."""
    log.info("running %s", path.name)
    raw = engine.raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute("SELECT set_config('fishfinder.match_radius_m', %s, false)",
                        (str(config.MATCH_RADIUS_M),))
            cur.execute(path.read_text())
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


def _copy_insert(table, conn, keys, data_iter) -> None:
    """pandas.to_sql insertion method using COPY (orders of magnitude faster than INSERT)."""
    buf = io.StringIO()
    csv.writer(buf).writerows(data_iter)
    buf.seek(0)
    cols = ", ".join(f'"{k}"' for k in keys)
    with conn.connection.cursor() as cur:
        cur.copy_expert(f'COPY "{table.schema}"."{table.name}" ({cols}) FROM STDIN WITH CSV', buf)


def load_staging(engine: Engine, processed_dir: Path | None = None) -> dict[str, int]:
    processed_dir = processed_dir or config.PROCESSED_DIR
    counts = {}
    for name in TABLES:
        path = processed_dir / f"{name}.parquet"
        if name in GEO_TABLES:
            gdf = gpd.read_parquet(path)
            gdf.to_postgis(name, engine, schema="stg", if_exists="replace", index=False, chunksize=5000)
            counts[name] = len(gdf)
        else:
            df = pd.read_parquet(path)
            df.to_sql(name, engine, schema="stg", if_exists="replace", index=False,
                      method=_copy_insert, chunksize=50000)
            counts[name] = len(df)
        log.info("stg.%-28s %8d rows", name, counts[name])
    return counts


def row_counts(engine: Engine, tables: list[str] | None = None) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
            for t in (tables or STAR_TABLES)
        }


def run(engine: Engine | None = None, processed_dir: Path | None = None) -> dict[str, int]:
    engine = engine or get_engine()
    run_sql_file(engine, config.SQL_DIR / "schema.sql")
    load_staging(engine, processed_dir)
    for f in ("build_star.sql", "indexes.sql", "views.sql"):
        run_sql_file(engine, config.SQL_DIR / f)
    counts = row_counts(engine)
    for t, n in counts.items():
        log.info("%-30s %8d rows", t, n)
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()


if __name__ == "__main__":
    main()
