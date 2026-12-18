"""Build the data files for the interactive web map (docs/index.html).

Reads the Tableau exports plus the cleaned zone polygons and writes compact
JSON to docs/map/data.  No database needed, so it can be re-run on its own.

Usage:
    python -m etl.build_map
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import geopandas as gpd
import pandas as pd

from etl import config

log = logging.getLogger("build_map")

MAP_DIR = config.DOCS_DIR / "map" / "data"
ZONE_TOLERANCE_DEG = 0.01  # ~1 km: zones are a backdrop, not a survey


def _num(v, digits: int | None = None):
    """JSON-safe number: NaN -> None, whole floats -> int."""
    if pd.isna(v):
        return None
    f = float(v)
    if digits is not None:
        f = round(f, digits)
    return int(f) if f == int(f) else f


def _txt(v):
    return None if pd.isna(v) else str(v)


def _flag(v) -> int:
    return 1 if str(v).lower() in ("t", "true") else 0


def _write(name: str, obj, out_dir: Path) -> int:
    path = out_dir / name
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    log.info("%-18s %7.0f KB", name, path.stat().st_size / 1024)
    return path.stat().st_size


def build_lakes(card: pd.DataFrame, gems: pd.DataFrame, species_index: dict[str, int]) -> dict:
    gem = gems.set_index("waterbody_lid")[["rank_in_fmz", "nearest_access_km"]].to_dict("index")
    card = card.dropna(subset=["latitude", "longitude"])
    rows = []
    for r in card.itertuples(index=False):
        sport = [] if pd.isna(r.sport_species) else [species_index[s] for s in r.sport_species.split(", ")]
        g = gem.get(r.waterbody_lid)
        rows.append([
            r.waterbody_lid, r.waterbody_name, _num(r.latitude, 5), _num(r.longitude, 5),
            _num(r.fmz_id), r.grade, _num(r.fishing_score), _txt(r.entity_type), _txt(r.district),
            _num(r.surface_area_ha, 1), _num(r.max_depth_m, 1), _txt(r.thermal_regime),
            _num(r.species_count), sport,
            _num(r.stocking_events), _num(r.stocking_events_recent), _num(r.fish_stocked_recent),
            _num(r.last_stocked_year), _txt(r.species_stocked_recent),
            _num(r.access_points), _num(r.boat_launches),
            _num(r.exception_rules), _flag(r.has_sanctuary), _flag(r.has_additional_opportunity),
            _num(r.advisory_species), _num(r.avg_meals_general, 1),
            [_num(r.score_species), _num(r.score_stocking), _num(r.score_access), _num(r.score_eating)],
            [_num(g["rank_in_fmz"]), _num(g["nearest_access_km"], 1)] if g else None,
        ])
    cols = ["lid", "name", "lat", "lon", "fmz", "grade", "score", "type", "district", "area", "depth",
            "thermal", "species", "sport", "stockEvents", "stockRecent", "fishRecent", "lastStocked",
            "stockedSpecies", "access", "boats", "exceptions", "sanctuary", "opportunity",
            "advisorySpecies", "meals", "scores", "gem"]
    return {"cols": cols, "rows": rows}


def build_advisories(adv: pd.DataFrame, species_index: dict[str, int]) -> dict:
    adv = adv.dropna(subset=["latitude", "longitude"])
    rows = []
    for loc_id, g in adv.groupby("guide_location_id", sort=True):
        first = g.iloc[0]
        fish = [
            [species_index[r.species_name], _num(r.avg_meals_general, 1), _num(r.min_meals_general),
             _num(r.do_not_eat_from_cm), _txt(r.main_cause), _num(r.avg_meals_sensitive, 1)]
            for r in g.sort_values("species_name").itertuples(index=False)
        ]
        rows.append([int(loc_id), first.location_name, _num(first.latitude, 5), _num(first.longitude, 5),
                     _num(first.fmz_id), _txt(first.waterbody_lid), _num(g.avg_meals_general.mean(), 1), fish])
    return {"cols": ["id", "name", "lat", "lon", "fmz", "lid", "meals", "fish"],
            "fishCols": ["species", "meals", "minMeals", "doNotEatFromCm", "cause", "mealsSensitive"],
            "rows": rows}


def build_access(acc: pd.DataFrame) -> dict:
    rows = [
        [_txt(r.site_name), _txt(r.access_type), _num(r.latitude, 5), _num(r.longitude, 5),
         _txt(r.has_parking), _txt(r.has_user_fee), _txt(r.waterbody_name), _num(r.fmz_id)]
        for r in acc.itertuples(index=False)
    ]
    return {"cols": ["name", "type", "lat", "lon", "parking", "fee", "waterbody", "fmz"], "rows": rows}


def build_regulations(regs: pd.DataFrame) -> dict:
    out: dict[str, list] = {}
    for fmz, g in regs.groupby("fmz_id"):
        out[str(int(fmz))] = [
            [r.species_name, _txt(r.season_text), _num(r.sport_limit), _num(r.conservation_limit)]
            for r in g.sort_values(["species_name", "season_text"]).itertuples(index=False)
        ]
    return out


def build_zones(fmz: gpd.GeoDataFrame, diversity: pd.DataFrame) -> dict:
    g = fmz[["fmz_id", "geometry"]].copy()
    g["geometry"] = g.geometry.simplify(ZONE_TOLERANCE_DEG, preserve_topology=True)
    # make_valid can leave stray lines/points behind; keep the polygon parts only
    g = g.explode(index_parts=False)
    g = g[g.geom_type == "Polygon"].dissolve(by="fmz_id", as_index=False)
    g = g.merge(
        diversity[["fmz_id", "species_richness", "sport_species", "surveyed_waters", "top_5_species"]],
        on="fmz_id", how="left",
    )
    gj = json.loads(g.to_json(drop_id=True))
    for f in gj["features"]:  # 4 decimals (~10 m) is far finer than the simplification
        f["geometry"]["coordinates"] = _round_coords(f["geometry"]["coordinates"])
        f["properties"] = {k: (None if isinstance(v, float) and pd.isna(v) else v)
                           for k, v in f["properties"].items()}
    return gj


def _round_coords(c):
    if not c:
        return c
    if isinstance(c[0], (int, float)):
        return [round(c[0], 4), round(c[1], 4)]
    return [_round_coords(x) for x in c]


def run(export_dir: Path | None = None, processed_dir: Path | None = None,
        out_dir: Path | None = None) -> dict:
    export_dir = export_dir or config.EXPORT_DIR
    processed_dir = processed_dir or config.PROCESSED_DIR
    out_dir = out_dir or MAP_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    card = pd.read_csv(export_dir / "lake_report_card.csv")
    adv = pd.read_csv(export_dir / "advisory_summary.csv")
    gems = pd.read_csv(export_dir / "hidden_gems.csv")
    acc = pd.read_csv(export_dir / "access_points.csv")
    regs = pd.read_csv(export_dir / "zone_regulations.csv")
    diversity = pd.read_csv(export_dir / "species_diversity_by_fmz.csv")
    manifest = json.loads((export_dir / "manifest.json").read_text())

    names = set(adv.species_name) | set(regs.species_name)
    for s in card.sport_species.dropna():
        names.update(s.split(", "))
    species = sorted(names)
    index = {s: i for i, s in enumerate(species)}

    lakes = build_lakes(card, gems, index)
    advisories = build_advisories(adv, index)
    access = build_access(acc)
    sport = sorted({species[i] for row in lakes["rows"] for i in row[13]})
    meta = {
        "generated_at": manifest["generated_at"],
        "species": species,
        "sportSpecies": sport,
        "counts": {"lakes": len(lakes["rows"]), "advisories": len(advisories["rows"]),
                   "access": len(access["rows"]), "gems": int(len(gems))},
    }
    _write("lakes.json", lakes, out_dir)
    _write("advisories.json", advisories, out_dir)
    _write("access.json", access, out_dir)
    _write("regulations.json", build_regulations(regs), out_dir)
    _write("meta.json", meta, out_dir)
    zones_path = processed_dir / "fmz.parquet"
    if zones_path.exists():
        _write("zones.geojson", build_zones(gpd.read_parquet(zones_path), diversity), out_dir)
    else:  # zone outlines only change when the province redraws them; keep the committed file
        log.warning("no %s - keeping the existing zones.geojson", zones_path)
    return meta


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()


if __name__ == "__main__":
    main()
