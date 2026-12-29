"""Lists every figure on a page with the output file, field and stored value it came from.

Run from the repository root:  python -m pipeline.numbers_table
Writes data/checks/numbers_<page>.csv, for the owner's review before a push. Never committed.
"""
import csv
import json
import re
from html import unescape

from pipeline import slots
from pipeline.build_home import FACTS, SITE

CHECKS = SITE.parent / "data" / "checks"
FIGURE = re.compile(r'<(t?span) data-(num|fact)="([^"]+)">(.*?)</\1>')


def rows(html):
    outputs, facts = slots.load(), {f["id"]: f for f in json.loads(FACTS.read_text())["facts"]}
    seen = {}
    for _, kind, ref, shown in FIGURE.findall(html):
        if kind == "fact":
            row = (unescape(shown), "content/facts.json", ref, facts[ref]["figure"])
        else:
            name, path, _ = re.fullmatch(r"(\w+):(.+)\|(\w+)", unescape(ref)).groups()
            stored = slots.lookup(outputs, name, path)
            if isinstance(stored, dict):            # a label, such as a year, that names a whole block
                stored = path.split(".")[-1]
            row = (unescape(shown), f"chart-data/{slots.FILES[name]}", path, stored)
        seen[row] = seen.get(row, 0) + 1
    return [(*row, times) for row, times in seen.items()]


if __name__ == "__main__":
    for page in ("index.html", "market-data.html", "change-orders.html", "pricing.html", "plan-vs-actual.html"):
        table = rows((SITE / page).read_text())
        path = CHECKS / f"numbers_{page.removesuffix('.html')}.csv"
        with open(path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["shown on page", "output file (in site/)", "field", "stored value", "times shown"])
            writer.writerows(table)
        print(f"{path.relative_to(SITE.parent)}: {len(table)} figures")
