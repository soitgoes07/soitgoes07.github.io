"""Finding and downloading Tennessee's letting PDFs, against a made-up site. Nothing here goes online."""
from datetime import date
from urllib.robotparser import RobotFileParser

import httpx
import pytest

from pipeline import fetch_completed
from pipeline import fetch_tennessee as ft
from pipeline import preserve_tennessee as keep
from pipeline import save_tennessee as saved

UP = "/wp-content/uploads/tdot-docs/a/"
TODAY = date(2021, 12, 26)
PDFS = {f"{UP}20210205-summaryofbids.pdf": b"%PDF-1 s", f"{UP}20210205-apparentlowbids.pdf": b"%PDF-1 a", f"{UP}20210205-contractawards.pdf": b"%PDF-1 c"}


def link(address, label):
    return f'<li><a class="x" href="{address}"><span>{label}</span></a></li>'


GOOD = (link(f"{UP}20210205-summaryofbids.pdf", "Summary of Bids") + link(f"{ft.BASE}{UP}20210205-apparentlowbids.pdf", "Apparent Bid Results&nbsp;")
        + link(f"{UP}20210205-contractawards.pdf", "Contract Awards for Postponed Contract") + link(f"{UP}20210205-quantities.pdf", "Quantities"))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(fetch_completed.time, "sleep", lambda s: None)


def rules(text="User-agent: *\nDisallow: /wp-admin/"):
    r = RobotFileParser()
    r.parse(text.splitlines())
    return r


def site(pdfs=PDFS, page=GOOD, asked=None, etag=None):
    def answer(request):
        path = request.url.path
        if asked is not None:
            asked.append((path, dict(request.headers)))
        if path == ft.PAGE.format(2021):
            return httpx.Response(200, text=page)
        if etag and request.headers.get("if-none-match") == etag:
            return httpx.Response(304)
        return httpx.Response(200, content=pdfs[path], headers={"etag": etag} if etag else {}) if path in pdfs else httpx.Response(404)
    return httpx.Client(base_url=ft.BASE, transport=httpx.MockTransport(answer))


def run(tmp_path, client):
    ft.fetch_pages(client, rules(), tmp_path, TODAY)
    return ft.fetch(client, rules(), tmp_path)


def test_the_three_documents_are_found_by_label_and_name():
    found, odd = ft.read_page(GOOD)
    assert [(d, k) for d, k, *_ in found] == [("2021-02-05", k) for k in ("summary_of_bids", "apparent_bid_results", "contract_awards")]
    assert odd == [] and all(a.startswith(ft.BASE) for _, _, a, _ in found)


@pytest.mark.parametrize("address, label", [
    (f"{UP}20210205-contractawards.pdf", "Summary of Bids"), (f"{UP}20210205-contractawards-rev.pdf", "Contract Awards"),
    (f"{UP}20210205-contractawards.pdf", "Notice"), ("https://example.com/wp-content/uploads/20210205-contractawards.pdf", "Contract Awards"),
    ("/elsewhere/20210205-contractawards.pdf", "Contract Awards"), (f"{UP}20211345-contractawards.pdf", "Contract Awards")])
def test_a_link_that_doesnt_add_up_is_reported_not_used(address, label):
    found, odd = ft.read_page(link(address, label))
    assert found == [] and len(odd) == 1


def test_an_odd_name_is_used_only_with_the_right_label():
    odd_name = f"{UP}10152024-apparentbidresults.pdf"
    assert ft.read_page(link(odd_name, "Apparent Bids Results"))[0][0][:2] == ("2024-10-15", "apparent_bid_results")
    assert ft.read_page(link(odd_name, "Contract Awards"))[0] == []


def test_two_different_files_for_one_document_are_reported():
    found, odd = ft.read_page(GOOD + link("/wp-content/uploads/b/20210205-contractawards.pdf", "Contract Awards"))
    assert len(found) == 3 and len(odd) == 1 and odd[0].startswith("second contract_awards")


def test_files_are_saved_byte_for_byte_and_not_twice(tmp_path):
    assert set(run(tmp_path, site()).values()) == {"new"}
    assert (tmp_path / "tennessee/2021/2021-02-05/contract_awards.pdf").read_bytes() == b"%PDF-1 c"
    assert not saved.entries(tmp_path)[0]["saved_by_hand"] and len(keep.files(tmp_path)) == 4
    assert set(run(tmp_path, site()).values()) == {"already here"} and len(saved.entries(tmp_path)) == 3


def test_an_unchanged_file_isnt_sent_again(tmp_path):
    run(tmp_path, site(etag='"1"'))
    asked = []
    assert set(run(tmp_path, site(etag='"1"', asked=asked)).values()) == {"already here"}
    assert all(h.get("if-none-match") == '"1"' for p, h in asked if p.endswith(".pdf"))


def test_a_changed_file_is_kept_beside_the_old_one_and_used(tmp_path):
    run(tmp_path, site())
    result = run(tmp_path, site(PDFS | {f"{UP}20210205-contractawards.pdf": b"%PDF-1 new"}))
    assert result["2021-02-05", "contract_awards"] == "new version"
    assert (tmp_path / "tennessee/2021/2021-02-05/contract_awards.pdf").read_bytes() == b"%PDF-1 c"
    assert len(list((tmp_path / "tennessee/2021/2021-02-05").iterdir())) == 4


def test_a_missing_file_or_a_web_page_is_reported(tmp_path):
    pdfs = {k: v for k, v in PDFS.items() if "summary" not in k} | {f"{UP}20210205-contractawards.pdf": b"<html>"}
    result = run(tmp_path, site(pdfs))
    assert (result["2021-02-05", "summary_of_bids"], result["2021-02-05", "contract_awards"]) == ("not found", "not a PDF")
    assert len(saved.entries(tmp_path)) == 1


def test_a_refusal_stops_the_run(tmp_path):
    ft.fetch_pages(site(), rules(), tmp_path, TODAY)
    asked = []

    def refuse(request):
        asked.append(request.url.path)
        return httpx.Response(403)

    with pytest.raises(ft.FetchError, match="403"):
        ft.fetch(httpx.Client(base_url=ft.BASE, transport=httpx.MockTransport(refuse)), rules(), tmp_path)
    assert len(asked) == 1


def test_robots_txt_is_followed(tmp_path):
    with pytest.raises(ft.FetchError, match="not allowed"):
        ft.fetch_pages(site(), rules("User-agent: *\nDisallow: /business/"), tmp_path, TODAY)
    ft.fetch_pages(site(), rules(), tmp_path, TODAY)
    with pytest.raises(ft.FetchError, match="not allowed"):
        ft.fetch(site(), rules("User-agent: *\nDisallow: /wp-content/"), tmp_path)


def test_a_page_with_no_results_stops_the_run(tmp_path):
    with pytest.raises(ft.FetchError, match="layout may have changed"):
        ft.fetch_pages(site(page="<p>moved</p>"), rules(), tmp_path, TODAY)
