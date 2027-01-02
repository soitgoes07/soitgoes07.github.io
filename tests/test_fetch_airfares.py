"""The airfare downloader, run against fake sites. No network."""
import json

import httpx
import pytest

from pipeline import fetch_airfares as fa
from pipeline import fetch_texas as ft


class FakeSites:
    def __init__(self, ids, reported=None, updates=None, workbook=b"PK\x03\x04", fred=None, pdf=b"%PDF"):
        self.ids, self.reported = ids, len(ids) if reported is None else reported
        self.updates, self.workbook, self.fred, self.pdf = list(updates or []), workbook, fred, pdf
        self.asked = []

    def __call__(self, request):
        p, path = request.url.params, request.url.path
        self.asked.append(request.url.host)
        if request.url.host == "www.eia.gov":
            return httpx.Response(200, content=self.pdf if path.endswith(".pdf") else self.workbook)
        if path.startswith("/series/"):
            return httpx.Response(200, text="<html></html>")
        if path == "/graph/fredgraph.csv":
            return httpx.Response(200, text=self.fred or f"observation_date,{p['id']}\n2026-01-01,1\n")
        if "/api/views/" in path:
            return httpx.Response(200, json={"rowsUpdatedAt": self.updates.pop(0) if self.updates else 1,
                                             "columns": [{"fieldName": "fare"}]})
        if path.endswith(".json"):
            return httpx.Response(200, json=[{"n": str(self.reported)}])
        assert p["$order"] == ":id" and p["$select"] == ":*,*"
        start = int(p["$offset"])
        return httpx.Response(200, text='":id","fare"\n' + "".join(
            f'"{i}","1"\n' for i in self.ids[start:start + int(p["$limit"])]))


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(ft.time, "sleep", lambda s: None)
    monkeypatch.setattr(fa, "PAGE_SIZE", 2)


def run(sites, raw):
    with httpx.Client(transport=httpx.MockTransport(sites)) as client:
        return fa.fetch_all(client, raw)


@pytest.mark.parametrize("n", [3, 4])       # 4 rows: the last page is exactly full
def test_saves_every_file_with_a_manifest_line(tmp_path, n):
    sites = FakeSites([f"r{i}" for i in range(n)])
    final = run(sites, tmp_path)
    manifest = [json.loads(x) for x in (tmp_path / "manifest.jsonl").read_text().splitlines()]
    assert sum(e.get("rows", 0) for e in manifest) == n
    assert {(tmp_path / e["file"]) for e in manifest} == set(final.iterdir())
    assert len({e["file"] for e in manifest}) == len(manifest)
    assert set(sites.asked) == {"data.transportation.gov", "fred.stlouisfed.org", "www.eia.gov"}      # approved hosts only


@pytest.mark.parametrize("sites", [
    FakeSites(["a", "b", "c"], reported=4), FakeSites(["a", "b", "a"]), FakeSites(["a"], updates=[1, 2]),
    FakeSites(["a"], workbook=b"<html>"), FakeSites(["a"], fred="<html>"), FakeSites(["a"], pdf=b"<html>")],
    ids=["missing row", "repeated row", "table changed", "not a workbook", "not a series", "not a PDF"])
def test_a_failed_check_saves_nothing_final(tmp_path, sites):
    with pytest.raises(ft.FetchError, match="checks failed"):
        run(sites, tmp_path)
    assert not (tmp_path / "manifest.jsonl").exists()


def test_a_second_run_adds_only_what_is_missing_and_overwrites_nothing(tmp_path):
    final = run(FakeSites(["a"]), tmp_path)
    (final / "dec26.pdf").unlink()
    before = {p.name: p.read_bytes() for p in final.iterdir()}
    sites = FakeSites(["b"])
    run(sites, tmp_path)
    assert sites.asked == ["www.eia.gov"]
    assert {p.name: p.read_bytes() for p in final.iterdir()} == before | {"dec26.pdf": b"%PDF"}


def test_only_the_december_outlook_is_asked_for():
    assert [u for u in fa.SINGLE.values() if "eia.gov" in u] == [
        "https://www.eia.gov/outlooks/steo/archives/dec26_base.xlsx", "https://www.eia.gov/outlooks/steo/archives/dec26.pdf"]
