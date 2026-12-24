"""The completed-project downloader, run against a fake site. No network."""
import io
import json
import zipfile
from datetime import date

import httpx
import pytest

from pipeline import fetch_completed as fc
from pipeline.fetch_texas import FetchError

TODAY = date(2018, 3, 2)        # three files are due: Mar 2017, Sep 2017 and, just now, nothing newer
FIRST, SECOND = (f"sunset-completed-projects-{x}.xlsx" for x in ("030117", "090117"))


def workbook(text):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("a.txt", text)
    return out.getvalue()


class FakeSite:
    def __init__(self, files, robots="User-agent: *\nDisallow: /private/", busy=0):
        self.files, self.robots, self.busy, self.asked = files, robots, busy, []

    def __call__(self, request):
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=self.robots)
        name = path.rsplit("/", 1)[1]
        self.asked.append(name)
        if self.busy:
            self.busy -= 1
            return httpx.Response(503)
        if name not in self.files:
            return httpx.Response(404)
        tag = f'"{hash(self.files[name])}"'
        if request.headers.get("if-none-match") == tag:
            return httpx.Response(304)
        return httpx.Response(200, content=self.files[name], headers={"etag": tag})


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(fc.time, "sleep", lambda s: None)


def run(site, raw, today=TODAY):
    with httpx.Client(base_url=fc.BASE, transport=httpx.MockTransport(site)) as client:
        return fc.fetch(client, raw, today)


def test_names_only_files_whose_period_has_ended():
    assert fc.names(TODAY) == [FIRST, SECOND]
    assert len(fc.names(date(2026, 12, 23))) == 19
    assert fc.names(date(2027, 3, 1))[-1].endswith("090126.xlsx")


def test_saves_new_files_then_skips_unchanged_ones(tmp_path):
    site = FakeSite({FIRST: workbook("a"), SECOND: workbook("b")})
    assert set(run(site, tmp_path).values()) == {"new"}
    assert set(run(site, tmp_path).values()) == {"unchanged"}
    assert len((tmp_path / "manifest.jsonl").read_text().splitlines()) == 2


def test_a_replaced_file_is_saved_beside_the_old_one(tmp_path):
    site = FakeSite({FIRST: workbook("a"), SECOND: workbook("b")})
    run(site, tmp_path)
    site.files[SECOND] = workbook("corrected")
    assert run(site, tmp_path)[SECOND] == "new version"
    folder = tmp_path / "txdot_completed"
    assert (folder / SECOND).read_bytes() == workbook("b")
    assert (folder / f"{SECOND[:-5]}__2018-03-02.xlsx").read_bytes() == workbook("corrected")
    assert run(site, tmp_path)[SECOND] == "unchanged"


def test_the_newest_file_may_be_late_but_an_older_one_may_not(tmp_path):
    assert run(FakeSite({FIRST: workbook("a")}), tmp_path / "late")[SECOND] == "not published yet"
    with pytest.raises(FetchError, match="gone"):
        run(FakeSite({SECOND: workbook("b")}), tmp_path / "gone")


def test_stops_on_robots_errors_and_pages_that_are_not_excel(tmp_path):
    with pytest.raises(FetchError, match="robots"):
        run(FakeSite({}, robots="User-agent: *\nDisallow: /content/"), tmp_path)
    with pytest.raises(FetchError, match="stopped after 3"):
        run(FakeSite({FIRST: workbook("a")}, busy=3), tmp_path)
    with pytest.raises(FetchError, match="isn't an Excel file"):
        run(FakeSite({FIRST: b"<html>sorry</html>"}), tmp_path)
    assert not (tmp_path / "manifest.jsonl").exists()


def test_matches_the_real_manifest():
    if not (fc.RAW / "manifest.jsonl").exists():
        pytest.skip("the downloads are only on the owner's computer")
    entries = fc.saved(fc.RAW)
    latest = max(date.fromisoformat(e["downloaded_at"][:10]) for e in entries.values())
    missing = set(fc.names(latest)) - {url.rsplit("/", 1)[1] for url in entries}
    assert missing <= {fc.names(latest)[-1]}            # only the newest may not be published yet
