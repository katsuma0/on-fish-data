"""Transform: data/raw -> cleaned staging tables in data/processed (Parquet).

Each build_* function is a pure DataFrame -> DataFrame transform so it can be
unit-tested without the network or a database.  Data-quality counters are
collected along the way and written to data/processed/dq_metrics.json; they
feed docs/data_quality.md.

Usage:
    python -m etl.transform
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import geopandas as gpd
import pandas as pd

from etl import config
from etl import normalize as nz

log = logging.getLogger("transform")


# ---------------------------------------------------------------------------
# Raw readers
# ---------------------------------------------------------------------------
def read_arcgis(name: str, raw_dir: Path | None = None) -> pd.DataFrame:
    """Read every saved page of an attribute-only (Esri JSON) layer."""
    pages = sorted(((raw_dir or config.RAW_DIR) / name).glob("page_*.json"))
    if not pages:
        raise FileNotFoundError(f"no raw pages for {name}; run `make extract` first")
    rows: list[dict] = []
    for p in pages:
        body = json.loads(p.read_text())
        rows.extend(f.get("attributes") or f.get("properties") for f in body["features"])
    return pd.DataFrame(rows)


def read_arcgis_geo(name: str, raw_dir: Path | None = None) -> gpd.GeoDataFrame:
    """Read every saved page of a GeoJSON layer into a GeoDataFrame (EPSG:4326)."""
    pages = sorted(((raw_dir or config.RAW_DIR) / name).glob("page_*.json"))
    if not pages:
        raise FileNotFoundError(f"no raw pages for {name}; run `make extract` first")
    frames = []
    for p in pages:
        feats = json.loads(p.read_text())["features"]
        if feats:
            frames.append(gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326"))
    return pd.concat(frames, ignore_index=True)


def _epoch_ms_to_date(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, unit="ms", errors="coerce").dt.date


def _place_case(value: str | None) -> str | None:
    """'DISTRICT OF KENORA' -> 'District of Kenora'."""
    if not value:
        return None
    return value.title().replace(" Of ", " of ").replace(" And ", " and ")


def _obj(values) -> pd.Series:
    """Object-dtype Series so None stays None (not NaN) through .map()."""
    return pd.Series(list(values), dtype="object")


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------
def build_fmz(raw: gpd.GeoDataFrame, dq: dict) -> gpd.GeoDataFrame:
    g = raw[["FISHERIES_MANAGEMENT_ZONE_ID", "geometry"]].rename(
        columns={"FISHERIES_MANAGEMENT_ZONE_ID": "fmz_id"}
    )
    g = g[g.fmz_id.between(1, 20)]
    g["geometry"] = g.geometry.make_valid()
    out = g.dissolve(by="fmz_id", as_index=False)
    dq["fmz"] = {"raw_rows": len(raw), "zones": len(out)}
    return out


def build_waterbody_registry(raw: pd.DataFrame, dq: dict) -> pd.DataFrame:
    """Ontario Waterbody Location Identifier layer -> one row per valid LID."""
    df = pd.DataFrame(
        {
            "waterbody_lid": _obj(nz.normalize_lid(v) for v in raw["WATERBODY_IDENT"]),
            "official_name": _obj(nz.clean_text(v) for v in raw["OFFICIAL_NAME"]),
            "french_name": _obj(nz.clean_text(v) for v in raw["EQUIVALENT_FRENCH_NAME"]),
            "unofficial_name": _obj(nz.clean_text(v) for v in raw["UNOFFICIAL_NAME"]),
            # the source disambiguates homonyms as 'Creek (1)', 'Channel (3)'
            "entity_type": _obj(
                re.sub(r"\s*\(\d+\)$", "", t) if (t := nz.clean_text(v)) else None
                for v in raw["ENTITY_TYPE"]
            ),
            "township": _obj(nz.clean_text(v) for v in raw["GEOGRAPHIC_TOWNSHIP_NAME"]),
            # territorial districts only exist in the north; fall back to the county/region
            "district": _obj(
                nz.clean_text(a) or nz.clean_text(b) or nz.clean_text(c)
                for a, b, c in zip(
                    raw["TERRITORIAL_DISTRICT"], raw["UPPER_TIER_MUNICIPALITY"],
                    raw["SINGLE_TIER_MUNICIPALITY"],
                )
            ),
            "latitude": pd.to_numeric(raw["LATITUDE_DECIMAL_DEGREES"], errors="coerce").values,
            "longitude": pd.to_numeric(raw["LONGITUDE_DECIMAL_DEGREES"], errors="coerce").values,
        }
    )
    for c in ("township", "district"):
        df[c] = df[c].map(_place_case)
    if "geometry" in raw:
        df["geometry"] = raw["geometry"].values
    bad_xy = ~df.apply(lambda r: nz.valid_coord(r.latitude, r.longitude), axis=1)
    df.loc[bad_xy, ["latitude", "longitude"]] = None
    invalid = int(df.waterbody_lid.isna().sum())
    df = df.dropna(subset=["waterbody_lid"])
    dupes = int(df.waterbody_lid.duplicated().sum())
    # keep the most complete row per LID (named rows first)
    df = (
        df.assign(_named=df.official_name.notna())
        .sort_values(["waterbody_lid", "_named"], ascending=[True, False])
        .drop_duplicates("waterbody_lid")
        .drop(columns="_named")
        .reset_index(drop=True)
    )
    dq["waterbody_identifier"] = {
        "raw_rows": len(raw),
        "invalid_lid": invalid,
        "duplicate_lid_rows": dupes,
        "rows_out": len(df),
        "no_official_name": int(df.official_name.isna().sum()),
        "coords_outside_ontario": int(bad_xy.sum()),
    }
    if "geometry" in df:
        gdf = gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4326")
        gdf["geometry"] = gdf.geometry.make_valid()
        return gdf
    return df


_ARA_COLS = {
    "ARA_SUMMARY_ID": "ara_summary_id",
    "ARA_IDENT": "ara_ident",
    "WATERBODY_LID": "waterbody_lid_raw",
    "OFFICIAL_WATERBODY_NAME": "official_name",
    "CORPORATE_WATERBODY_NAME": "corporate_name",
    "WATERBODY_TYPE": "waterbody_type",
    "FISHERIES_MANAGEMENT_ZONE_ID": "fmz_id",
    "FISH_SPECIES_SUMMARY": "species_summary",
    "THERMAL_REGIME": "thermal_regime",
    "SURFACE_AREA": "surface_area_ha",
    "MAXIMUM_DEPTH": "max_depth_m",
    "MEAN_DEPTH": "mean_depth_m",
    "SECCHI_DEPTH": "secchi_depth_m",
}


def build_ara_summary(poly: pd.DataFrame, line: pd.DataFrame, dq: dict) -> pd.DataFrame:
    """Collapse ARA polygon + line *segments* to one row per ARA summary.

    A summary (one surveyed waterbody) is split into many map segments that all
    repeat the same attributes, so segments are a ~5x duplication of the facts.
    """
    frames = []
    for seg_type, raw in (("polygon", poly), ("line", line)):
        cols = {k: v for k, v in _ARA_COLS.items() if k in raw.columns}
        f = pd.DataFrame(raw[list(cols)]).rename(columns=cols)
        for missing in set(_ARA_COLS.values()) - set(f.columns):
            f[missing] = None
        f["segment_type"] = seg_type
        frames.append(f)
    seg = pd.concat(frames, ignore_index=True)
    seg["waterbody_lid"] = _obj(nz.normalize_lid(v) for v in seg.waterbody_lid_raw)
    bad_lid = int((seg.waterbody_lid.isna() & ~seg.waterbody_lid_raw.map(nz.is_null)).sum())
    bad_fmz = ~pd.to_numeric(seg.fmz_id, errors="coerce").between(1, 20)
    seg.loc[bad_fmz, "fmz_id"] = None

    # polygon rows first so lakes win when a summary has both segment types
    seg = seg.sort_values(["ara_summary_id", "segment_type"], ascending=[True, False])
    agg = seg.groupby("ara_summary_id", sort=False).first().reset_index()  # first non-null per column
    conflicts = int(
        (seg.dropna(subset=["waterbody_lid"]).groupby("ara_summary_id").waterbody_lid.nunique() > 1).sum()
    )
    for c in ("official_name", "corporate_name", "waterbody_type", "thermal_regime", "ara_ident"):
        agg[c] = _obj(nz.clean_text(v) for v in agg[c])
    for c in ("surface_area_ha", "max_depth_m", "mean_depth_m", "secchi_depth_m"):
        agg[c] = pd.to_numeric(agg[c], errors="coerce")
        agg.loc[agg[c] <= 0, c] = None
    agg["fmz_id"] = pd.to_numeric(agg.fmz_id, errors="coerce").astype("Int64")
    agg["ara_summary_id"] = agg.ara_summary_id.astype("int64")
    dq["ara"] = {
        "polygon_segments": len(poly),
        "line_segments": len(line),
        "summaries": len(agg),
        "segments_per_summary": round(len(seg) / max(len(agg), 1), 2),
        "summaries_without_lid": int(agg.waterbody_lid.isna().sum()),
        "summaries_without_species": int(agg.species_summary.map(nz.is_null).sum()),
        "segments_malformed_lid": bad_lid,
        "segments_invalid_fmz": int(bad_fmz.sum()),
        "summaries_conflicting_lid": conflicts,
        "distinct_lids": int(agg.waterbody_lid.nunique()),
    }
    return agg.drop(columns=["waterbody_lid_raw"])


def build_ara_species(summary: pd.DataFrame, dq: dict) -> pd.DataFrame:
    """Explode the comma-separated species list to one row per summary x species."""
    s = summary[["ara_summary_id", "species_summary"]].dropna(subset=["species_summary"])
    raw_tokens = s.species_summary.str.split(",").explode()
    out = pd.DataFrame(
        {
            "ara_summary_id": s.ara_summary_id.loc[raw_tokens.index].values,
            "species_raw": raw_tokens.str.strip().values,
        }
    )
    out = out[out.species_raw.astype(bool)]
    out["species_name"] = _obj(nz.normalize_species(v) for v in out.species_raw)
    before = len(out)
    out = out.dropna(subset=["species_name"]).drop_duplicates(["ara_summary_id", "species_name"])
    dq["ara"]["species_rows"] = len(out)
    dq["ara"]["species_rows_merged_by_normalisation"] = before - len(out)
    return out.reset_index(drop=True)


def build_ara_polygons(poly: gpd.GeoDataFrame, dq: dict) -> gpd.GeoDataFrame:
    """Polygon segments that carry a LID (unioned per waterbody in SQL)."""
    g = poly[["WATERBODY_LID", "geometry"]].copy()
    g["waterbody_lid"] = _obj(nz.normalize_lid(v) for v in g.WATERBODY_LID)
    g = g.dropna(subset=["waterbody_lid"])
    g = g[g.geometry.notna() & ~g.geometry.is_empty]
    g["geometry"] = g.geometry.make_valid()
    dq["ara"]["polygon_segments_with_lid"] = len(g)
    return g[["waterbody_lid", "geometry"]].reset_index(drop=True)


def build_stocking(recent: pd.DataFrame, hist: pd.DataFrame, dq: dict) -> pd.DataFrame:
    """Union the two stocking layers onto one schema, one row per stocking event."""
    r = pd.DataFrame(
        {
            "source": "recent",
            "source_record_id": recent["ObjectId"].astype(str).values,
            "waterbody_lid_raw": recent["Waterbody_Location_Identifier"].values,
            "species_raw": recent["Species"].values,
            "stocking_year_raw": recent["Stocking_Year"].values,
            "stocking_date_raw": None,
            "fish_count": recent["Number_of_Fish_Stocked"].values,
            "stage_raw": recent["Developmental_Stage"].values,
            "stocking_purpose": None,
            "stock_strain": None,
            "mean_weight_g": None,
            "district": recent["MNRF_District"].values,
            "official_name": recent["Official_Waterbody_Name"].values,
            "unofficial_name": recent["Unoffcial_Waterbody_Name"].values,  # sic: typo is in the source
            "latitude": recent["Latitude"].values,
            "longitude": recent["Longitude"].values,
        }
    )
    h = pd.DataFrame(
        {
            "source": "historical",
            "source_record_id": hist["Stocking_ID"].astype(str).values,
            "waterbody_lid_raw": hist["Stocked_Waterbody_Location_Identifier"].values,
            "species_raw": hist["Species"].values,
            "stocking_year_raw": hist["Stocking_Year"].values,
            "stocking_date_raw": hist["Stocking_Date"].values,
            "fish_count": hist["Stocked_Fish_Count"].values,
            "stage_raw": hist["Developmental_Stage"].values,
            "stocking_purpose": hist["Stocking_Purpose"].values,
            "stock_strain": hist["Stock_Strain"].values,
            "mean_weight_g": hist["Mean_Weight"].values,
            "district": hist["District"].values,
            "official_name": hist["Stocked_Waterbody_Official_Name"].values,
            "unofficial_name": hist["Stocked_Waterbody_Unofficial_Name"].values,
            "latitude": hist["Stocked_Waterbody_Latitude"].values,
            "longitude": hist["Stocked_Waterbody_Longitude"].values,
        }
    )
    df = pd.concat([r, h], ignore_index=True)
    n_raw = len(df)

    df["waterbody_lid"] = _obj(nz.normalize_lid(v) for v in df.waterbody_lid_raw)
    df["species_name"] = _obj(nz.normalize_species(v) for v in df.species_raw)
    df["developmental_stage"] = _obj(nz.normalize_stage(v) for v in df.stage_raw)
    df["stocking_date"] = pd.to_datetime(
        df.stocking_date_raw, format="%m/%d/%Y", errors="coerce"
    ).dt.date
    year = _obj(nz.parse_year(v) for v in df.stocking_year_raw)
    date_year = pd.to_datetime(df.stocking_date).dt.year
    df["stocking_year"] = pd.to_numeric(year, errors="coerce").fillna(date_year).astype("Int64")
    df["fish_count"] = pd.to_numeric(df.fish_count, errors="coerce").round().astype("Int64")
    df["mean_weight_g"] = pd.to_numeric(df.mean_weight_g, errors="coerce")
    df.loc[df.mean_weight_g <= 0, "mean_weight_g"] = None
    for c in ("stocking_purpose", "stock_strain", "district", "official_name", "unofficial_name"):
        df[c] = _obj(nz.clean_text(v) for v in df[c])
    df["district"] = df.district.map(
        lambda v: v.removesuffix(" District").strip() if v else None
    )
    name = df.official_name.where(df.official_name.notna(), df.unofficial_name)
    df["waterbody_name_raw"] = name.map(
        lambda v: v.replace(" (Unofficial Name)", "") if isinstance(v, str) else None
    )
    ok_xy = df.apply(lambda x: nz.valid_coord(x.latitude, x.longitude), axis=1)
    df.loc[~ok_xy, ["latitude", "longitude"]] = None

    multi_year = df.stocking_year_raw.astype(str).str.len() > 4
    m = {
        "raw_rows_recent": len(recent),
        "raw_rows_historical": len(hist),
        "null_lid": int(df.waterbody_lid_raw.map(nz.is_null).sum()),
        "malformed_lid": int((df.waterbody_lid.isna() & ~df.waterbody_lid_raw.map(nz.is_null)).sum()),
        "null_species": int(df.species_name.isna().sum()),
        "null_or_unparsed_year": int(df.stocking_year.isna().sum()),
        "multi_year_labels": int(multi_year.sum()),
        "missing_or_invalid_coords": int((~ok_xy).sum()),
        "zero_fish_count": int((df.fish_count == 0).sum()),
        "null_fish_count": int(df.fish_count.isna().sum()),
        "null_stage": int(df.developmental_stage.isna().sum()),
        "stage_labels_raw": int(df.stage_raw.nunique()),
        "stage_labels_clean": int(df.developmental_stage.nunique()),
        "species_labels_raw": int(df.species_raw.nunique()),
        "species_labels_clean": int(df.species_name.nunique()),
        "null_purpose_historical": int(h.stocking_purpose.map(nz.is_null).sum()),
        "duplicate_source_ids": int(df.duplicated(["source", "source_record_id"]).sum()),
    }
    # Possible double counting: same water, species, date, count, stage and strain
    # under a different record ID.  Flagged, not removed (see docs/data_quality.md).
    key = ["source", "waterbody_lid_raw", "species_raw", "stocking_year_raw",
           "stocking_date_raw", "fish_count", "stage_raw", "stock_strain"]
    df["possible_duplicate"] = df.duplicated(key, keep="first")
    m["possible_duplicate_events"] = int(df.possible_duplicate.sum())
    m["possible_duplicate_events_with_lid"] = int((df.possible_duplicate & df.waterbody_lid.notna()).sum())
    overlap = set(df.loc[df.source == "recent", "stocking_year"].dropna()) & set(
        df.loc[df.source == "historical", "stocking_year"].dropna()
    )
    m["overlapping_years_between_layers"] = sorted(int(y) for y in overlap)

    # Rows that cannot be placed on the fact table at all.
    drop = df.species_name.isna() | df.stocking_year.isna() | df.fish_count.isna()
    m["rows_dropped"] = int(drop.sum())
    df = df[~drop].drop_duplicates(["source", "source_record_id"])
    m["rows_out"] = len(df)
    m["raw_rows"] = n_raw
    m["year_min"], m["year_max"] = int(df.stocking_year.min()), int(df.stocking_year.max())
    dq["stocking"] = m
    keep = [
        "source", "source_record_id", "waterbody_lid", "species_raw", "species_name",
        "stocking_year", "stocking_date", "fish_count", "developmental_stage",
        "stocking_purpose", "stock_strain", "mean_weight_g", "district",
        "waterbody_name_raw", "official_name", "unofficial_name", "latitude", "longitude",
        "possible_duplicate",
    ]
    return df[keep].reset_index(drop=True)


def build_access_points(raw: gpd.GeoDataFrame, dq: dict) -> gpd.GeoDataFrame:
    g = gpd.GeoDataFrame(
        {
            "ogf_id": raw["OGF_ID"].astype("int64"),
            "site_name": _obj(nz.clean_text(v) for v in raw["SITE_NAME"]).values,
            "access_type": _obj(nz.clean_text(v) for v in raw["FISHING_ACCESS_POINT_TYPE"]).values,
            "has_parking": raw["PARKING_PRESENCE_FLG"].values,
            "has_user_fee": raw["USER_FEE_FLG"].values,
            "is_accessible": raw["ACCESSIBILITY_FLG"].values,
            "ownership_type": raw["SITE_OWNERSHIP_TYPE"].values,
            "material_type": raw["MATERIAL_TYPE"].values,
            "visible": raw["VISIBILITY_IND"].values,
        },
        geometry=raw.geometry.values,
        crs="EPSG:4326",
    )
    flags = ["has_parking", "has_user_fee", "is_accessible", "ownership_type", "material_type"]
    for c in flags:  # 'Unknown' is the publisher's null
        g[c] = g[c].map(lambda v: "Unknown" if nz.is_null(v) else str(v).strip())
    n_raw = len(g)
    no_geom = g.geometry.isna() | g.geometry.is_empty
    dupes = g.ogf_id.duplicated()
    g = g[~no_geom & ~dupes]
    dq["access_point"] = {
        "raw_rows": n_raw,
        "missing_geometry": int(no_geom.sum()),
        "duplicate_ogf_id": int(dupes.sum()),
        "rows_out": len(g),
        "no_site_name": int(g.site_name.isna().sum()),
        **{f"unknown_{c}": int((g[c] == "Unknown").sum()) for c in flags},
    }
    return g.drop(columns="visible").reset_index(drop=True)


def _reg_rows(df: pd.DataFrame, scope: str, mapping: dict, other: list[str] | None = None) -> pd.DataFrame:
    """Map one regulation sheet onto the common rule layout."""
    out = pd.DataFrame({"scope": scope}, index=df.index)
    for target in (
        "fmz_id", "regulation_area_id", "area_description", "species_raw", "season_text",
        "limit_text", "limit_type", "size_limit_text", "bait_restriction", "gear_restriction",
        "effective_date", "expiry_date",
    ):
        src = mapping.get(target)
        out[target] = df[src].values if src else None
    if other:
        present = [c for c in other if c in df.columns]
        out["other_restriction"] = [
            " | ".join(str(v).strip() for v in row if not nz.is_null(v)) or None
            for row in df[present].itertuples(index=False)
        ]
    else:
        out["other_restriction"] = None
    return out


def build_regulations(sheets: dict[str, pd.DataFrame], dq: dict) -> pd.DataFrame:
    """Stack the regulation sheets into one rule table, one row per rule x species."""
    dates = {"effective_date": "Effective Date", "expiry_date": "Expiry Date"}
    parts = [
        _reg_rows(
            sheets["Zone Wide Seasons and Limits"], "zone_wide",
            {"fmz_id": "Zone Number", "species_raw": "Species", "season_text": "Season",
             "limit_text": "Limit Description", "limit_type": "Limit Type", **dates},
        ),
        _reg_rows(
            sheets["Zone Wide Regulations"], "zone_wide",
            {"fmz_id": "Zone Number", "bait_restriction": "Bait Restriction",
             "gear_restriction": "Gear Restriction", **dates},
            other=["General Catch and Possession Restriction"],
        ),
        _reg_rows(
            sheets["Waterbody Exceptions"], "waterbody_exception",
            {"fmz_id": "Zone Number", "regulation_area_id": "Waterbody OGF ID",
             "area_description": "Waterbody Description", "species_raw": "Species",
             "season_text": "Season", "limit_text": "Limit", "size_limit_text": "Size Limit Only",
             "bait_restriction": "Bait Restriction", "gear_restriction": "Gear Restriction", **dates},
            other=["Impounding Device Restriction", "Time of Day Restriction",
                   "Special Licence Tag", "General Catch and Possession Restriction"],
        ),
        _reg_rows(
            sheets["Additional Fishing Opportunity"], "additional_opportunity",
            {"fmz_id": "Zone Number", "regulation_area_id": "Waterbody OGF ID",
             "area_description": "Waterbody Description", "species_raw": "Species",
             "season_text": "Season", "limit_text": "Limit", "size_limit_text": "Size Limit Only", **dates},
        ),
        _reg_rows(
            sheets["Fish Sanctuaries"], "fish_sanctuary",
            {"fmz_id": "Zone Number", "regulation_area_id": "Fish Sanctuary OGF ID",
             "area_description": "Waterbody Description", "season_text": "Fish Sanctuary", **dates},
        ),
    ]
    df = pd.concat(parts, ignore_index=True)
    n_rules = len(df)
    exact_dupes = int(df.duplicated().sum())
    df = df.drop_duplicates()

    text_cols = ["area_description", "species_raw", "season_text", "limit_text", "limit_type",
                 "size_limit_text", "bait_restriction", "gear_restriction", "other_restriction"]
    for c in text_cols:
        df[c] = _obj(nz.clean_text(v) for v in df[c]).values
    for c in ("effective_date", "expiry_date"):
        df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
    df["fmz_id"] = pd.to_numeric(df.fmz_id, errors="coerce").astype("Int64")
    df["regulation_area_id"] = pd.to_numeric(df.regulation_area_id, errors="coerce").astype("Int64")

    season = pd.DataFrame([nz.parse_season(v) for v in df.season_text], index=df.index)
    limit = pd.DataFrame([nz.parse_limit(v) for v in df.limit_text], index=df.index)
    df = pd.concat([df, season, limit], axis=1)
    # A sanctuary's text describes when fishing is *closed*, not a season.
    sanct = df.scope == "fish_sanctuary"
    df.loc[sanct, ["season_open_md", "season_close_md"]] = None
    df.loc[sanct, "is_open_all_year"] = False

    has_season = df.season_text.notna() & ~df.season_text.fillna("").str.casefold().str.startswith("refer to")
    parsed = df.season_open_md.notna() | (df.is_closed_all_year == True)  # noqa: E712
    has_limit = df.limit_text.notna() & ~df.limit_text.fillna("").str.casefold().str.startswith("refer to")
    limit_parsed = df.sport_limit.notna() | df.conservation_limit.notna()

    # one row per member species for grouped labels ('Walleye and Sauger ...')
    df["species_name"] = [nz.expand_regulation_species(v) for v in df.species_raw]
    grouped = int((df.species_name.map(len) > 1).sum())
    df = df.explode("species_name", ignore_index=True)
    df["species_name"] = df.species_name.astype("object").where(df.species_name.notna(), None)
    for c in ("sport_limit", "conservation_limit"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
    for c in ("is_open_all_year", "is_closed_all_year"):
        df[c] = df[c].astype("boolean")

    dq["regulations"] = {
        "rules_raw": n_rules,
        "exact_duplicate_rules": exact_dupes,
        "rules_by_scope": df.drop_duplicates(
            [c for c in df.columns if c != "species_name"]
        ).scope.value_counts().to_dict(),
        "grouped_species_rules_expanded": grouped,
        "rows_out": len(df),
        "season_texts": int(has_season.sum()),
        "season_texts_fully_parsed": int((has_season & parsed).sum()),
        "limit_texts": int(has_limit.sum()),
        "limit_texts_parsed": int((has_limit & limit_parsed).sum()),
        "distinct_season_spellings": int(df.season_text.nunique()),
    }
    return df


def build_regulation_areas(sheets: dict[str, pd.DataFrame], dq: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(regulation area -> LID) and (sanctuary -> point) lookup tables."""
    wl = sheets["Waterbody Location"]
    area = pd.DataFrame(
        {
            "regulation_area_id": wl["Waterbody OGF ID"].astype("int64").values,
            "waterbody_lid": _obj(nz.normalize_lid(v) for v in wl["Waterbody Location Identifier"]).values,
            "official_name": _obj(nz.clean_text(v) for v in wl["Official Name"]).values,
            "unofficial_name": _obj(nz.clean_text(v) for v in wl["Unofficial Name"]).values,
            "latitude": wl["Latitude"].values,
            "longitude": wl["Longitude"].values,
        }
    )
    bad = int(area.waterbody_lid.isna().sum())
    area = area.dropna(subset=["waterbody_lid"])
    dupes = int(area.duplicated(["regulation_area_id", "waterbody_lid"]).sum())
    area = area.drop_duplicates(["regulation_area_id", "waterbody_lid"]).reset_index(drop=True)

    sl = sheets["Fish Sanctuary Location"]
    sanct = pd.DataFrame(
        {
            "regulation_area_id": sl["Fish Sanctuary OGF ID"].astype("int64").values,
            "latitude": sl["Latitude"].values,
            "longitude": sl["Longitude"].values,
        }
    ).drop_duplicates()

    rule_ids = set()
    for sheet in ("Waterbody Exceptions", "Additional Fishing Opportunity"):
        rule_ids |= set(sheets[sheet]["Waterbody OGF ID"])
    dq["regulations"].update(
        {
            "area_lid_rows": len(area),
            "area_lid_invalid": bad,
            "area_lid_duplicates": dupes,
            "regulation_areas": int(area.regulation_area_id.nunique()),
            "max_waterbodies_per_area": int(area.groupby("regulation_area_id").size().max()),
            "rule_areas_without_location": len(rule_ids - set(area.regulation_area_id)),
            "sanctuary_points": len(sanct),
            "sanctuaries_multi_zone_rows": int(
                sheets["Fish Sanctuaries"]["Fish Sanctuary OGF ID"].duplicated().sum()
            ),
        }
    )
    return area, sanct


def build_advisory(raw: pd.DataFrame, dq: dict) -> pd.DataFrame:
    df = pd.DataFrame(
        {
            "guide_year": raw["Guide Year"].astype("int64").values,
            "guide_location_id": raw["Waterbody Group"].astype("int64").values,
            "location_name": _obj(nz.clean_text(v) for v in raw["Guide Locname Eng"]).values,
            "location_name_fr": _obj(nz.clean_text(v) for v in raw["Guide Locname Fr"]).values,
            "location_description": _obj(
                nz.clean_text(str(v).split("|")[0]) for v in raw["Guide Locdesc"]
            ).values,
            "latitude": [nz.dms_int_to_decimal(v) for v in raw["Latitude"]],
            "longitude": [nz.dms_int_to_decimal(v, negative=True) for v in raw["Longitude"]],
            "advisory_species_code": raw["Species Code"].astype("int64").values,
            "species_raw": raw["Specname"].values,
            "species_name": _obj(nz.normalize_species(v) for v in raw["Specname"]).values,
            "species_name_fr": _obj(nz.clean_text(v) for v in raw["Nom D Espece"]).values,
            "population_type": raw["Population Type Desc"].values,
            "length_category": raw["Length Category Label"].values,
            "meals_per_month": raw["Adv Level"].astype("int64").values,
            "advisory_cause": _obj(nz.clean_text(v) for v in raw["Adv Cause Multiple Name"]).values,
        }
    )
    lengths = [nz.parse_length_category(v) for v in df.length_category]
    df["length_min_cm"] = pd.array([a for a, _ in lengths], dtype="Int64")
    df["length_max_cm"] = pd.array([b for _, b in lengths], dtype="Int64")
    ok_xy = df.apply(lambda r: nz.valid_coord(r.latitude, r.longitude), axis=1)
    df.loc[~ok_xy, ["latitude", "longitude"]] = None
    grain = ["guide_location_id", "advisory_species_code", "population_type", "length_category"]
    dupes = df.duplicated(grain)
    dq["advisory"] = {
        "raw_rows": len(raw),
        "locations": int(df.guide_location_id.nunique()),
        "species": int(df.species_name.nunique()),
        "duplicate_grain_rows": int(dupes.sum()),
        "invalid_coords_rows": int((~ok_xy).sum()),
        "unparsed_length_category": int(df.length_min_cm.isna().sum()),
        "do_not_eat_rows": int((df.meals_per_month == 0).sum()),
        "location_names_reused": int(
            df.drop_duplicates("guide_location_id").location_name.duplicated().sum()
        ),
        "rows_out": int((~dupes).sum()),
    }
    return df[~dupes].reset_index(drop=True)


def build_species(
    stocking: pd.DataFrame, ara_species: pd.DataFrame, regs: pd.DataFrame,
    advisory: pd.DataFrame, dq: dict,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """dim_species + alias table from every species spelling seen in any source."""
    alias = pd.concat(
        [
            stocking[["species_raw", "species_name"]].assign(source="stocking"),
            ara_species[["species_raw", "species_name"]].assign(source="ara"),
            advisory[["species_raw", "species_name"]].assign(source="advisory"),
            regs[["species_raw", "species_name"]].assign(source="regulations"),
        ],
        ignore_index=True,
    ).dropna(subset=["species_name"])
    names = sorted(set(alias.species_name))
    sport = set(regs.loc[regs.scope == "zone_wide", "species_name"].dropna())
    adv = advisory.drop_duplicates("species_name").set_index("species_name")
    dim = pd.DataFrame({"species_name": names})
    dim["species_group"] = dim.species_name.map(nz.species_group)
    dim["is_sport_fish"] = dim.species_name.isin(sport)
    dim["is_taxon_group"] = dim.species_name.map(nz.is_taxon_group)
    dim["species_name_fr"] = dim.species_name.map(adv.species_name_fr.to_dict())
    dim["advisory_species_code"] = dim.species_name.map(adv.advisory_species_code.to_dict()).astype("Int64")

    # grouped regulation labels map to several species, so they are not aliases
    single = alias[~alias.species_raw.isin(nz.REGULATION_SPECIES_GROUPS)]
    single = single.assign(species_raw=single.species_raw.astype(str).str.strip())
    alias_out = single.drop_duplicates("species_raw")[["species_raw", "species_name"]]
    per_source = alias.groupby("source").species_name.nunique().to_dict()
    dq["species"] = {
        "raw_spellings": int(alias.species_raw.nunique()),
        "canonical_species": len(dim),
        "spellings_remapped": int((alias_out.species_raw != alias_out.species_name).sum()),
        "taxon_group_entries": int(dim.is_taxon_group.sum()),
        "sport_fish": int(dim.is_sport_fish.sum()),
        "group_other": int((dim.species_group == "Other").sum()),
        "canonical_by_source": per_source,
        "remapped_examples": dict(
            alias_out[alias_out.species_raw != alias_out.species_name]
            .head(12).itertuples(index=False, name=None)
        ),
    }
    return dim, alias_out.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def run(raw_dir: Path | None = None, out_dir: Path | None = None) -> dict:
    raw_dir = raw_dir or config.RAW_DIR
    out_dir = out_dir or config.PROCESSED_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    dq: dict = {}

    def save(name: str, df: pd.DataFrame) -> None:
        df.to_parquet(out_dir / f"{name}.parquet", index=False)
        log.info("%-28s %8d rows", name, len(df))

    save("fmz", build_fmz(read_arcgis_geo("fmz", raw_dir), dq))
    save("waterbody_registry", build_waterbody_registry(read_arcgis_geo("waterbody_identifier", raw_dir), dq))

    poly = read_arcgis_geo("ara_polygon", raw_dir)
    line = read_arcgis("ara_line", raw_dir)
    summary = build_ara_summary(pd.DataFrame(poly.drop(columns="geometry")), line, dq)
    ara_species = build_ara_species(summary, dq)
    save("ara_summary", summary.drop(columns="species_summary"))
    save("ara_species", ara_species)
    save("ara_polygon", build_ara_polygons(poly, dq))
    del poly, line

    stocking = build_stocking(
        read_arcgis("stocking_recent", raw_dir), read_arcgis("stocking_historical", raw_dir), dq
    )
    save("stocking", stocking)
    save("access_point", build_access_points(read_arcgis_geo("access_point", raw_dir), dq))

    sheets = pd.read_excel(raw_dir / "regulations" / "regulations.xlsx", sheet_name=None)
    regs = build_regulations(sheets, dq)
    area, sanct = build_regulation_areas(sheets, dq)
    save("regulation", regs)
    save("regulation_area_waterbody", area)
    save("sanctuary_location", sanct)

    advisory = build_advisory(pd.read_csv(raw_dir / "advisory" / "advisory.csv", low_memory=False), dq)
    save("advisory", advisory)

    dim, alias = build_species(stocking, ara_species, regs, advisory, dq)
    save("species", dim)
    save("species_alias", alias)

    (out_dir / "dq_metrics.json").write_text(json.dumps(dq, indent=2, default=str))
    return dq


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()


if __name__ == "__main__":
    main()
