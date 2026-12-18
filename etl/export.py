"""Export: write each analytical view to exports/*.csv for Tableau Public.

Usage:
    python -m etl.export
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import Engine

from etl import config
from etl.load import get_engine

log = logging.getLogger("export")

# csv name -> (relation, ORDER BY) ; a stable order keeps git diffs small
EXPORTS: dict[str, tuple[str, str]] = {
    "lake_report_card": ("mv_lake_report_card", "waterbody_lid"),
    "stocking_events": ("vw_stocking_events", "stocking_key"),
    "stocking_by_year_species": ("vw_stocking_by_year_species", "stocking_year, species_name, fmz_id"),
    "waterbody_species": ("vw_waterbody_species", "waterbody_lid, species_name"),
    "species_diversity_by_fmz": ("vw_species_diversity_by_fmz", "fmz_id"),
    "hidden_gems": ("vw_hidden_gems", "fmz_id, rank_in_fmz, waterbody_lid"),
    "access_points": ("vw_access_points", "ogf_id"),
    "advisory_summary": ("vw_advisory_summary", "guide_location_id, species_name"),
    "zone_regulations": ("vw_zone_regulations", "fmz_id, species_name, season_text"),
}
# internal surrogate keys mean nothing to a dashboard user
DROP_COLUMNS = {"waterbody_key", "stocking_key"}


def export_relation(engine: Engine, relation: str, order_by: str, path: Path) -> int:
    raw = engine.raw_connection()
    try:
        with raw.cursor() as cur:
            cur.execute(f"SELECT * FROM {relation} LIMIT 0")
            cols = [d[0] for d in cur.description if d[0] not in DROP_COLUMNS]
            select = ", ".join(f'"{c}"' for c in cols)
            sql = (f"COPY (SELECT {select} FROM {relation} ORDER BY {order_by}) "
                   "TO STDOUT WITH (FORMAT csv, HEADER true)")
            with path.open("w", encoding="utf-8", newline="") as fh:
                cur.copy_expert(sql, fh)
    finally:
        raw.close()
    with path.open(encoding="utf-8") as fh:
        return sum(1 for _ in fh) - 1


def run(engine: Engine | None = None, out_dir: Path | None = None) -> dict[str, int]:
    engine = engine or get_engine()
    out_dir = out_dir or config.EXPORT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    for name, (relation, order_by) in EXPORTS.items():
        counts[name] = export_relation(engine, relation, order_by, out_dir / f"{name}.csv")
        log.info("%-28s %8d rows", name + ".csv", counts[name])
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "attribution": "Contains information licensed under the Open Government Licence – Ontario.",
        "rows": counts,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()


if __name__ == "__main__":
    main()
