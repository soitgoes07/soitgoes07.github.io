"""The approved low-bidder test, checked on made-up contracts where the answer is known."""
import hashlib
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from pipeline import low_bid_test as lb

QUICK = lb.SPEC | {"resamples": 1000, "shuffles": 1000}


def test_the_approved_choices_have_not_changed():
    digest = hashlib.sha256((lb.HERE / "low_bid_test.json").read_bytes()).hexdigest()
    assert digest == "222bb71bf3159de62d0d18cc0d2eb783dcc6c910f6d2a3986933d2526b29a94f"


def made_up(link, n=185, seed=1):
    rng = np.random.default_rng(seed)
    gap = rng.exponential(10, n)
    t = pd.DataFrame(dict(contract=[f"c{i:03d}" for i in range(n)], gap=gap, growth=link * gap + rng.normal(0, 10, n)))
    t["size_third"] = np.repeat([1, 2, 3], [len(x) for x in np.array_split(np.arange(n), 3)])
    return t


def test_correlation_matches_known_values_and_shares_tied_ranks():
    assert lb.correlation([1, 2, 3, 4], [10, 20, 30, 900])[0] == pytest.approx(1)
    assert lb.correlation([1, 2, 3, 4], [4, 3, 2, 1])[0] == pytest.approx(-1)
    ranks = [1, 2.5, 2.5, 4, 5], [2, 1, 3.5, 3.5, 5]            # worked out by hand
    assert lb.correlation([1, 2, 2, 4, 5], [3, 1, 4, 4, 9])[0] == pytest.approx(np.corrcoef(*ranks)[0, 1])


def test_finds_a_planted_link_either_way_and_repeats_exactly():
    up, down = lb.run(made_up(1.0), QUICK), lb.run(made_up(-1.0), QUICK)
    assert up["reading"] == down["reading"] == "link" and up["correlation"] > 0 > down["correlation"]
    assert lb.run(made_up(1.0), QUICK) == up


def test_rarely_finds_a_link_that_is_not_there():
    found = sum(lb.run(made_up(0, seed=s), lb.SPEC | {"resamples": 300, "shuffles": 300})["reading"] == "link"
                for s in range(100))
    assert found <= 10


def test_a_size_effect_alone_is_not_called_a_link():
    """Gap and growth both rise with contract size but are unrelated within each third."""
    p = []
    for seed in range(20):
        t = made_up(0, seed=seed)
        t["gap"] += 15 * t.size_third
        t["growth"] += 15 * t.size_third
        p.append(lb.run(t, QUICK)["p"])
    assert np.mean(np.array(p) < 0.05) <= 0.2


def test_gap_uses_the_lowest_other_price_not_rank_two():
    contracts = pd.DataFrame([dict(contract="a", award=Decimal(100), paid=Decimal(110)),
                              dict(contract="b", award=Decimal(50), paid=Decimal(50)),
                              dict(contract="c", award=Decimal(70), paid=Decimal(70))])
    bids = pd.DataFrame([("a", "1", "100"), ("a", "2", "130"), ("a", "3", "120"), ("b", "1", "50"), ("c", "1", "70"),
                         ("c", "2", "70")], columns=["contract", "rank", "bid_total"])
    bids = bids.assign(letting_id=bids.contract, flag_misses_total_rounded="False")
    t = lb.pairs(contracts, bids).set_index("contract")
    assert t.loc["a"].gap == 20 and t.loc["a"].growth == 10
    assert t.loc["c"].gap == 0 and "b" not in t.index           # b had a single bid


def test_each_run_is_saved_once_and_leaves_out_earlier_contracts():
    def world(n, paid):
        ids = [f"{i:04d}" for i in range(n)]
        contracts = pd.DataFrame(dict(contract=ids, award=Decimal(100), paid=[Decimal(paid + i) for i in range(n)],
                                      raw_file="x/sunset-completed-projects-030126.xlsx"))
        bids = pd.DataFrame([(c, r, str(100 + (int(r) - 1) * (i + 1))) for i, c in enumerate(ids) for r in ("1", "2")],
                            columns=["contract", "rank", "bid_total"])
        return contracts, bids.assign(letting_id=bids.contract, flag_misses_total_rounded="False")
    first = lb.next_run(*world(10, 100), [], QUICK)
    assert first["run"] == "exploratory" and len(first["inputs"]) == 10
    assert lb.next_run(*world(10, 500), [first], QUICK) is None         # revised amounts don't reopen a run
    second = lb.next_run(*world(25, 100), [first], QUICK)
    assert len(second["inputs"]) == 15 and "locked" in second["run"]
    with pytest.raises(SystemExit, match="owner's OK"):
        lb.next_run(*world(40, 100), [first, second], QUICK)
