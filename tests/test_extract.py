"""Extract tests with a fake HTTP session (no network)."""
import json

import pytest
import requests

from etl import extract


class FakeResponse:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status
        self.content = json.dumps(body).encode()

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeLayer:
    """Serves `total` features in pages, optionally failing the first N page requests."""

    def __init__(self, total, fail_first=0, soft_error=False):
        self.total, self.fail_first, self.soft_error = total, fail_first, soft_error
        self.page_calls = []
        self.headers = {}

    def get(self, url, params=None, timeout=None):
        params = params or {}
        if params.get("returnCountOnly"):
            return FakeResponse({"count": self.total})
        if self.fail_first > 0:
            self.fail_first -= 1
            if self.soft_error:
                return FakeResponse({"error": {"code": 500, "message": "busy"}})
            return FakeResponse({}, status=503)
        offset, size = params["resultOffset"], params["resultRecordCount"]
        self.page_calls.append(offset)
        ids = range(offset, min(offset + size, self.total))
        body = {"features": [{"attributes": {"OBJECTID": i}} for i in ids]}
        if offset + size < self.total:
            body["exceededTransferLimit"] = True
        return FakeResponse(body)


SRC = {"kind": "arcgis", "url": "https://example.test/FeatureServer/0", "oid": "OBJECTID",
       "page_size": 10, "geometry": False}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(extract.time, "sleep", lambda s: None)


def test_page_params_request_stable_ordered_pages():
    p = extract.page_params({**SRC, "extra": {"maxAllowableOffset": 0.001}}, offset=20)
    assert p["resultOffset"] == 20 and p["resultRecordCount"] == 10
    assert p["orderByFields"] == "OBJECTID"          # paging without an order can repeat/skip rows
    assert p["returnGeometry"] == "false" and p["f"] == "json"
    assert p["maxAllowableOffset"] == 0.001
    assert extract.page_params({**SRC, "geometry": True, "format": "geojson"}, 0)["f"] == "geojson"


@pytest.mark.parametrize("total, pages", [(25, 3), (30, 4), (7, 1), (0, 1)])
def test_pagination_fetches_every_record(tmp_path, total, pages):
    layer = FakeLayer(total)
    manifest = extract.extract_arcgis("demo", SRC, layer, out_root=tmp_path, pause=0)
    assert manifest["fetched_count"] == manifest["expected_count"] == total
    assert manifest["pages"] == pages
    saved = sorted((tmp_path / "demo").glob("page_*.json"))
    assert len(saved) == pages
    ids = [f["attributes"]["OBJECTID"] for p in saved for f in json.loads(p.read_text())["features"]]
    assert ids == list(range(total))                 # nothing skipped, nothing repeated


def test_resume_does_not_refetch_saved_pages(tmp_path):
    extract.extract_arcgis("demo", SRC, FakeLayer(25), out_root=tmp_path, pause=0)
    again = FakeLayer(25)
    extract.extract_arcgis("demo", SRC, again, out_root=tmp_path, pause=0)
    assert again.page_calls == []
    forced = FakeLayer(25)
    extract.extract_arcgis("demo", SRC, forced, out_root=tmp_path, pause=0, force=True)
    assert forced.page_calls == [0, 10, 20]


@pytest.mark.parametrize("soft_error", [False, True])
def test_retries_on_503_and_arcgis_soft_errors(tmp_path, soft_error):
    layer = FakeLayer(15, fail_first=2, soft_error=soft_error)
    manifest = extract.extract_arcgis("demo", SRC, layer, out_root=tmp_path, pause=0)
    assert manifest["fetched_count"] == 15


def test_gives_up_after_max_retries():
    layer = FakeLayer(15, fail_first=99)
    waits = []
    with pytest.raises(extract.ExtractError, match="giving up"):
        extract.get_with_retry(layer, "https://example.test/q", {"resultOffset": 0},
                               max_retries=4, sleep=waits.append)
    assert waits == [1, 2, 4]                        # exponential backoff between attempts


def test_count_mismatch_is_an_error(tmp_path):
    class Short(FakeLayer):
        def get(self, url, params=None, timeout=None):
            if (params or {}).get("returnCountOnly"):
                return FakeResponse({"count": self.total + 5})
            return super().get(url, params, timeout)

    with pytest.raises(extract.ExtractError, match="fetched 25 records but server count is 30"):
        extract.extract_arcgis("demo", SRC, Short(25), out_root=tmp_path, pause=0)


def test_ckan_resolver_picks_the_requested_format():
    class Catalogue:
        headers = {}

        def get(self, url, params=None, timeout=None):
            return FakeResponse({"result": {"resources": [
                {"format": "DOCX", "url": "https://example.test/dict.docx"},
                {"format": "xlsx", "url": "https://example.test/regs_2027.xlsx"},
            ]}})

    res = extract.resolve_ckan_resource("https://example.test/pkg", "XLSX", Catalogue())
    assert res["url"].endswith("regs_2027.xlsx")
    with pytest.raises(extract.ExtractError):
        extract.resolve_ckan_resource("https://example.test/pkg", "CSV", Catalogue())
