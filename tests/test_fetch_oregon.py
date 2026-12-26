"""The Oregon downloader, run against a fake site. No network."""
import hashlib
import io
import json
import zipfile
from datetime import date

import httpx
import pytest

from pipeline import fetch_completed, fetch_oregon as fo
from pipeline.fetch_texas import FetchError

TODAY = date(2021, 6, 1)
ARCHIVE = ["210415|2|Jackson|15274|E>C15274_BT.pdf", "200109|1|Lane+Linn|C15185|D>C15185%20BT.pdf", "210722|1|Lane|15290|"]
CURRENT = ["210520|3|Jackson|15282|N>C15282_BT.pdf"]


def listing(rows, total=None, text=None):
    body = "\n".join(rows)
    sha = hashlib.sha256((text or body).encode()).hexdigest()
    return f"TOTAL {total or len(rows)} READ {len(rows)} SHA {sha}\nBEGIN\n{body}\nEND\n"


def zipped():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("a.txt", "x")
    return out.getvalue()


class FakeSite:
    def __init__(self, robots="User-agent: *\nDisallow: /_vti_bin"):
        self.robots, self.files, self.asked = robots, {}, []
        for row in ARCHIVE + CURRENT:
            link = row.split("|")[-1]
            if link:
                self.files[link.split("/")[-1][2:].replace("%20", " ")] = b"%PDF-1.4 " + link.encode()
        self.files["2021 BID DATA PROGRAM.zip"] = zipped()

    def __call__(self, request):
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=self.robots)
        name = path.rsplit("/", 1)[1]
        self.asked.append(name)
        if name not in self.files:
            return httpx.Response(404)
        tag = f'"{hashlib.md5(self.files[name]).hexdigest()}"'
        if request.headers.get("if-none-match") == tag:
            return httpx.Response(304)
        return httpx.Response(200, content=self.files[name], headers={"etag": tag})


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(fetch_completed.time, "sleep", lambda s: None)


@pytest.fixture
def raw(tmp_path):
    (tmp_path / "oregon/lists").mkdir(parents=True)
    (tmp_path / "oregon/lists/archive-2021-06-01.txt").write_text(listing(ARCHIVE))
    (tmp_path / "oregon/lists/current-2021-06-01.txt").write_text(listing(CURRENT))
    return tmp_path


def run(site, raw):
    with httpx.Client(base_url=fo.BASE, transport=httpx.MockTransport(site)) as client:
        return fo.fetch(client, raw, TODAY)


def test_list_is_read_with_full_addresses_and_plain_contract_numbers(raw):
    rows = fo.listed(raw)
    assert rows["15185"] == dict(opened="2020-01-09", call="1", counties=["Lane", "Linn"], contract="15185", page="archive",
                                 links=["/odot/Business/Procurement/DocsConstr/C15185%20BT.pdf"])
    assert rows["15290"]["links"] == []
    assert rows["15282"]["page"] == "current"


@pytest.mark.parametrize("text", [listing(ARCHIVE, total=9), listing(ARCHIVE, text="something else"), "half a list"])
def test_a_damaged_or_partial_list_stops_the_run(text):
    with pytest.raises(FetchError):
        fo.read_list(text)


def test_a_contract_on_both_lists_must_agree(raw):
    (raw / "oregon/lists/current-2021-06-01.txt").write_text(listing([ARCHIVE[0]]))
    assert len(fo.listed(raw)) == 3
    (raw / "oregon/lists/current-2021-06-01.txt").write_text(listing([ARCHIVE[0].replace("210415", "210416")]))
    with pytest.raises(FetchError, match="listed twice"):
        fo.listed(raw)


def test_files_are_named_by_the_listed_contract_and_recorded(raw):
    results = run(FakeSite(), raw)
    assert set(results.values()) == {"new"} and len(results) == 4
    names = [json.loads(x)["file"] for x in (raw / "manifest.jsonl").read_text().splitlines()]
    assert names == ["oregon/lists/archive-2021-06-01.txt", "oregon/lists/current-2021-06-01.txt",
                     "oregon/tabulations/15282.pdf", "oregon/tabulations/15274.pdf", "oregon/tabulations/15185.pdf",
                     "oregon/spreadsheets/2021.zip"]
    for e in fo.entries(raw):
        assert hashlib.sha256((raw / e["file"]).read_bytes()).hexdigest() == e["sha256"]


def test_second_run_downloads_nothing_and_a_replaced_file_is_kept_beside_the_old_one(raw):
    site = FakeSite()
    run(site, raw)
    assert set(run(site, raw).values()) == {"unchanged"}
    before = (raw / "oregon/tabulations/15274.pdf").read_bytes()
    site.files["C15274_BT.pdf"] = b"%PDF-1.4 corrected"
    assert run(site, raw)["oregon/tabulations/15274.pdf"] == "new version"
    assert (raw / "oregon/tabulations/15274.pdf").read_bytes() == before
    assert (raw / "oregon/tabulations/15274__2021-06-01.pdf").read_bytes() == b"%PDF-1.4 corrected"
    assert set(run(site, raw).values()) == {"unchanged"}


def test_dead_links_and_wrong_files_are_reported_not_saved(raw):
    site = FakeSite()
    del site.files["C15274_BT.pdf"]
    site.files["C15282_BT.pdf"] = b"<html>sorry</html>"
    results = run(site, raw)
    assert results["oregon/tabulations/15274.pdf"] == "not found"
    assert results["oregon/tabulations/15282.pdf"] == "not the right kind of file"
    assert not (raw / "oregon/tabulations/15274.pdf").exists() and not (raw / "oregon/tabulations/15282.pdf").exists()
    assert len((raw / "oregon/not_found.jsonl").read_text().splitlines()) == 2


def test_robots_and_other_folders_are_respected(raw):
    site = FakeSite("User-agent: *\nDisallow: /odot/Business/Procurement/DocsConstr/")
    with pytest.raises(FetchError, match="not allowed"):
        run(site, raw)
    assert site.asked == []
    (raw / "oregon/lists/current-2021-06-01.txt").write_text(listing(["210520|3|Jackson|15282|https://example.com/a.pdf"]))
    with pytest.raises(FetchError):
        run(FakeSite(), raw)


def test_a_list_changed_after_it_was_saved_stops_the_run(raw):
    run(FakeSite(), raw)
    (raw / "oregon/lists/current-2021-06-01.txt").write_text(listing(["210520|4|Jackson|15282|N>C15282_BT.pdf"]))
    with pytest.raises(FetchError, match="changed since"):
        run(FakeSite(), raw)
