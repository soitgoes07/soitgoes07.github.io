"""The pricing page: the calculations by hand, the wording, the charts, and adding a state without changing the others."""
import copy
import json
import re
import subprocess
from html import unescape
from itertools import combinations
from statistics import median

import numpy as np
import pandas as pd
import pytest

from pipeline import build_pricing as bp, pricing_charts as charts, pricing_data as pd_, pricing_sentences as words, slots
from pipeline.charts import PHONE, WIDE
from pipeline.pricing_states import STATES, Group, State
from pipeline.wide_tables import COLUMNS
from tests.test_home_page import SITE, contrast, palettes
from tests.test_market_page import DEUTAN, JSC, PROTAN, Reader, number_problems, oklab

PAGE, SCRIPT = SITE / "pricing.html", SITE / "pricing.js"
OUT = slots.load()
S = OUT["pricing"]
GROUPS = list(S["groups"])
HAVE_DATA = all((pd_.CLEAN / f"{s.file}.csv.gz").is_file() for s in STATES)
needs_data = pytest.mark.skipif(not HAVE_DATA, reason="the data isn't on this computer")


def plain(text, s=S):
    return slots.fill_plain(text, {"pricing": s})


def text_of(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", re.sub(r"<(svg|script|style).*?</\1>", "", html, flags=re.S)))


def changed(**paths):
    s = copy.deepcopy(S)
    for path, value in paths.items():
        *parents, last = path.split("__")
        target = s
        for key in parents:
            target = target[int(key) if isinstance(target, list) else key]
        target[int(last) if isinstance(target, list) else last] = value
    return s


# --- made-up states ------------------------------------------------------------------------------------

def row(opening, bidder, total, **values):
    base = dict.fromkeys(COLUMNS, "") | {
        "state": "ZZ", "opening_id": opening, "contract": opening, "opened": "2025-03-04", "place": "North", "bidder_id": bidder, "bidder": bidder,
        "bid_total": str(total), "joint_bid": "False", "item": "100-1", "item_name": "PAVING", "unit": "TON", "price_covers": "one unit",
        "quantity": "1", "unit_price": str(total), "amount": str(total), "counts_in_total": "True"}
    return base | values


def made_up(jobs=150, estimate="none", code="ZZ", seed=1):
    """A state's wide table. estimate: 'none', 'job' (one per job) or 'item' (one per item)."""
    rng, rows = np.random.default_rng(seed), []
    for j in range(jobs):
        true, n = float(rng.uniform(1e5, 1e6)), int(rng.integers(2, 10))
        for rank, total in enumerate(sorted(np.round(true * rng.normal(1, 0.08, n), 2)), 1):
            for part, share in (("100-1", 0.75), ("200-1", 0.25)):
                amount = round(total * share, 2) if part == "100-1" else round(total - round(total * 0.75, 2), 2)
                rows.append(row(f"J{j}", f"Bidder {rank}", total, state=code, rank=str(rank), item=part, amount=f"{amount:.2f}",
                                estimate_unit_price=f"{true * share:.2f}" if estimate == "item" else "",
                                estimate_total=f"{true:.2f}" if estimate != "none" else ""))
    return pd.DataFrame(rows, columns=list(COLUMNS))


NEW_CSS = bp.CSS.read_text() + "--state-ny: #000000; --state-ny: #ffffff; --state-oh: #000000; --state-oh: #ffffff;"


def new_state(key="ny", name="Newstate", **values):
    return State(key, name, values.pop("code", "ZZ"), key, f"{name} Department", "bid tables", "https://example.gov", (Group(f"{key}_all", name),), **values)


CHECKED = {"load": "passed", "total": 1, "failed": 0, "checks": [{"name": "Adds up", "status": "PASS", "detail": "all"}]}


def with_new(additions, tables):
    """The real summary plus made-up states, through the same steps compute() uses."""
    s = copy.deepcopy(S)
    extra = pd_.compute(tuple(additions), lambda st: tables[st.key], lambda st: CHECKED, lambda st: "2026-12-26")
    for part in ("states", "groups", "estimates"):
        s[part] |= extra[part]
    s["waiting"] += extra["waiting"]
    return s


# --- the calculations, against answers worked out by hand -------------------------------------------------

def test_the_win_curve_by_hand():
    # Four jobs with gaps of 1%, 2%, 4% and 10%. At 3% more, two of the four winners are still lowest.
    gaps = pd.Series([0.01, 0.02, 0.04, 0.10])
    assert [pd_.kept(gaps, r) for r in (0, 0.005, 0.015, 0.03, 0.05, 0.15)] == [1, 1, 0.75, 0.5, 0.25, 0]
    assert pd_.kept(pd.Series([0.03, 0.05]), 0.03) == 0.5          # matching the second bid isn't a win
    assert 110.0 / 100.0 - 1 > 0.1 and pd_.kept(pd.Series([110.0 / 100.0 - 1]), 0.10) == 0      # stored as a hair over 10%


def test_break_even_by_hand():
    # Ten jobs at $100 with $7 profit: $70. At 3% more and seven kept: 7 x $10 = $70. So 7% is the break-even.
    assert pd_.break_even(0.03, 0.7) == pytest.approx(0.07)
    assert pd_.break_even(0.03, 1.0) is None
    for key in GROUPS:
        for p in S["groups"][key]["curve"][1:]:
            m, r, k = p["break_even"], p["increase"], p["kept"]
            assert (m + r) * k == pytest.approx(m, abs=1e-5)


def test_the_example_profit_by_hand():
    gaps = pd.Series([0.01] * 3 + [0.05] * 7)                       # seven of ten kept
    assert pd_.example(gaps) == pytest.approx((8 + 3) * 7 / (8 * 10) - 1)


def test_the_range_for_a_share():
    # Wilson's range for 50 of 100, a standard published example: 40.4% to 59.6%.
    assert pd_.share_range(50, 100) == pytest.approx((0.4038, 0.5962), abs=1e-4)


def test_jobs_from_rows():
    rows = [row("A", "One", 100), row("A", "Two", 110), row("A", "Three", 150), row("B", "One", 90),
            row("C", "One", 200, joint_bid="True", rank="1"), row("C", "Two", 200, joint_bid="True", rank="1"), row("C", "Three", 220, rank="2"),
            row("D", "One", 50), row("D", "Two", 50)]
    jobs = pd_.jobs_of(pd_.bids_of(pd_.prepare(new_state(), pd.DataFrame(rows, columns=list(COLUMNS)))))
    assert jobs.bids.to_dict() == {"A": 3, "B": 1, "C": 2, "D": 2}   # a joint bid counts once
    assert jobs.gap["A"] == pytest.approx(0.1) and jobs.gap["C"] == pytest.approx(0.1) and jobs.gap["D"] == 0
    assert np.isnan(jobs.gap["B"]) and jobs.typical["A"] == 110


def test_problem_openings_are_found():
    rows = [row("A", "One", 100, amount="99"), row("B", "One", 100, rank="1"), row("B", "Two", 90, rank="2"),
            row("C", "One", 100, flags="alias; rebid_later"), row("D", "One", 100, rank="1"), row("D", "Two", 110, rank="2")]
    assert pd_.doubtful(pd_.prepare(new_state(), pd.DataFrame(rows, columns=list(COLUMNS)))) == {"A", "B", "C"}


def test_random_draws_match_the_exact_answer():
    # Two of eight bids drawn at random: the lowest is the smallest bid with chance 1/4, and so on. With every job the same,
    # the exact middle value of the lowest of two is the third smallest.
    totals = [70, 80, 90, 100, 110, 120, 130, 140]
    bids = pd.DataFrame([{"opening_id": f"J{j}", "bid_total": t} for j in range(3001) for t in totals])
    jobs = pd.DataFrame({"standing": 8, "estimate": 100.0}, index=[f"J{j}" for j in range(3001)])
    mean, low, high = pd_.chance_curve(bids, jobs)
    assert mean[1] == pytest.approx(-0.1, abs=0.01) and mean[7] == pytest.approx(-0.3)
    assert (low <= high).all()


def test_the_adjusted_comparison_finds_a_known_difference():
    rng, n = np.random.default_rng(3), 900
    bids, size = rng.integers(2, 10, n), rng.uniform(1e5, 1e7, n)
    low = size * np.where(bids >= 8, 0.9, 1.0) * np.exp(rng.normal(0, 0.05, n))
    jobs = pd.DataFrame({"bids": bids, "low": low, "estimate": size, "kind": rng.choice(["1", "2"], n), "place": rng.choice(["N", "S"], n), "opened": "2025-03-04"})
    found = pd_.adjusted(jobs, "low")
    assert found["change"] == pytest.approx(-0.10, abs=0.015) and found["from"] < found["change"] < found["to"]


# --- adding a state ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("estimate", ["none", "job", "item"])
def test_a_new_state_joins_the_page_and_changes_nothing_else(estimate, monkeypatch):
    new = new_state()
    s = with_new([new], {"ny": made_up(estimate=estimate)})
    for part in ("states", "groups", "estimates"):                   # the states already there keep the same figures
        assert {k: v for k, v in s[part].items() if not k.startswith("ny")} == S[part]
    out = OUT | {"pricing": s}
    html = bp.build(out, STATES + (new,), NEW_CSS)
    monkeypatch.setattr(slots, "load", lambda: out)
    assert number_problems(html) == []
    assert "Newstate Department" in html and "All checks on the Newstate data" in html and "--state-ny" in html
    assert html.count('<tr data-group="') == len(GROUPS) + 1
    assert ('data-year="ny_all"' in html) == (estimate != "none")
    assert ("leaves out Oregon and Newstate" in text_of(html)) == (estimate == "none")
    assert (s["estimates"].get("ny_all", {}).get("items") is not None) == (estimate == "item")
    assert ("Newstate publishes its estimate only for the whole job" in text_of(html)) == (estimate == "job")


def test_two_more_states_still_build(monkeypatch):
    news = [new_state("ny", "Otherstate"), new_state("oh", "Thirdstate")]
    tables = {n.key: made_up(estimate=e, seed=i) for i, (n, e) in enumerate(zip(news, ("job", "none")))}
    out = OUT | {"pricing": with_new(news, tables)}
    html = bp.build(out, STATES + tuple(news), NEW_CSS)
    monkeypatch.setattr(slots, "load", lambda: out)
    assert number_problems(html) == []
    assert re.search(r"would have lost between \d+% \(\w[\w ]*\) and \d+% \(", text_of(html))


def test_a_state_with_few_jobs_waits_and_is_named():
    s = with_new([new_state()], {"ny": made_up(jobs=40)})
    assert "ny_all" not in s["groups"] and s["waiting"] == [{"label": "Newstate", "jobs": 40}]
    html = bp.build(OUT | {"pricing": s}, STATES + (new_state(),), NEW_CSS)
    assert "Not shown yet, because there are fewer than 100 jobs with competition: Newstate (40 jobs)." in text_of(html)


def test_no_group_leaves_a_heading_with_nothing_under_it():
    """Picking a group hides the others, so every section needs a block with words in it for every group."""
    html = PAGE.read_text()
    for name in ("bidders", "estimate", "painting"):
        section = re.search(rf'<section id="{name}">.*?</section>', html, re.S)[0]
        blocks = re.split(r'<div data-year-block="', section)[1:]
        assert [b.split('"')[0] for b in blocks] == list(S["estimates"]), name
        assert all("<p>" in b and len(text_of(b.split(">", 1)[1]).strip()) > 40 for b in blocks), name


def test_a_page_with_no_estimates_leaves_those_sections_out():
    s = changed()
    s["estimates"] = {}
    html = bp.build(OUT | {"pricing": s})
    assert 'id="gap"' in html and not any(f'id="{x}"' in html for x in ("bidders", "estimate", "painting"))


def break_it(name):
    t = made_up(jobs=3)
    if name == "missing column":
        return t.drop(columns="amount")
    column, value = {"wrong state": ("state", "YY"), "date": ("opened", "3/4/2025"), "work": ("work", "Bridges"), "text for a number": ("bid_total", "n/a"),
                     "zero total": ("bid_total", "0"), "two totals": ("bid_total", "5"), "two dates": ("opened", "2025-03-05")}[name]
    t.loc[t.index[0], column] = value
    return t


@pytest.mark.parametrize("name", ["missing column", "wrong state", "date", "work", "text for a number", "zero total", "two totals", "two dates"])
def test_a_table_that_breaks_the_layout_stops_the_run(name):
    with pytest.raises(pd_.LayoutError, match="Newstate"):
        pd_.prepare(new_state(), break_it(name))


def test_a_failed_run_leaves_the_file_alone(monkeypatch, tmp_path):
    target = tmp_path / "summary.json"
    target.write_text("as it was")
    monkeypatch.setattr(pd_, "OUT", target)

    def stop():
        raise pd_.LayoutError("Newstate: columns")
    monkeypatch.setattr(pd_, "compute", stop)
    with pytest.raises(SystemExit, match="nothing written"):
        pd_.main()
    assert target.read_text() == "as it was"


def test_rejected_bids_count_as_bidders_but_never_set_a_price():
    """Aaron, Dec 26, 2026: a rejected bid was still offered, so it's data. It can't win, so it can't be the lowest or the second lowest."""
    t = pd.DataFrame([row("A", "One", 80, flags="rejected_bid"), row("A", "Two", 100), row("A", "Three", 110), row("B", "One", 5)], columns=list(COLUMNS))
    jobs = pd_.jobs_of(pd_.bids_of(pd_.prepare(new_state(leave_out={"B": "a reason"}), t)))
    assert list(jobs.index) == ["A"] and jobs.low["A"] == 100 and jobs.second["A"] == 110 and jobs.typical["A"] == 105
    assert jobs.bids["A"] == 3 and jobs.standing["A"] == 2
    with pytest.raises(pd_.LayoutError, match="aren't in the table"):
        pd_.prepare(new_state(leave_out={"X": "a reason"}), t)


def test_a_job_with_one_bid_left_or_none_has_no_gap():
    t = made_up(jobs=150, estimate="item")
    t.loc[(t.opening_id == "J0") & (t["rank"] != "1"), "flags"] = "rejected_bid"         # one bid stands
    t.loc[t.opening_id == "J1", "flags"] = "rejected_bid"                                # none does
    state = new_state(point_out={"rejected_bid": "have one."})
    facts, groups, estimates, _ = pd_.one_state(state, t)
    g = groups["ny_all"]
    assert (g["openings"], g["jobs"], g["one_bid"], facts["all_rejected"], facts["point_out"][0]["jobs"]) == (149, 148, 0, 1, 2)
    assert facts["rejected"] == t[t["flags"] != ""].drop_duplicates(["opening_id", "bidder"]).shape[0] and facts["bids"] == t.drop_duplicates(["opening_id", "bidder"]).shape[0]
    assert estimates["ny_all"]["jobs"] == 149


def test_rejected_bids_with_only_a_total_are_counted_but_change_no_price():
    """Aaron, Dec 26, 2026: rejected bids are data. Tennessee gives no item prices for them, so they aren't in its wide table."""
    t, state = made_up(jobs=150), new_state(since="2025-01-01")
    alone = pd.DataFrame([("X1", "2025-03-04", "rejected_bid"), ("X1", "2025-03-04", "rejected_bid"), ("J0", "2025-03-04", "bid_left_out"), ("X0", "2024-12-31", "rejected_bid")],
                         columns=["opening_id", "opened", "why"])
    before, after = pd_.one_state(state, t), pd_.one_state(state, t, alone)
    assert after[1:] == before[1:]
    assert (after[0]["rejected"], after[0]["all_rejected"], after[0]["bids"] - before[0]["bids"]) == (2, 1, 2)


def test_a_cost_plus_time_job_is_never_compared_with_its_estimate():
    t = made_up(jobs=150, estimate="job")
    t.loc[t.opening_id == "J0", "flags"] = "time_bid"
    _, groups, estimates, _ = pd_.one_state(new_state(), t)
    assert groups["ny_all"]["jobs"] == 150 and estimates["ny_all"]["jobs"] == 149


def test_the_adjusted_comparison_needs_enough_busy_jobs():
    """Tennessee has three jobs with eight or more bidders: far too few to compare with."""
    t = made_up(jobs=900, estimate="job")
    assert pd_.one_state(new_state(), t)[2]["ny_all"]["adjusted"]
    bidders = t.groupby("opening_id").bidder.transform("nunique")
    keep = set(t[bidders >= 8].opening_id.unique()[:pd_.MIN_ITEM_JOBS - 1])
    few = t[(bidders < 8) | t.opening_id.isin(keep)]
    assert few.opening_id.nunique() >= pd_.MIN_ADJUST and pd_.one_state(new_state(), few)[2]["ny_all"]["adjusted"] is None


def test_a_missing_date_is_only_allowed_on_an_opening_left_out():
    t = pd.DataFrame([row("A", "One", 80), row("B", "One", 90, opened="")], columns=list(COLUMNS))
    with pytest.raises(pd_.LayoutError, match="date"):
        pd_.prepare(new_state(), t)
    assert set(pd_.prepare(new_state(leave_out={"B": "no date"}), t).opening_id) == {"A"}


def test_a_state_without_a_color_or_figures_stops_the_build():
    with pytest.raises(bp.BuildError, match="has changed"):
        bp.build(OUT, STATES + (new_state(),))
    s = with_new([new_state("zz")], {"zz": made_up()})
    with pytest.raises(bp.BuildError, match="needs a color"):
        bp.build(OUT | {"pricing": s}, STATES + (new_state("zz"),))


# --- the opening and the forecast ------------------------------------------------------------------------------

def test_the_real_jobs_by_hand():
    a, b = S["examples"]
    assert (a["winning_bid"], a["second"], a["wins"]) == (4776360.42, 4856029.83, False)          # as printed in the state's file
    assert (b["winning_bid"], b["second"], b["wins"]) == (4085501.12, 4744641.51, True)
    assert a["raised"] == pytest.approx(4776360.42 * 1.03) and a["over"] == pytest.approx(4776360.42 * 1.03 - 4856029.83)
    text = plain(words.real_jobs_sentence(S))
    assert "In Beaumont, the higher price would have been $63,621 above the next bid" in text
    assert "In Fort Worth, they'd still have won, with $122,565 more for the same work" in text


def test_the_real_jobs_name_no_contractor():
    assert all(set(j) == {"name", "place", "state", "opened", "winning_bid", "raised", "second", "wins", "extra", "over"} for j in S["examples"])


@needs_data
def test_the_real_jobs_match_the_states_own_file():
    contracts = ("0028-03-119", "1469-01-025")
    pages = [p for p in (pd_.ROOT / "data/raw/texas/backfill-2026-12-18").glob("page_*.csv") if any(c.encode() in p.read_bytes() for c in contracts)]
    raw = pd.concat(pd.read_csv(p, dtype=str, keep_default_na=False) for p in pages)
    for contract, j in zip(contracts, S["examples"]):
        rows = raw[raw.isin([contract]).any(axis=1) & ~raw.vendor_name.str.contains("Estimate")]
        assert sorted(rows.drop_duplicates("vendor_name").bid_total_amount.astype(float))[:2] == [j["winning_bid"], j["second"]]


def test_a_real_job_must_be_usable():
    t = made_up()
    jobs = pd_.jobs_of(pd_.bids_of(pd_.prepare(new_state(), t)))
    assert pd_.real_jobs(new_state(examples={"J0": "Paving"}), jobs, set())[0]["winning_bid"] == jobs.low["J0"]
    for key, doubt in (("missing", set()), ("J0", {"J0"})):
        with pytest.raises(pd_.LayoutError, match="example job"):
            pd_.real_jobs(new_state(examples={key: "Paving"}), jobs, doubt)


def test_the_pictured_profit_by_hand():
    p = pd_.pictured(pd.Series([0.01] * 3 + [0.10] * 7))            # at 3% more, 7 of 10 jobs are kept
    assert (p["kept"], p["lost"]) == (70, 30)
    assert p["thin"]["before"] == pytest.approx(5e6) and p["thin"]["after"] == pytest.approx(70 * 80_000)
    assert p["thick"]["before"] == pytest.approx(8e6) and p["thick"]["after"] == pytest.approx(70 * 110_000)


def test_the_forecasts_by_hand():
    group = lambda **years: {"slices": {"years": {y[1:]: {"jobs": 100, "kept": k} for y, k in years.items()}}}
    f = pd_.forecasts({"a": group(y2020=0.70, y2021=0.75, y2023=0.90), "b": group(y2020=0.80, y2021=0.79), "c": group()})
    assert [(t["group"], t["from"], t["to"], round(t["miss"], 6)) for t in f["tries"]] == [("a", 2020, 2021, 0.05), ("b", 2020, 2021, -0.01)]     # 2023 has no 2022 before it
    assert f["count"] == 2 and f["usual"] == pytest.approx(0.03) and f["largest"] == pytest.approx(0.05)
    assert pd_.forecasts({"c": group()}) == {"tries": [], "count": 0, "usual": None, "largest": None}


def test_every_forecast_matches_the_yearly_results():
    tries = S["forecast"]["tries"]
    for t in tries:
        years = S["groups"][t["group"]]["slices"]["years"]
        assert (t["forecast"], t["actual"]) == (years[str(t["from"])]["kept"], years[str(t["to"])]["kept"])
        assert min(years[str(t["from"])]["jobs"], years[str(t["to"])]["jobs"]) >= pd_.MIN_JOBS
    assert S["forecast"]["count"] == len(tries) and S["forecast"]["usual"] == pytest.approx(median(abs(t["miss"]) for t in tries), abs=2e-6)
    assert S["forecast"]["largest"] == pytest.approx(max(abs(t["miss"]) for t in tries), abs=2e-6)


def test_opening_wording_follows_the_values():
    k = "groups__tx_construction__pictured__"
    assert "thinner profit comes out ahead" in words.balance_sentence(S)
    for change in ({k + "thin__change": -0.1}, {k + "thick__change": 0.1}):
        assert "comes out ahead" not in words.balance_sentence(changed(**change))
    assert [words.pictured_result(v) for v in (0.1, -0.1, 0.001)] == ["more", "less", "About the same"]
    assert "only have matched" in words.real_jobs_sentence(changed(examples__0__over=0.0))
    assert "opened the bids" not in words.jobs_opened_sentence(changed(examples__0__opened="2026-11-01"))
    assert "couldn't test Oregon" in words.forecast_missing(S)
    none = changed(forecast={"tries": [], "count": 0, "usual": None, "largest": None})
    assert "enough jobs in back-to-back years" in words.forecast_sentence(none) and bp.forecast_table(none) == ""


# --- the page ------------------------------------------------------------------------------------------------

def test_every_number_on_the_page_comes_from_the_output_file():
    html = PAGE.read_text()
    page = Reader(html)
    assert len(page.slots) > 200 and all(ref.startswith("pricing:") for ref, _ in page.slots)
    assert number_problems(html) == []


def test_the_page_matches_a_fresh_build():
    assert PAGE.read_text() == bp.build(), "run: python -m pipeline.build_pricing"


def test_only_totals_are_published():
    assert [p.name for p in pd_.OUT.parent.iterdir()] == ["summary.json"]
    without = {k: v for k, v in S.items() if k != "states"}
    assert not re.search(r"\d{4}-\d{2}-\d{3}\b|\bINC\b|\bLLC\b", json.dumps(without))


def test_every_failed_check_is_on_the_page():
    text = text_of(PAGE.read_text()).replace("&amp;", "&").replace("&#x27;", "'")
    for v in S["states"].values():
        failed = [c for c in v["checks"] if c["status"] == "FAIL"]
        assert len(failed) == v["failed"]
        for c in failed:
            assert f"FAILED: {c['name']}" in text, c["name"]


def test_the_finding_follows_the_values():
    i = words.raised(S)
    a, b, c = (S["groups"][k]["curve"][i]["lost"] for k in ("tx_construction", "or_all", "wa_all"))
    three = changed()
    three["groups"].pop("tn_all")
    assert plain(words.finding(three)) == (f"A winner who had bid 3% higher would have lost {100 * a:.0f}% of those jobs in Texas construction, "
                                           f"{100 * b:.0f}% in Oregon and {100 * c:.0f}% in Washington.")
    two = changed()
    two["groups"].pop("wa_all")
    two["groups"].pop("tn_all")
    assert plain(words.finding(two)).endswith(f"in Texas construction, and {100 * b:.0f}% in Oregon.")
    lost = {S["groups"][k]["label"]: S["groups"][k]["curve"][i]["lost"] for k in words.leads(S)}      # four states: the lowest and highest
    low, high = min(lost, key=lost.get), max(lost, key=lost.get)
    assert plain(words.finding(S)) == (f"A winner who had bid 3% higher would have lost between {100 * lost[low]:.0f}% ({low}) and "
                                       f"{100 * lost[high]:.0f}% ({high}) of those jobs, depending on the state.")
    assert S["finding"] == plain(words.finding(S)) and S["finding"] in text_of((SITE / "index.html").read_text())


def test_comparison_words_follow_the_values():
    assert "raises total profit in Texas construction, Texas maintenance, Oregon, Washington and Tennessee" in words.example_sentence(
        changed(groups__tx_construction__example=0.1, groups__or_all__example=0.1))
    assert "makes little difference in Oregon" in words.example_sentence(changed(groups__or_all__example=0.0))
    assert "steady across job sizes" in words.size_sentence(changed(**{f"groups__{k}__slices__size__{z}__kept": 0.7 for k in GROUPS for z in ("smallest", "largest")}))
    assert "smallest jobs are the most sensitive" in words.size_sentence(changed(groups__or_all__slices__size__smallest__kept=0.5))
    same = {f"groups__{k}__without_doubtful__kept": S["groups"][k]["curve"][words.raised(S)]["kept"] for k in GROUPS}
    assert "less than a point" in words.doubtful_sentence(changed(**same))
    assert "changes in Oregon," in words.doubtful_sentence(changed(**(same | {"groups__or_all__without_doubtful__kept": 0.5})))
    moved = [g["label"] for g in S["groups"].values() if abs(g["without_doubtful"]["kept"] - g["curve"][words.raised(S)]["kept"]) >= words.SAME]
    assert all(label in words.doubtful_sentence(S) for label in moved)


def test_estimate_wording_follows_the_values():
    k = "tx_construction"
    assert "good guide to the typical bid" in words.estimate_sentence(S, k)
    assert "is off for the typical bid" in words.estimate_sentence(changed(estimates__tx_construction__typical=0.2), k)
    last = len(S["estimates"][k]["bidders"]) - 1
    for low, text in ((-0.9, "barely moves"), (0.1, "don't come with a lower winning bid")):
        assert text in words.bidders_sentence(changed(**{f"estimates__{k}__bidders__{last}__lowest": low}), k)
    first = words.ends(S["estimates"][k])[0]
    assert "nearly all of the real drop" in words.chance_sentence(changed(**{f"estimates__{k}__bidders__{first}__chance": 0.0}), k)
    assert "less than half of the real drop" in words.chance_sentence(changed(**{f"estimates__{k}__bidders__{first}__chance": -0.15}), k)
    for key, e in S["estimates"].items():                            # the key names the random line, so a chart without it says why
        assert (e["bidders"][-1]["chance"] is None) == ("no line for bids drawn at random" in words.chance_sentence(S, key))
    assert S["estimates"]["tn_all"]["bidders"][-1]["chance"] is None
    assert "no clear difference" in words.adjusted_sentence(changed(estimates__tx_construction__adjusted__typical__to=0.01), k)
    assert "not a bad estimate" in words.items_sentence(S, k)
    assert "estimate itself looks high" in words.items_sentence(changed(estimates__tx_construction__items__under__0__typical_rate=-0.3), k)
    assert "a narrower spread" in words.painting_sentence(changed(estimates__tx_construction__painting__typical_spread=2.0), k)
    assert "too few to judge" in words.painting_sentence(S, "tx_maintenance")


@pytest.mark.parametrize("text", [
    "leave every other bid alone", "this looks back", "not proof that more bidders cause lower prices", "The analysis is mine, not the agencies'.",
    "Prices aren't adjusted for inflation", "Contract 15536 is left out", "Contract 8888 is left out", "6 jobs skip an item number in WSDOT's file", "17 jobs were ranked on price plus a dollar value for the days bid", "7 jobs include set-dollar items",
    "11 jobs were awarded to a bidder who wasn't the lowest", "Tennessee publishes its estimate only for the whole job", "104 of 4,390 bids in Tennessee", "Each still counts as a bidder",
    "don't mark rejected bids", "Jobs with unresolved data problems are held back"])
def test_the_limits_are_on_the_page(text):
    assert text in text_of(PAGE.read_text())


@pytest.mark.parametrize("word", ["{{", "}}", "Summit Ridge", "wasteful", "nan", "None"])
def test_wording_the_page_must_not_use(word):
    assert not re.search(rf"\b{word}\b" if word.isalpha() else re.escape(word), text_of(PAGE.read_text()))


def test_nothing_loads_from_outside_the_site():
    for tag, attrs in Reader(PAGE.read_text()).tags:
        assert tag != "iframe"
        if tag != "a":
            for name in ("src", "srcset", "href", "poster", "data"):
                assert "//" not in (attrs.get(name) or ""), attrs
        elif "//" not in attrs["href"] and attrs["href"] != slots.email_link():
            assert (SITE / attrs["href"]).is_file(), attrs["href"]
    assert not re.search(r"https?://|fetch\(|import ", SCRIPT.read_text())


@pytest.mark.parametrize("size", [PHONE, WIDE])
def test_each_gap_bar_shares_a_line_with_its_name_and_median(size):
    svg = charts.gaps(size, OUT)
    names = [(float(x), float(y)) for x, y in re.findall(r'<text class="name" x="([\d.]+)" y="([\d.]+)"', svg)]
    values = [float(y) for y in re.findall(r'<text class="value" x="[\d.]+" y="([\d.]+)"', svg)]
    boxes = [tuple(map(float, b)) for b in re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)"', svg)]
    assert len(names) == len(values) == len(boxes) == len(S["groups"])
    ends = [float(x) for x in re.findall(r'<text class="value" x="([\d.]+)"', svg)]
    longest = max(len(g["label"]) for g in S["groups"].values())
    assert len(set(ends)) == 1 and ends[0] >= 7 * longest + 50           # one number column, clear of the names
    for (x, y), value, (left, top, wide, high) in zip(names, values, boxes):
        assert y == value and top < y < top + high                       # all three on one line
        assert x == 0 and ends[0] < left and left + wide <= charts.WIDTH[size]


# --- charts and calculator -------------------------------------------------------------------------------------

@pytest.mark.parametrize("size", [PHONE, WIDE])
def test_the_curves_are_drawn_from_the_values(size):
    svg = charts.curves(size, OUT)
    f = charts.frame(size, 300 if size == PHONE else 380)
    drawn = re.findall(r'<path class="line state-[^"]*" d="M([^"]+)"', svg)
    for key, line in zip(GROUPS, drawn, strict=True):
        points = [tuple(map(float, p.split())) for p in line.split("L")]
        for p, (x, y) in zip(S["groups"][key]["curve"], points, strict=True):
            assert (x - f["left"]) / f["w"] * S["meta"]["top"] == pytest.approx(p["increase"], abs=1e-3)
            assert 1 - (y - f["top"]) / f["h"] == pytest.approx(p["kept"], abs=1e-3)


@pytest.mark.parametrize("key", list(S["estimates"]))
def test_mark_labels_hold_the_real_numbers(key):
    svg = charts.bidders(PHONE, key, OUT)
    for p in S["estimates"][key]["bidders"]:
        if p["bids"] >= 2:
            low = f"{100 * p['lowest']:+.1f}%".replace("-", "\u2212")
            assert f'aria-label="{low}: lowest bid against the estimate, {p["bids"]}' in svg


def shown_items():
    return [(key, x) for key, e in S["estimates"].items() if e["items"] for kind in ("under", "over") for x in e["items"][kind]]


def test_plain_names_are_for_the_page_and_the_states_wording_is_beside_them():
    """Aaron, Dec 27, 2026: items may be renamed on the website, as long as the data keeps the original names."""
    html = unescape(PAGE.read_text())
    for key, x in shown_items():
        plain = next(s for s in STATES if s.key == S["groups"][key]["state"]).plain_names
        assert x["name"] == plain.get(x["item"] or x["item_name"], x["item_name"])
        assert x["name"] in html and x["item_name"] in html
        assert x["short_name"] == x["name"] or x["short_name"][-1] == "…" and x["name"].startswith(x["short_name"][:-1])
    assert "The tables also show the state's own code and name" in html


@needs_data
def test_every_item_name_shown_is_in_the_states_own_table():
    for state in STATES:
        mine = [x for key, x in shown_items() if S["groups"][key]["state"] == state.key]
        if mine:
            clean = pd.read_csv(pd_.ROOT / "data" / "clean" / state.file / "bid_items.csv.gz", dtype=str, keep_default_na=False)
            code, name = ("bid_code", "bid_item_description") if state.key == "tx" else (None, "description")
            theirs = set(zip(clean[code] if code else [""] * len(clean), clean[name]))
            assert all((x["item"], x["item_name"]) in theirs for x in mine), state.name


def test_the_calculator_starts_with_the_output_file():
    data = json.loads(unescape(re.search(r'id="curves" data-curves="([^"]*)"', PAGE.read_text())[1]))
    assert {k: g["kept"] for k, g in data["groups"].items()} == {k: [p["kept"] for p in g["curve"]] for k, g in S["groups"].items()}
    assert (data["step"], data["top"]) == (S["meta"]["step"], S["meta"]["top"])


@pytest.mark.skipif(not JSC.exists(), reason="needs macOS's JavaScript engine")
def test_the_script_and_python_give_the_same_answers():
    i, r, m = words.raised(S), S["meta"]["raise"], S["meta"]["margin"]
    calls = ",".join(f"Pricing.result({g['curve'][i]['kept']},{r},{m})" for g in S["groups"].values())
    code = f"print(JSON.stringify([[{calls}],Pricing.result(1,0.03,0.08).even,Pricing.stepAt(40,40,291,30),Pricing.stepAt(331,40,291,30),Pricing.signed(-0.0419),Pricing.signed(0.05)]))"
    run = subprocess.run([JSC, SCRIPT, "-e", code], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr + run.stdout
    results, even, low, high, minus, plus = json.loads(run.stdout)
    for got, g in zip(results, S["groups"].values(), strict=True):
        assert got["profit"] == pytest.approx(g["example"], abs=2e-5) and got["even"] == pytest.approx(g["curve"][i]["break_even"], abs=2e-5)
    assert (even, low, high, minus, plus) == (None, 1, 30, "\u22124.2%", "+5.0%")


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_the_bidder_lines_can_be_told_apart(mode):
    p = palettes()[mode]
    apart = lambda a, b, m=None: 100 * sum((x - y) ** 2 for x, y in zip(oklab(p[a], m), oklab(p[b], m))) ** 0.5
    lines = ["lowest", "typical", "random"]
    assert all(contrast(p[c], p["background"]) >= 3 for c in lines)
    for a, b in combinations(lines, 2):
        assert apart(a, b) >= 15 and min(apart(a, b, PROTAN), apart(a, b, DEUTAN)) >= 8, (a, b)


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_state_colors_can_be_told_apart(mode):
    p = palettes()[mode]
    colors = [c for c in p if c.startswith("state-")]
    assert {f"state-{s.key}" for s in STATES} <= set(colors)
    apart = lambda a, b, m=None: 100 * sum((x - y) ** 2 for x, y in zip(oklab(p[a], m), oklab(p[b], m))) ** 0.5
    assert all(contrast(p[c], p["background"]) >= 3 for c in colors)
    for a, b in combinations(colors, 2):
        assert apart(a, b) >= 15 and min(apart(a, b, PROTAN), apart(a, b, DEUTAN)) >= 8, (a, b)


# --- against the data, where it exists ---------------------------------------------------------------------------

@needs_data
def test_the_published_file_matches_a_fresh_run():
    assert json.loads(pd_.OUT.read_text()) == json.loads(json.dumps(pd_.compute()))


@needs_data
@pytest.mark.parametrize("state", STATES, ids=lambda s: s.name)
def test_the_main_figures_a_second_way(state):
    """From the clean tables rather than the wide ones, in whole cents."""
    folder = pd_.ROOT / "data" / "clean" / state.file
    read = lambda name: pd.read_csv(folder / f"{name}.csv.gz", dtype=str, keep_default_na=False).to_dict("records")
    found = {}
    if state.key == "tx":
        for b in read("bids"):
            who = b["rank"] + "joint" if b["flag_joint"] == "True" else b["bidder"]
            found.setdefault((f"tx_{b['work'].lower()}", b["letting_id"]), {})[who] = float(b["bid_total"])
    elif state.key == "wa":
        for b in read("bidders"):
            if b["rejected"] == "False" and b["contract"] not in state.leave_out:
                found.setdefault(("wa_all", b["contract"]), {})[b["bid_no"]] = float(b["total"])
    elif state.key == "tn":                                          # the price of the items; bids with only a total set no price
        for b in read("bidders"):
            if b["rejected"] == "False" and b["left_out"] == "False":
                found.setdefault(("tn_all", b["contract"] + b["opened"]), {})[b["bidder"]] = float(b["total"]) - float(b["time_cost"] or 0)
    else:
        dates = {c["contract"]: c["listed_opened"] for c in read("contracts")}
        for b in read("bidders"):
            if dates[b["contract"]] >= state.since and b["contract"] not in state.leave_out:
                found.setdefault(("or_all", b["contract"]), {})[b["rank"]] = float(b["total"])
    for key in {k for k, _ in found}:
        pairs = [sorted(round(100 * x) for x in v.values())[:2] for (k, _), v in found.items() if k == key and len(v) > 1]
        g = S["groups"][key]
        assert len(pairs) == g["jobs"]
        assert median(b / a - 1 for a, b in pairs) == pytest.approx(g["gap"]["median"], abs=1e-6)
        assert sum(b - a for a, b in pairs) / 100 == pytest.approx(g["gap"]["dollars"], abs=0.02)
        for p in g["curve"][1:]:
            assert sum(a * (1000 + round(1000 * p["increase"])) < 1000 * b for a, b in pairs) / len(pairs) == pytest.approx(p["kept"], abs=1e-6)
