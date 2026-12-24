"""Check that no Texas row was dropped or changed, without using the parser.

Run from the repository root:  python -m pipeline.verify_texas [saved_answer.json]

For every letting it compares three independent tallies (rows, total quantity, total unit price):
  server     data.texas.gov adds up its own rows; one small request, or an answer saved earlier
  raw files  the downloaded CSVs, read with Python's csv module
  clean      the tables parse_texas.py wrote, including removed and quarantined rows
It also compares every TxDOT field in the clean tables with the untouched table (preserve_texas.py).
Raw against clean tests the parser. Server against raw tests the download. Exits with an error if any
letting differs. Lettings only on the server are new since the download; ones only here have left the
feed's 24 months. Neither is an error.
"""
import csv
import gzip
import json
import os
import sys
from decimal import Decimal

import httpx

from pipeline.checks import OUT
from pipeline.fetch_texas import BASE, DATASET
from pipeline.parse_texas import OUT as CLEAN
from pipeline.parse_texas import RAW, ROW_TABLES
from pipeline.preserve_texas import SOURCE, fields_that_differ

LIMIT = 50_000


def tally(files):
    """{(contract, let date): (rows, total quantity, total unit price)}"""
    out = {}
    for path in files:
        with (gzip.open if path.suffix == ".gz" else open)(path, "rt", newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                key = r["controlling_project_id_ccsj"], r["project_actual_let_date"][:10]
                rows, quantity, price = out.get(key, (0, Decimal(0), Decimal(0)))
                out[key] = (rows + 1, quantity + Decimal(r["bid_item_quantity"] or 0),
                            price + Decimal(r["bid_item_unit_price_amount"] or 0))
    return out


def ask_server(client):
    where = "controlling_project_id_ccsj,project_actual_let_date"
    r = client.get(f"/resource/{DATASET}.json", params={
        "$select": "controlling_project_id_ccsj as c,project_actual_let_date as d,count(*) as n,"
                   "sum(bid_item_quantity) as q,sum(bid_item_unit_price_amount) as p",
        "$group": where, "$order": where, "$limit": LIMIT})
    r.raise_for_status()
    return r.json()


def from_server(answer):
    if len(answer) >= LIMIT:
        sys.exit(f"the server's answer has {len(answer):,} lettings and may be cut off")
    return {(x["c"], x["d"][:10]): (int(x["n"]), Decimal(x.get("q", "0")), Decimal(x.get("p", "0"))) for x in answer}


def differ(a, b, only_shared=False):
    keys = a.keys() & b.keys() if only_shared else a.keys() | b.keys()
    return sorted(k for k in keys if a.get(k) != b.get(k))


def main():
    if len(sys.argv) > 1:
        with open(sys.argv[1], encoding="utf-8") as f:
            answer = json.load(f)
    else:
        contact = os.environ.get("SEC_USER_AGENT") or sys.exit("SEC_USER_AGENT is not set (name and email)")
        with httpx.Client(base_url=BASE, headers={"User-Agent": f"portfolio-bid-data/0.1 ({contact})"},
                          timeout=120) as client:
            answer = ask_server(client)
    server = from_server(answer)
    raw = tally(sorted(RAW.glob("page_*.csv")))
    clean = tally([CLEAN / f"{name}.csv.gz" for name in ROW_TABLES])
    source = SOURCE / f"{RAW.name}.csv.gz"
    compared, changed, missing = fields_that_differ(source, [CLEAN / f"{name}.csv.gz" for name in ROW_TABLES])
    parser, download = differ(raw, clean), differ(server, raw, only_shared=True)
    shared = len(server.keys() & raw.keys())
    rows = {name: sum(v[0] for v in t.values()) for name, t in (("server", server), ("raw", raw), ("clean", clean))}
    result = {
        "rows": rows, "fields": {"rows_compared": compared, "rows_changed": changed, "rows_missing": missing}, "parser_differs": parser, "download_differs": download, "lettings_compared": shared,
        "new_on_server": sorted(server.keys() - raw.keys()), "left_the_server": sorted(raw.keys() - server.keys())}
    (OUT / "row_verification.json").write_text(json.dumps(result, indent=1) + "\n")
    print(f"{'FAIL' if changed or missing else 'PASS'}  fields: {compared:,} rows compared with the untouched table on "
          f"every TxDOT column; {changed:,} differ, {missing:,} missing")
    print(f"{'FAIL' if parser else 'PASS'}  parser: raw files {rows['raw']:,} rows, clean tables {rows['clean']:,}; "
          f"{len(parser)} of {len(raw):,} lettings differ {parser[:10] or ''}")
    print(f"{'FAIL' if download else 'PASS'}  download: {shared - len(download):,} of {shared:,} lettings equal the "
          f"server's own tally {download[:10] or ''}")
    print(f"      {len(result['new_on_server'])} new on the server, {len(result['left_the_server'])} no longer there")
    if changed or missing or parser or download or not shared:
        sys.exit("rows were dropped or changed, or TxDOT has corrected them since the download")


if __name__ == "__main__":
    main()
