"""Shared configuration: paths, database URL and the source catalogue."""
from __future__ import annotations

import os
from pathlib import Path

try:  # optional: load .env when python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = Path(os.getenv("RAW_DIR", ROOT / "data" / "raw"))
PROCESSED_DIR = Path(os.getenv("PROCESSED_DIR", ROOT / "data" / "processed"))
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", ROOT / "exports"))
SQL_DIR = ROOT / "sql"
DOCS_DIR = ROOT / "docs"

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg2://fish:fish@localhost:5432/fishfinder"
)

# Politeness settings for the public Ontario servers.
REQUEST_PAUSE_SECONDS = float(os.getenv("REQUEST_PAUSE_SECONDS", "0.5"))
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "5"))
REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "120"))
USER_AGENT = "ontario-fish-finder/1.0 (independent open-data portfolio project)"

# Spatial matching threshold (metres) for sources with no waterbody ID.
MATCH_RADIUS_M = int(os.getenv("MATCH_RADIUS_M", "500"))

_AGOL = "https://services1.arcgis.com/TJH5KDher0W13Kgo/arcgis/rest/services"
_LIO = "https://ws.lioservices.lrc.gov.on.ca/arcgis2/rest/services/LIO_OPEN_DATA"
_CKAN = "https://data.ontario.ca/api/3/action/package_show"

# kind = "arcgis": paginated layer query.  Layers with geometry are requested as
# GeoJSON (always WGS84); attribute-only layers as Esri JSON.  kind = "ckan": resolve the current
# download URL from the data.ontario.ca catalogue (file names change each year).
SOURCES: dict[str, dict] = {
    "stocking_recent": {
        "kind": "arcgis",
        "url": f"{_AGOL}/FishStockingDataForRecreationalPurposes/FeatureServer/0",
        "oid": "ObjectId",
        "page_size": 1000,
        "geometry": False,  # latitude/longitude are attributes
    },
    "stocking_historical": {
        "kind": "arcgis",
        "url": f"{_AGOL}/Historical_Fish_Stocking_Data/FeatureServer/0",
        "oid": "ObjectId",
        "page_size": 1000,
        "geometry": False,
    },
    "ara_polygon": {
        "kind": "arcgis",
        "url": f"{_LIO}/LIO_Open07/MapServer/2",
        "oid": "OBJECTID",
        "page_size": 1000,
        "geometry": True,
        "format": "geojson",
        # ~20 m generalisation keeps 135k lake polygons to a sane download size
        "extra": {"maxAllowableOffset": 0.0002, "geometryPrecision": 5},
    },
    "ara_line": {
        "kind": "arcgis",
        "url": f"{_LIO}/LIO_Open07/MapServer/1",
        "oid": "OBJECTID",
        "page_size": 2000,
        "geometry": False,  # used for species presence only
        "out_fields": (
            "OBJECTID,OGF_ID,ARA_IDENT,ARA_SUMMARY_ID,WATERBODY_LID,"
            "OFFICIAL_WATERBODY_NAME,CORPORATE_WATERBODY_NAME,WATERBODY_TYPE,"
            "FISHERIES_MANAGEMENT_ZONE_ID,FISH_SPECIES_SUMMARY,THERMAL_REGIME"
        ),
    },
    "access_point": {
        "kind": "arcgis",
        "url": f"{_LIO}/LIO_Open07/MapServer/15",
        "oid": "OBJECTID",
        "page_size": 2000,
        "geometry": True,
        "format": "geojson",
    },
    "fmz": {
        "kind": "arcgis",
        "url": f"{_LIO}/LIO_Open07/MapServer/14",
        "oid": "OBJECTID",
        "page_size": 5,
        "geometry": True,
        "format": "geojson",
        # zones are province-scale; ~100 m generalisation is plenty
        "extra": {"maxAllowableOffset": 0.001, "geometryPrecision": 4},
    },
    "waterbody_identifier": {
        "kind": "arcgis",
        "url": f"{_LIO}/LIO_Open08/MapServer/17",
        "oid": "OBJECTID",
        "page_size": 1000,
        "geometry": True,
        "format": "geojson",
        "extra": {"maxAllowableOffset": 0.0002, "geometryPrecision": 5},
    },
    "regulations": {
        "kind": "ckan",
        "catalogue": f"{_CKAN}?id=recreational-fishing-regulations-data",
        "format": "XLSX",
        "filename": "regulations.xlsx",
    },
    "advisory": {
        "kind": "ckan",
        "catalogue": f"{_CKAN}?id=guide-to-eating-ontario-fish-advisory-database",
        "format": "CSV",
        "filename": "advisory.csv",
    },
}
