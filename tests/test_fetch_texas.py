"""The Texas downloader, run against a fake feed. No network."""
import json

import httpx
import pytest

from pipeline import fetch_texas as ft


class FakeFeed:
    def __init__(self, ids, reported=None, updates=None, failures=0):
        self.ids = ids
        self.reported = len(ids) if reported is None else reported
        self.updates = list(updates or [])      # last-updated times, one per metadata request
        self.failures = failures                # 503s to send before answering pages
        self.page_requests = 0

    def __call__(self, request):
        p = request.url.params
        if "/api/views/" in request.url.path:
            updated = self.updates.pop(0) if self.updates else 1
            return httpx.Response(200, json={"rowsUpdatedAt": updated,
                                             "columns": [{"fieldName": "name"}]})
        if request.url.path.endswith(".json"):
            return httpx.Response(200, json=[{"n": str(self.reported)}])
        self.page_requests += 1
        if self.failures:
            self.failures -= 1
            return httpx.Response(503)
        assert p["$order"] == ":id" and p["$select"] == ":*,*"
        start = int(p["$offset"])
        rows = self.ids[start:start + int(p["$limit"])]
        return httpx.Response(200, text='":id","name"\n' + "".join(f'"{i}","a\nb"\n' for i in rows))


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(ft.time, "sleep", lambda s: None)
    monkeypatch.setattr(ft, "PAGE_SIZE", 2)


def run(feed, raw):
    with httpx.Client(base_url=ft.BASE, transport=httpx.MockTransport(feed)) as client:
        return ft.backfill(client, raw)


@pytest.mark.parametrize("n", [3, 4])       # 4 rows: the last page is exactly full
def test_saves_every_row_and_a_manifest(tmp_path, n):
    final = run(FakeFeed([f"r{i}" for i in range(n)]), tmp_path)
    manifest = [json.loads(line) for line in (tmp_path / "manifest.jsonl").read_text().splitlines()]
    assert sum(e.get("rows", 0) for e in manifest) == n
    assert all((tmp_path / e["file"]).stat().st_size == e["bytes"] for e in manifest)
    assert final.exists() and not list((tmp_path / "texas").glob("*.partial"))


@pytest.mark.parametrize("feed", [FakeFeed(["a", "b", "c"], reported=4), FakeFeed(["a", "b", "a"])],
                         ids=["missing row", "repeated row"])
def test_failed_check_saves_nothing_final(tmp_path, feed):
    with pytest.raises(ft.FetchError, match="checks failed"):
        run(feed, tmp_path)
    assert not (tmp_path / "manifest.jsonl").exists()


def test_starts_over_if_the_feed_changes(tmp_path):
    feed = FakeFeed(["a", "b", "c"], updates=[1, 2, 2, 2])
    run(feed, tmp_path)
    assert feed.page_requests == 4          # two pages, downloaded twice


def test_retries_then_stops_after_three_failures(tmp_path):
    run(FakeFeed(["a"], failures=2), tmp_path / "ok")
    with pytest.raises(ft.FetchError, match="stopped after 3"):
        run(FakeFeed(["a"], failures=3), tmp_path / "bad")


def test_never_overwrites_an_earlier_backfill(tmp_path):
    run(FakeFeed(["a"]), tmp_path)
    with pytest.raises(ft.FetchError, match="already exists"):
        run(FakeFeed(["a"]), tmp_path)
