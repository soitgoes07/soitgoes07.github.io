"""Draft golden files and the BidTabs.us spot-check sheet, for the owner to check by hand.

Run from the repository root:  python -m pipeline.texas_golden

The golden drafts are read straight from the raw CSV files with their own small reader, not with
parse_texas.py, so a parser mistake can't hide in them. A draft counts only once the owner has compared
it with TxDOT's official tabulation and filled in "confirmed_by_owner". Existing files are never
overwritten, so a confirmation can't be lost.
"""
import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline.parse_texas import OUT as CLEAN
from pipeline.parse_texas import RAW, TIME_UNIT

GOLDEN = Path("tests/golden/texas")
CHECKS = Path("data/checks")
LETTINGS = {("0527-03-025", "2026-01-07"): "price-plus-time (A+B) contract",
            ("6501-52-001", "2026-10-14"): "the rank-1 bidder isn't the cheapest"}

# Contracts chosen on purpose; the 13 ordinary ones are picked by a hash, so the list is repeatable.
CHOSEN = [("6473-81-001_2025-04-16", "rank mismatch"), ("0024-01-113_2025-02-06", "rank mismatch"),
          ("0026-06-033_2026-02-05", "price-plus-time (A+B)"),
          ("6498-43-001_2026-07-07", "tie for lowest between two separate bids"),
          ("0276-02-031_2025-03-05", "two companies share a rank; we count them as one joint bid"),
          ("0022-06-054_2025-09-04", "re-bid; the first letting was 2025-06-05"),
          ("0912-73-222_2026-05-06", "single bid; also a re-bid, first let 2025-07-02")]
ORDINARY = {"Construction": 7, "Maintenance": 6}


def draft(contract, day, why, raw=RAW):
    bidders, items = {}, {}
    for page in sorted(raw.glob("page_*.csv")):
        with open(page, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if (r["controlling_project_id_ccsj"] != contract or r["bid_rank_sequence_number"] == "EE"
                        or not r["project_actual_let_date"].startswith(day)):
                    continue
                name, seq = r["vendor_name"], r["bid_item_sequence_number"].split(".")[0]
                bidders[name] = {"bidder": name, "rank": int(r["bid_rank_sequence_number"]),
                                 "bid_total": r["bid_total_amount"]}
                line = items.setdefault(int(seq), {
                    "item": int(seq), "code": r["bid_code"], "description": r["bid_item_description"],
                    "unit": r["measurement_unit"], "quantity": r["bid_item_quantity"], "unit_prices": {}})
                line["unit_prices"][name] = r["bid_item_unit_price_amount"]
    order = sorted(bidders.values(), key=lambda b: b["rank"])
    for line in items.values():
        line["unit_prices"] = {b["bidder"]: line["unit_prices"][b["bidder"]] for b in order}
    return {"contract": contract, "let_date": day, "chosen_because": why, "confirmed_by_owner": None,
            "source": f"drafted from {raw.name}; not yet compared with TxDOT's official tabulation",
            "bidders": order, "items": [items[k] for k in sorted(items)]}


def write_sheet(golden, folder):
    """The same draft as a grid, easier to read beside the official tabulation."""
    path = folder / f"golden_{golden['contract']}.csv"
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        names = [b["bidder"] for b in golden["bidders"]]
        w.writerow(["item", "code", "description", "unit", "quantity"] + names)
        w.writerow(["", "", "RANK", "", ""] + [b["rank"] for b in golden["bidders"]])
        w.writerow(["", "", "BID TOTAL", "", ""] + [b["bid_total"] for b in golden["bidders"]])
        time = [i for i in golden["items"] if i["unit"] == TIME_UNIT]
        if time:                # the dashboard's totals include the time cost; the download's don't
            w.writerow(["", "", "TOTAL WITH TIME COST (our calculation)", "", ""] + [
                Decimal(b["bid_total"]) + sum(Decimal(i["quantity"]) * Decimal(i["unit_prices"][b["bidder"]])
                                              for i in time) for b in golden["bidders"]])
        for i in golden["items"]:
            w.writerow([i["item"], i["code"], i["description"], i["unit"], i["quantity"]]
                       + [i["unit_prices"][n] for n in names])
    return path


def spot_check(lettings, bids):
    low = bids[bids.low_bidder].drop_duplicates("letting_id").set_index("letting_id")
    let = lettings.set_index("letting_id")
    flags = [c for c in let if c.startswith("flag_")]
    plain = let[(let.bids >= 2) & ~let[flags].any(axis=1) & let.quarantined_because.isna()]
    golden = {f"{c}_{d}" for c, d in LETTINGS}
    order = sorted(set(plain.index) - golden - {k for k, _ in CHOSEN}, key=lambda k: hashlib.sha256(k.encode()).hexdigest())
    picks = list(CHOSEN)
    for work, n in ORDINARY.items():
        picks += [(k, "ordinary") for k in order if plain.work[k] == work][:n]
    return pd.DataFrame([{
        "contract": let.contract[k], "let_date": let.let_date[k], "work": let.work[k], "chosen_because": why,
        "our_winning_total": low.bid_total[k], "our_bidder_count": let.bids[k], "our_company_count": let.vendors[k],
        "bidtabs_winning_total": "", "bidtabs_bidder_count": "", "matches": "", "notes": ""}
        for k, why in picks])


def main():
    GOLDEN.mkdir(parents=True, exist_ok=True)
    (CHECKS / "texas").mkdir(parents=True, exist_ok=True)
    for (contract, day), why in LETTINGS.items():
        path = GOLDEN / f"{contract}_{day}.json"
        if not path.exists():
            path.write_text(json.dumps(draft(contract, day, why), indent=1) + "\n")
        print(f"{path}\n  {write_sheet(json.loads(path.read_text()), CHECKS / 'texas')}")
    text = {"bid_total": str, "contract": str}
    sheet = CHECKS / "bidtabs_spotcheck.csv"
    if sheet.exists():
        print(f"{sheet} already exists; not overwritten")
    else:
        spot_check(pd.read_csv(CLEAN / "lettings.csv.gz"), pd.read_csv(CLEAN / "bids.csv.gz", dtype=text)
                   ).to_csv(sheet, index=False)
        print(sheet)


if __name__ == "__main__":
    main()
