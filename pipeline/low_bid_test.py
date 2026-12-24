"""The one approved low-bidder test: do contracts won by a wider margin grow more by the final payment?

Run from the repository root:  python -m pipeline.low_bid_test      (after python -m pipeline.checks_completed)

Every choice is in low_bid_test.json, which was fixed before the first run and must not change; a test pins its
contents. Each run is saved once in low_bid_test_runs.json with the amounts it used, and never recomputed. The
first run's contracts were already explored, so the second run, on the next TxDOT file, leaves them out. A third
run would be another look at the same question, so it needs the owner's OK first.
"""
import json
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from pipeline import parse_completed as pc
from pipeline.checks_completed import read_bids

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "low_bid_test.json").read_text())
RUNS = HERE / "low_bid_test_runs.json"
NAMES = ["exploratory", "locked test on newly finished contracts"]


def pairs(contracts, bids):
    """One row per contract: the gap to the lowest other bid and the growth in cost, both in percent."""
    known = contracts.set_index("contract")
    out = []
    for contract, g in bids[bids.contract.isin(known.index)].groupby("contract"):
        if g.letting_id.nunique() != 1 or (g["rank"] == "1").sum() != 1:
            raise ValueError(f"{contract}: expected one bid opening with one winner")
        winner = Decimal(g[g["rank"] == "1"].bid_total.iloc[0])
        others = [Decimal(x) for x in g[g["rank"] != "1"].bid_total]
        if not others:
            continue
        award, paid = known.loc[contract, "award"], known.loc[contract, "paid"]
        out.append(dict(contract=contract, bids=len(g), winning_bid=winner, lowest_other_bid=min(others), award=award,
                        paid=paid, gap=100 * (min(others) - winner) / winner, growth=100 * (paid - award) / award,
                        flagged_bids=int((g.flag_misses_total_rounded == "True").sum())))
    if not out:
        return []
    t = pd.DataFrame(out).sort_values(["award", "contract"]).reset_index(drop=True)
    t["size_third"] = np.repeat([1, 2, 3], [len(x) for x in np.array_split(np.arange(len(t)), 3)])
    return t


def correlation(x, y):
    """Spearman's, row by row: the ordinary correlation of the ranks, with ties sharing their average rank."""
    x, y = (pd.DataFrame(np.atleast_2d(v)).rank(axis=1).to_numpy() for v in (x, y))
    x, y = (v - v.mean(axis=1, keepdims=True) for v in (x, y))
    return (x * y).sum(axis=1) / np.sqrt((x ** 2).sum(axis=1) * (y ** 2).sum(axis=1))


def run(t, spec=SPEC):
    rng = np.random.default_rng(spec["seed"])
    gap, growth = t.gap.astype(float).to_numpy(), t.growth.astype(float).to_numpy()
    observed = correlation(gap, growth)[0]
    picks = rng.integers(0, len(t), (spec["resamples"], len(t)))
    tail = (100 - spec["interval_percent"]) / 2
    low, high = np.percentile(correlation(gap[picks], growth[picks]), [tail, 100 - tail])
    shuffled = np.tile(growth, (spec["shuffles"], 1))
    for third in (1, 2, 3):
        where = np.flatnonzero(t.size_third == third)
        shuffled[:, where] = rng.permuted(shuffled[:, where], axis=1)
    chance = correlation(np.tile(gap, (spec["shuffles"], 1)), shuffled)
    slack = 1e-12                                       # equal results can differ in the last digit
    above, below = (chance >= observed - slack).sum(), (chance <= observed + slack).sum()
    p = min(1.0, 2 * (1 + min(above, below)) / (1 + spec["shuffles"]))
    link = p < float(spec["p_below"]) and not low <= 0 <= high
    return dict(contracts=len(t), correlation=round(float(observed), 4), low=round(float(low), 4),
                high=round(float(high), 4), p=round(float(p), 4), reading="link" if link else "inconclusive")


def all_versions(t, spec=SPEC):
    """The result on every contract, then without each contract the plan names. Thirds are set again each time."""
    out = [dict(version="all contracts") | run(t, spec)]
    for contract, why in spec["also_without"].items():
        if (t.contract == contract).any():
            rest = t[t.contract != contract].reset_index(drop=True)
            rest["size_third"] = np.repeat([1, 2, 3], [len(x) for x in np.array_split(np.arange(len(rest)), 3)])
            out.append(dict(version=f"without {contract} ({why})") | run(rest, spec))
    return out


def next_run(contracts, bids, saved, spec=SPEC):
    """The next run to save, or None if no contract is new since the last one."""
    seen = {x["contract"] for r in saved for x in r["inputs"]}
    new = contracts[~contracts.contract.isin(seen)]
    t = pairs(new, bids) if new.contract.isin(bids.contract).any() else []
    if len(t) == 0:
        return None
    if len(saved) == len(NAMES):
        raise SystemExit("both approved runs are done; another look at this question needs the owner's OK")
    if len(t) < 3:
        raise SystemExit(f"only {len(t)} new contracts; too few to split into thirds")
    inputs = t[["contract", "winning_bid", "lowest_other_bid", "award", "paid"]].astype(str)
    return dict(run=NAMES[len(saved)], newest_file=max(contracts.raw_file, key=lambda f: pc.period(f)[0]),
                results=all_versions(t, spec), inputs=inputs.to_dict("records"))


def main():
    read = pd.read_csv(pc.OUT / "contracts.csv.gz", dtype=str, keep_default_na=False)
    contracts = read.assign(award=read.award.map(Decimal), paid=read.paid.map(Decimal))
    saved = json.loads(RUNS.read_text()) if RUNS.exists() else []
    new = next_run(contracts, read_bids(), saved)
    if new:
        saved.append(new)
        RUNS.write_text(json.dumps(saved, indent=1) + "\n")
    for r in saved:
        print(f"{r['run']} (through {r['newest_file']}){' - saved now' if r is new else ''}")
        for v in r["results"]:
            print(f"  {v['contracts']} contracts, correlation {v['correlation']:+.3f}, 95% interval {v['low']:+.3f} "
                  f"to {v['high']:+.3f}, p = {v['p']:.3f}: {v['reading']}  [{v['version']}]")


if __name__ == "__main__":
    main()
