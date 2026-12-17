"""Extract: pull every source to data/raw exactly as the publisher serves it.

ArcGIS layers are paged with resultOffset / resultRecordCount and each page's
raw JSON response is written to data/raw/<source>/page_00000.json.  File-based
sources (regulations workbook, advisory CSV) are resolved through the
data.ontario.ca catalogue so the pipeline keeps working when the yearly file
name changes.

Usage:
    python -m etl.extract                 # everything
    python -m etl.extract fmz advisory    # selected sources
    python -m etl.extract --force         # ignore pages already on disk
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from etl import config

log = logging.getLogger("extract")

RETRY_STATUS = {429, 500, 502, 503, 504}


class ExtractError(RuntimeError):
    pass


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = config.USER_AGENT
    return s


def get_with_retry(
    session: requests.Session,
    url: str,
    params: dict | None = None,
    *,
    expect_json: bool = True,
    max_retries: int | None = None,
    sleep=time.sleep,
) -> requests.Response:
    """GET with exponential backoff.

    Retries on network errors, 429/5xx, and on ArcGIS "soft" errors (HTTP 200
    with an {"error": ...} body), which the LIO servers return under load.
    """
    retries = config.MAX_RETRIES if max_retries is None else max_retries
    last: Exception | None = None
    for attempt in range(retries):
        try:
            r = session.get(url, params=params, timeout=config.REQUEST_TIMEOUT)
            if r.status_code in RETRY_STATUS:
                raise ExtractError(f"HTTP {r.status_code}")
            r.raise_for_status()
            if expect_json:
                body = r.json()
                if isinstance(body, dict) and "error" in body:
                    raise ExtractError(f"ArcGIS error: {body['error']}")
            return r
        except (requests.RequestException, ValueError, ExtractError) as e:
            last = e
            wait = min(2**attempt, 60)
            log.warning("attempt %d/%d failed for %s: %s", attempt + 1, retries, url, e)
            if attempt < retries - 1:
                sleep(wait)
    raise ExtractError(f"giving up on {url} after {retries} attempts: {last}")


def page_params(src: dict, offset: int) -> dict:
    """Query-string parameters for one page of an ArcGIS layer."""
    p = {
        "where": "1=1",
        "outFields": src.get("out_fields", "*"),
        "orderByFields": src["oid"],  # stable order is required for paging
        "resultOffset": offset,
        "resultRecordCount": src["page_size"],
        "returnGeometry": "true" if src.get("geometry") else "false",
        "outSR": 4326,
        "f": src.get("format", "json"),
    }
    p.update(src.get("extra", {}))
    return p


def extract_arcgis(
    name: str, src: dict, session: requests.Session, force: bool = False,
    out_root: Path | None = None, pause: float | None = None,
) -> dict:
    out = (out_root or config.RAW_DIR) / name
    out.mkdir(parents=True, exist_ok=True)
    pause = config.REQUEST_PAUSE_SECONDS if pause is None else pause
    url = src["url"] + "/query"

    expected = get_with_retry(
        session, url, {"where": "1=1", "returnCountOnly": "true", "f": "json"}
    ).json()["count"]
    log.info("%s: server reports %d records", name, expected)

    if force:
        for f in out.glob("page_*.json"):
            f.unlink()

    offset, page, got = 0, 0, 0
    while True:
        path = out / f"page_{page:05d}.json"
        if path.exists():  # resume an interrupted run
            body = json.loads(path.read_text())
        else:
            r = get_with_retry(session, url, page_params(src, offset))
            body = r.json()
            path.write_bytes(r.content)
            time.sleep(pause)
        n = len(body.get("features", []))
        got += n
        if page % 20 == 0:
            log.info("%s: page %d, %d/%d", name, page, got, expected)
        # Stop on a short/empty page; exceededTransferLimit is absent on the last page.
        if n == 0 or (n < src["page_size"] and not body.get("exceededTransferLimit")):
            break
        offset += n
        page += 1

    manifest = {
        "source": name,
        "url": src["url"],
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "expected_count": expected,
        "fetched_count": got,
        "pages": page + 1,
    }
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=2))
    if got != expected:
        raise ExtractError(f"{name}: fetched {got} records but server count is {expected}")
    log.info("%s: done, %d records in %d pages", name, got, page + 1)
    return manifest


def resolve_ckan_resource(catalogue_url: str, fmt: str, session: requests.Session) -> dict:
    """Find the current download URL for a dataset on data.ontario.ca."""
    result = get_with_retry(session, catalogue_url).json()["result"]
    matches = [r for r in result["resources"] if (r.get("format") or "").upper() == fmt]
    if not matches:
        raise ExtractError(f"no {fmt} resource in {catalogue_url}")
    return matches[0]


def extract_ckan(
    name: str, src: dict, session: requests.Session, force: bool = False,
    out_root: Path | None = None,
) -> dict:
    out = (out_root or config.RAW_DIR) / name
    out.mkdir(parents=True, exist_ok=True)
    path = out / src["filename"]
    res = resolve_ckan_resource(src["catalogue"], src["format"], session)
    if force or not path.exists():
        r = get_with_retry(session, res["url"], expect_json=False)
        path.write_bytes(r.content)
        time.sleep(config.REQUEST_PAUSE_SECONDS)
    manifest = {
        "source": name,
        "url": res["url"],
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bytes": path.stat().st_size,
        "resource_last_modified": res.get("last_modified"),
    }
    (out / "_manifest.json").write_text(json.dumps(manifest, indent=2))
    log.info("%s: saved %s (%d bytes)", name, path.name, manifest["bytes"])
    return manifest


def run(names: list[str] | None = None, force: bool = False) -> list[dict]:
    session = make_session()
    out = []
    for name in names or list(config.SOURCES):
        src = config.SOURCES[name]
        fn = extract_arcgis if src["kind"] == "arcgis" else extract_ckan
        out.append(fn(name, src, session, force=force))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("sources", nargs="*", choices=[[], *config.SOURCES], default=[])
    ap.add_argument("--force", action="store_true", help="re-download existing pages")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(args.sources or None, force=args.force)


if __name__ == "__main__":
    main()
