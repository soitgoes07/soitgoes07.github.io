"""The Washington downloader, run against a fake site. No network."""
import hashlib
import json
from datetime import date

import httpx
import pytest

from pipeline import fetch_completed, fetch_washington as fw
from pipeline.fetch_texas import FetchError

TODAY = date(2026, 12, 26)
JUNE = """<h3>2025</h3><ul><li><a href="/sites/default/files/2025-06/Contracts%20-%20tab%2025A001.pdf">Contract XE3601 &#8211; 25A001</a></li></ul>
<h3>2016</h3><a class="x" href="https://wsdot.wa.gov/sites/default/files/2021-10/8967.pdf"><span>Contract 008967</span></a>
<h3>2015</h3><a href="/sites/default/files/2021-10/8800.pdf">Contract 008800</a>"""
DECEMBER = """<h2>2020</h2><a href="/sites/default/files/2021-10/9500.pdf">Contract 9500</a>
<p><strong>2019</strong></p><a href="/sites/default/files/2021-10/9400.pdf">Contract 9400</a><p><strong>Note</strong></p>
<a href="https://example.com/other.pdf">Elsewhere</a><a href="/sites/default/files/2021-10/9400.docx">Not a PDF</a>"""
HISTORY = '<a href="/sites/default/files/2025-06/BidHistory2025.pdf">2025 bid history</a>'


class FakeSite:
    def __init__(self, robots="User-agent: *\nDisallow: /admin"):
        self.robots, self.asked, self.files = robots, [], {}
        for page, address in fw.PAGES.items():
            self.files[address] = (HISTORY if page == "history" else DECEMBER if page == "december" else JUNE if page == "june" else
                                   f'<h3>2026</h3><a href="/sites/default/files/2026-01/{page}.pdf">Contract</a>').encode()
        for name in ("2025-06/Contracts - tab 25A001", "2021-10/8967", "2021-10/8800", "2021-10/9500", "2021-10/9400", "2025-06/BidHistory2025"):
            self.files[f"{fw.FILES}{name}.pdf"] = b"%PDF-1.4 " + name.encode()
        for m in fw.MONTHS:
            if m not in ("june", "december"):
                self.files[f"{fw.FILES}2026-01/{m}.pdf"] = b"%PDF-1.4 " + m.encode()

    def __call__(self, request):
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text=self.robots)
        self.asked.append(path)
        if path not in self.files:
            return httpx.Response(404)
        tag = f'"{hashlib.md5(self.files[path]).hexdigest()}"'
        if request.headers.get("if-none-match") == tag:
            return httpx.Response(304)
        return httpx.Response(200, content=self.files[path], headers={"etag": tag})


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(fetch_completed.time, "sleep", lambda s: None)


def run(site, raw, today=TODAY):
    with httpx.Client(base_url=fw.BASE, transport=httpx.MockTransport(site)) as client:
        rules = fw.rules_for(client)
        fw.fetch_lists(client, rules, raw, today)
        return fw.fetch(client, rules, raw, today)


def test_years_come_from_headings_and_from_bold_paragraphs():
    assert [(r["year"], r["title"]) for r in fw.read_page(JUNE)] == [(2025, "Contract XE3601 – 25A001"), (2016, "Contract 008967"), (2015, "Contract 008800")]
    assert [r["year"] for r in fw.read_page(DECEMBER)] == [2020, 2019, 2019]


def test_everything_from_2016_on_is_saved_under_its_own_name_and_recorded(tmp_path):
    results = run(FakeSite(), tmp_path)
    assert set(results.values()) == {"new"} and len(results) == 1 + 10 + 4
    names = list(results)
    assert names[0] == "washington/history/2025-06/BidHistory2025.pdf" and "washington/tabulations/2025-06/Contracts - tab 25A001.pdf" in names
    assert not any("8800" in n for n in names)                      # 2015
    assert names.index("washington/tabulations/2021-10/9500.pdf") < names.index("washington/tabulations/2021-10/8967.pdf")
    assert [r["link"] for r in fw.listed(tmp_path)[2]] == ["https://example.com/other.pdf"]
    for e in fw.entries(tmp_path):
        assert hashlib.sha256((tmp_path / e["file"]).read_bytes()).hexdigest() == e["sha256"]


def test_a_second_run_downloads_nothing_and_a_replaced_file_is_kept_beside_the_old_one(tmp_path):
    site = FakeSite()
    run(site, tmp_path)
    lists = len([p for p in site.asked if p in fw.PAGES.values()])
    assert set(run(site, tmp_path).values()) == {"unchanged"}
    assert len([p for p in site.asked if p in fw.PAGES.values()]) == lists == 13
    site.files[f"{fw.FILES}2021-10/8967.pdf"] = b"%PDF-1.4 corrected"
    results = run(site, tmp_path)
    assert results["washington/tabulations/2021-10/8967.pdf"] == "new version"
    folder = tmp_path / "washington/tabulations/2021-10"
    assert (folder / "8967.pdf").read_bytes() == b"%PDF-1.4 2021-10/8967"
    assert (folder / "8967__2026-12-26.pdf").read_bytes() == b"%PDF-1.4 corrected"


def test_a_dead_link_or_a_web_page_in_place_of_a_pdf_is_reported_not_saved(tmp_path):
    site = FakeSite()
    del site.files[f"{fw.FILES}2021-10/9400.pdf"]
    site.files[f"{fw.FILES}2021-10/9500.pdf"] = b"<html>sorry"
    results = run(site, tmp_path)
    assert results["washington/tabulations/2021-10/9400.pdf"] == "not found"
    assert results["washington/tabulations/2021-10/9500.pdf"] == "not the right kind of file"
    logged = [json.loads(x)["file"] for x in (tmp_path / "washington/not_found.jsonl").read_text().splitlines()]
    assert len(logged) == 2 and not any((tmp_path / f).exists() for f in logged)


def test_robots_rules_and_a_changed_page_layout_stop_the_run(tmp_path):
    with pytest.raises(FetchError, match="not allowed"):
        run(FakeSite("User-agent: *\nDisallow: /sites/"), tmp_path / "a")
    site = FakeSite()
    site.files[fw.PAGES["june"]] = b"<p>Moved</p>"
    with pytest.raises(FetchError, match="layout may have changed"):
        run(site, tmp_path / "b")


def test_a_saved_list_that_was_edited_stops_the_run(tmp_path):
    run(FakeSite(), tmp_path)
    (tmp_path / f"washington/lists/june-{TODAY}.html").write_text(JUNE + "x")
    with pytest.raises(FetchError, match="changed since it was saved"):
        run(FakeSite(), tmp_path)
