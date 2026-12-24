"""Draft a golden file of six completed contracts for the owner to check against TxDOT's Excel files.

Run from the repository root:  python -m pipeline.completed_golden

The draft is read with a separate Excel reader (openpyxl), not with the pipeline's own, so a mistake there can't
hide in it. It counts only once the owner has compared it with the files and filled in "confirmed_by_owner". An
existing file is never overwritten.
"""
import csv
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import openpyxl

from pipeline.preserve_completed import RAW

GOLDEN = Path("tests/golden/txdot_completed/six_contracts.json")
SHEET = Path("data/checks/txdot_completed/golden_six_contracts.csv")
# contract: (file it should come from, columns as they're headed there, why it was chosen)
FIRST = ["C C S J", "DATE FINAL ESTIMATE PAID", "CONTRACT AWARD", "CHANGE ORDERS", None, "AMOUNT PAID"]
LATER = ["CCSJ", "DATE FINAL ESTIMATE PAID", "CONTRACT AWARD AMOUNT", "CHANGE ORDERS", None, "AMOUNT PAID"]
THIRD = [*LATER[:4], "CO BY THRD PRTY", "AMOUNT PAID"]
NEWEST = [*LATER[:3], "CHANGE ORDERS (CO)", "CO BY THRD PRTY", "AMOUNT PAID"]
CHOSEN = {
    "0005-05-102": ("030117", FIRST, "first layout; the ID is stored as 505102"),
    "0005-05-109": ("030119", LATER, "the columns start one to the right; the file's budget column has its sign reversed"),
    "0016-02-160": ("030120", LATER, "a file with hidden sheets and extra columns"),
    "2211-01-026": ("030124", THIRD, "on a hidden row, with newer change orders than the first-half file"),
    "0500-01-155": (None, None, "the award that differs from its bid by $0.04"),
    "0096-07-054": ("030126", NEWEST, "the newest file")}


def cents(value):
    return str(Decimal(repr(value)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def find(contract, name, headings):
    path = RAW / "txdot_completed" / f"sunset-completed-projects-{name}.xlsx"
    book = openpyxl.load_workbook(path, data_only=True)
    sheet = next(s for s in book.worksheets if s.sheet_state == "visible")
    where = None
    for number, row in enumerate(sheet.iter_rows(values_only=True), 1):
        if where is None:
            names = [" ".join(str(v).split()) for v in row]
            if "DISTRICT" in names:
                where = [None if h is None else names.index(h) for h in headings]
            continue
        if str(row[where[0]]) in (contract, contract.replace("-", "").lstrip("0")):
            _, day, award, changes, third, paid = (None if i is None else row[i] for i in where)
            return dict(contract=contract, file=path.name, row=number, final_date=day.date().isoformat(),
                        award=cents(award), change_orders=cents(changes),
                        third_party=None if third is None else cents(third), paid=cents(paid))
    return None


def draft():
    out = []
    for contract, (name, headings, why) in CHOSEN.items():
        tries = [(name, headings)] if name else [("030126", NEWEST), ("090125", THIRD), ("030125", THIRD)]
        found = next(f for f in (find(contract, *t) for t in tries) if f)
        award, changes, paid = (Decimal(found[k]) for k in ("award", "change_orders", "paid"))
        third = None if found["third_party"] is None else Decimal(found["third_party"])
        budgets = {"award": award, "award + third-party changes": None if third is None else award + third,
                   "award + all changes": award + changes}
        found["percent_over"] = {k: None if v is None else cents(float(100 * (paid - v) / v)) for k, v in budgets.items()}
        out.append(found | {"chosen_because": why})
    return {"confirmed_by_owner": None, "source": "drafted from TxDOT's Excel files; not yet compared by the owner",
            "contracts": out}


def main():
    if GOLDEN.exists():
        print(f"{GOLDEN} already exists; not overwritten")
    else:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(draft(), indent=2) + "\n")
    golden = json.loads(GOLDEN.read_text())
    with open(SHEET, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["file", "row", "contract", "final date", "award", "net change orders", "third-party changes",
                      "amount paid", "matches Excel? (you fill in)", "chosen because"])
        for c in golden["contracts"]:
            out.writerow([c["file"], c["row"], c["contract"], c["final_date"], c["award"], c["change_orders"],
                          c["third_party"] or "no column", c["paid"], "", c["chosen_because"]])
    print(f"wrote {SHEET}")


if __name__ == "__main__":
    main()
