"""Puts figures from pipeline output files into page text, and marks each one so it can be traced.

A slot looks like {{summary:findings.riskier.median_return|pct1}}: the output file, the field and
the format. It becomes <span data-num="summary:findings.riskier.median_return|pct1">23.4%</span>,
which the tests and the numbers table read back.
"""
import json
import re
from datetime import date
from html import escape
from pathlib import Path

CHART_DATA = Path(__file__).resolve().parent.parent / "site" / "chart-data"
DATA = CHART_DATA / "market"
FILES = {"summary": "market/summary.json", "quality": "market/quality.json", "queries": "market/queries.json",
         "changes": "change-orders/summary.json", "pricing": "pricing/summary.json", "plan": "plan/summary.json",
         "workbook": "plan/workbook.json"}
SLOT = re.compile(r"\{\{(\w+):([^|{}]+)\|(\w+)\}\}")
MINUS = "\u2212"


def contact(fact_id):
    """An address from the facts file, where it has the date the owner approved it."""
    facts = json.loads((CHART_DATA.parent / "content" / "facts.json").read_text())["facts"]
    return next(f["figure"] for f in facts if f["id"] == fact_id)


def email_link():
    return "mailto:" + contact("contact_email")


def add_contacts(page):
    return page.replace("{{email_link}}", email_link()).replace("{{linkedin_link}}", contact("linkedin"))


def load():
    return {name: json.loads((CHART_DATA / file).read_text()) for name, file in FILES.items()}


def lookup(outputs, name, path):
    """Follow a dotted path. A list of stocks can be entered by ticker."""
    value = outputs[name]
    for key in path.split("."):
        if isinstance(value, list):
            value = (value[int(key)] if key.isdigit()
                     else next(row for row in value if row["ticker"] == key))
        else:
            value = value[key]
    return value


def signed(text):
    return text.replace("-", MINUS)


def long_date(value):
    d = date.fromisoformat(value)
    return f"{d:%b} {d.day}, {d.year}"


def money(value, digits, unit="", scale=1, plus=False):
    sign = MINUS if value < 0 else "+" if plus else ""
    return f"{sign}${abs(value) / scale:,.{digits}f}{unit}"


FORMATS = {
    "pct0": lambda v: signed(f"{100 * v:.0f}%"),
    "pct1": lambda v: signed(f"{100 * v:.1f}%"),
    "pct2": lambda v: signed(f"{100 * v:.2f}%"),
    "fall0": lambda v: f"{100 * abs(v):.0f}%",
    "fall1": lambda v: f"{100 * abs(v):.1f}%",             # a fall, stated without its minus sign
    "points1": lambda v: f"{100 * abs(v):.1f}",             # a miss, stated without its sign
    "points2": lambda v: f"{100 * v:.2f}",
    "points3": lambda v: f"{100 * v:.3f}",
    "rate1": lambda v: f"{v:.1f}",
    "rate2": lambda v: f"{v:.2f}%",
    "num2": lambda v: signed(f"{v:.2f}"),
    "ratio3": lambda v: f"{v:.3f}",
    "count": lambda v: f"{v:,}",
    "year": str,
    "raw": lambda v: signed(str(v)) if isinstance(v, (int, float)) else str(v),
    "dollars2": lambda v: f"${v:.2f}",
    "dollars0": lambda v: money(v, 0),
    "million1": lambda v: money(v, 1, " million", 1e6),
    "billion1": lambda v: money(v, 1, " billion", 1e9),
    "billion2": lambda v: money(v, 2, " billion", 1e9),
    "million0": lambda v: money(v, 0, " million", 1e6),
    "big": lambda v: money(v, 2, " billion", 1e9) if abs(v) >= 1e9 else money(v, 0, " million", 1e6),
    "size": lambda v: FORMATS["big"](abs(v)),                # an amount, stated without its minus sign
    "whole": lambda v: f"{v:g}",
    "plus_million": lambda v: money(v, 0, "M", 1e6, plus=True),
    "plus_pct1": lambda v: ("+" if v > 0 else "") + signed(f"{100 * v:.1f}%"),
    "about_size": lambda v: money(round(abs(v) / 1e7) * 1e7, 0, " million", 1e6),    # to the nearest $10 million, without its sign
    "about_million": lambda v: money(round(v / 1e7) * 1e7, 0, " million", 1e6),
    "about_plus": lambda v: money(round(v / 1e7) * 1e7, 0, "M", 1e6, plus=round(v / 1e7) != 0),
    "plus_pct0": lambda v: ("+" if v > 0 else "") + signed(f"{100 * v:.0f}%"),
    "date": long_date,
    "text": str,
}


def show(outputs, name, path, fmt):
    if fmt in ("key", "quarter"):       # the field's own name, such as a year in a table of years
        lookup(outputs, name, path)
        own = path.split(".")[-1]
        return own if fmt == "key" else f"{own[-1]}Q {own[:4]}"
    return FORMATS[fmt](lookup(outputs, name, path))


def fill(text, outputs):
    def one(match):
        name, path, fmt = match.groups()
        value = escape(show(outputs, name, path, fmt), quote=False)
        return f'<span data-num="{name}:{path}|{fmt}">{value}</span>'
    return SLOT.sub(one, text)


def fill_plain(text, outputs):
    """The same figures without markup, for attributes and for text stored in a data file."""
    return SLOT.sub(lambda m: show(outputs, *m.groups()), text)
