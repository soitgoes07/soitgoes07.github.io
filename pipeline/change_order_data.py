"""Turns the completed-project tables into the totals the change-order page shows.

Run from the repository root:  python -m pipeline.change_order_data
Reads data/clean/, data/checks/ and the saved test and tie-out files; writes
site/chart-data/change-orders/summary.json. Only totals are published: no contract's own figures.
"""
import csv
import json
from collections import Counter
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from itertools import groupby
from pathlib import Path

import pandas as pd

from pipeline.change_order_sentences import finding
from pipeline.parse_completed import OVER, UNDER
from pipeline.slots import fill_plain

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "pipeline"
CLEAN, CHECKS = ROOT / "data" / "clean", ROOT / "data" / "checks"
OUT = ROOT / "site" / "chart-data" / "change-orders" / "summary.json"
BUDGETS = ["award", "third_party", "all_changes"]
STEPS = ["third_party", "other_change_orders", "everything_else"]
DEFINITIONS = {"paid_minus_award_minus_all_changes": "Paid, minus the award and all change orders",
               "award_minus_paid": "The award minus paid, so the sign is reversed",
               "paid_minus_award_minus_third_party": "Paid, minus the award and third-party change orders"}


def table(path):
    return pd.read_csv(CLEAN / path, dtype=str, keep_default_na=False)


def total(rows, column):
    return sum(map(Decimal, rows[column]), Decimal(0))


def budget(rows, name):
    n, ok, under = len(rows), int((rows[f"ok_{name}"] == "True").sum()), int((rows[f"under_{name}"] == "True").sum())
    counts = {"ok": ok, "over": n - ok, "under": under, "near": ok - under}
    return counts | {f"{k}_rate": v / n for k, v in counts.items()}


def summarize(rows):
    """One set of contracts: scores on the three budgets, and the steps from award to paid."""
    award, paid = total(rows, "award"), total(rows, "paid")
    steps = {k: total(rows, k) for k in STEPS}
    if award + sum(steps.values()) != paid:
        raise ValueError("the steps don't add up to the amount paid")
    changes = steps["third_party"] + steps["other_change_orders"]
    return {"contracts": len(rows), "award": float(award), "paid": float(paid), "growth": float(paid - award),
            "growth_rate": float((paid - award) / award), "change_order_share": float(changes / (paid - award)),
            "steps": {k: {"amount": float(v), "rate": float(v / award)} for k, v in steps.items()},
            "budgets": {b: budget(rows, b) for b in BUDGETS}}


def half_year_end(start):
    return (date(start.year + (start.month > 6), 9 if start.month == 3 else 3, 1) - timedelta(days=1)).isoformat()


def budget_column():
    """What TxDOT's under/over budget column measured, by run of files with the same definition."""
    with open(CHECKS / "txdot_completed" / "budget_column.csv") as f:
        files = sorted(csv.DictReader(f), key=lambda r: r["period_start"])
    meaning = lambda r: max(DEFINITIONS, key=lambda d: int(r[d]))
    out = []
    for name, run in groupby(files, meaning):
        run = list(run)
        out.append({"from": run[0]["period_start"], "to": half_year_end(date.fromisoformat(run[-1]["period_start"])),
                    "definition": DEFINITIONS[name], "rows": sum(int(r["rows"]) for r in run),
                    "matching": sum(int(r[name]) for r in run)})
    return out


def one_decimal(good, n):
    return float((Decimal(100 * good) / n).quantize(Decimal("0.1"), ROUND_HALF_UP) / 100)


def dashboard():
    """TxDOT's published results beside ours, using each year's file as published."""
    tie = json.loads((HERE / "completed_tieout.json").read_text())
    ours = pd.read_csv(CHECKS / "txdot_completed" / "yearly_as_published.csv").set_index("fiscal_year")
    rows = []
    for year, theirs in tie["dashboard_by_year"].items():
        mine = ours.loc[int(year)]
        n = int(mine.contracts)
        row = {"year": int(year), "contracts": n, "their_contracts": theirs["contracts"]}
        for kind in ("third_party", "all_changes"):
            good = int(mine[f"{kind}_ok"])
            row |= {kind: good / n, f"{kind}_rounded": one_decimal(good, n),
                    f"their_{kind}": float(Decimal(theirs[kind]) / 100)}
        row["match"] = n == theirs["contracts"] and all(
            row[f"{k}_rounded"] == row[f"their_{k}"] for k in ("third_party", "all_changes"))
        rows.append(row)
    return {"years": rows, "contracts": sum(r["contracts"] for r in rows), "matching": sum(r["match"] for r in rows),
            "url": tie["source"], "seen": tie["confirmed_on_txdot"].split(", as ")[0]}


def low_bid():
    run = json.loads((HERE / "low_bid_test_runs.json").read_text())[0]
    award, paid = (sum(Decimal(r[k]) for r in run["inputs"]) for k in ("award", "paid"))
    results = [{"contracts": r["contracts"], "correlation": r["correlation"], "range_from": r["low"],
                "range_to": r["high"], "p": r["p"], "reading": r["reading"]} for r in run["results"]]
    confidence = json.loads((HERE / "low_bid_test.json").read_text())["interval_percent"] / 100
    return {"main": results[0], "without": results[1:], "confidence": confidence,
            "growth_rate": float((paid - award) / award)}


def single_bids():
    """Openings with one bidder. With the state's estimate counted as a bidder, there would be none."""
    lettings = table("texas/lettings.csv.gz")
    used = lettings[(lettings.quarantined_because == "") & (lettings.bids.astype(int) > 0)]
    out = {"first_day": lettings.let_date.min(), "last_day": lettings.let_date.max(),
           "held_out": int((lettings.quarantined_because != "").sum())}
    for work, rows in used.groupby("work"):
        single = int((rows.bids.astype(int) == 1).sum())
        out[work.lower()] = {"openings": len(rows), "single": single, "single_rate": single / len(rows)}
    return out


def checks(folder):
    result = json.loads((CHECKS / folder / "checks.json").read_text())
    counts = Counter(c["status"] for c in result["checks"])
    return {"load": result["load"], "total": len(result["checks"]), "passed": counts["PASS"], "failed": counts["FAIL"],
            "checks": [{"name": c["name"], "status": c["status"], "detail": c["detail"]} for c in result["checks"]]}


def compute():
    contracts, older = table("txdot_completed/contracts.csv.gz"), table("txdot_completed/superseded_rows.csv.gz")
    held = table("txdot_completed/quarantine.csv.gz")
    rows = contracts[contracts.third_party != ""]
    years = {"all": summarize(rows)} | {y: summarize(g) for y, g in sorted(rows.groupby("fiscal_year"))}
    ok = {b: rows[f"ok_{b}"] == "True" for b in BUDGETS}
    match = pd.read_csv(CHECKS / "txdot_completed" / "award_match.csv", dtype=str)
    differences = match.difference.map(Decimal)
    summary = {
        "meta": {"limit": float(OVER - 1), "under_limit": float(1 - UNDER), "first_year": int(rows.fiscal_year.min()),
                 "last_year": int(rows.fiscal_year.max()), "first_day": rows.finished.min(),
                 "last_day": rows.finished.max(), "retrieved": max(contracts.downloaded_at)[:10],
                 "files": len({*contracts.raw_file, *older.raw_file}), "rows": len(contracts) + len(older) + len(held),
                 "all_contracts": len(contracts), "all_first_day": contracts.finished.min(),
                 "superseded": len(older), "held_out": len(held)},
        "years": years,
        "moves": {"to_ok": int((~ok["award"] & ok["all_changes"]).sum()),
                  "to_over": int((ok["award"] & ~ok["all_changes"]).sum())},
        "repeats": {"awards_once": float(total(contracts, "award")),
                    "awards_repeated": float(total(contracts, "award") + total(older, "award"))},
        "budget_column": budget_column(),
        "single_bids": single_bids(),
        "low_bid": low_bid(),
        "dashboard": dashboard(),
        "award_match": {"contracts": len(match), "matching": int((differences == 0).sum()),
                        "largest_gap": float(max(abs(d) for d in differences))},
        "completed": checks("txdot_completed"),
        "bids": checks("texas"),
    }
    summary["finding"] = fill_plain(finding(summary), {"changes": summary})        # for the home page
    return summary


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(compute(), indent=1, ensure_ascii=False) + "\n")
    print(f"Wrote {OUT.relative_to(ROOT)}")
