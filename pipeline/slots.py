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

DATA = Path(__file__).resolve().parent.parent / "site" / "chart-data" / "market"
FILES = {"summary": "summary.json", "quality": "quality.json", "queries": "queries.json"}
SLOT = re.compile(r"\{\{(\w+):([^|{}]+)\|(\w+)\}\}")
MINUS = "\u2212"


def load():
    return {name: json.loads((DATA / file).read_text()) for name, file in FILES.items()}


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


FORMATS = {
    "pct0": lambda v: signed(f"{100 * v:.0f}%"),
    "pct1": lambda v: signed(f"{100 * v:.1f}%"),
    "pct2": lambda v: signed(f"{100 * v:.2f}%"),
    "fall1": lambda v: f"{100 * abs(v):.1f}%",             # a fall, stated without its minus sign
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
    "date": long_date,
    "text": str,
}


def show(outputs, name, path, fmt):
    if fmt == "key":            # the field's own name, such as a year in a table of years
        lookup(outputs, name, path)
        return path.split(".")[-1]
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
