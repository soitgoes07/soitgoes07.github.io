"""Read the FP&A case study's figures from the untouched SEC tables. No network, no rounding.

Run by python -m pipeline.checks_fpa, which writes the tables to data/clean/sec_fpa/ only if the load isn't stopped.

figures      every number or phrase taken from a filing, with its place there and its text exactly as printed
scorecard    Sherwin-Williams' January profit range and result, by year (2021's range divided by three for the split)
splits       PPG's sales change by segment and period: each part as printed, and in dollars with its rounding range
A label or layout the parser doesn't know stops the load. Nothing is guessed.
"""
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pandas as pd

from pipeline.parse_texas import ParseError
from pipeline.preserve_fpa import read

OUT = Path("data/clean/sec_fpa")
YEARS = range(2019, 2026)
SPLIT, SPLIT_YEAR = Decimal(3), 2021            # three-for-one in 2021, after that January's plan
SEGMENTS = ("Global Architectural Coatings", "Performance Coatings", "Industrial Coatings")
COMPANY = "PPG total"
PARTS = ("volume", "price", "currency", "deals")
HALF = Decimal("0.5")
# The January 2019 release words these two lines differently from every later one.
ADJUSTED = ("Adjusted diluted net income per",
            "Diluted net income per share excluding acquisition-related costs and other non-operating expenses")
SUBTOTALS = ("Total", "Other non-operating expenses")
FIGURES = ["company", "kind", "period", "line", "as_printed", "value", "file", "block", "table", "row", "label"]


def tidy(text):
    return " ".join(text.split())


def number(text):
    """A printed number: (3) is minus three, and a dash is zero."""
    t = re.sub(r"[\s$,%+)]", "", text)
    if t in ("—", "–"):
        return Decimal(0)
    if not re.fullmatch(r"[(-]?(\d+\.?\d*|\.\d+)", t):
        raise ParseError(f"not a number: {text!r}")
    return Decimal(t.replace("(", "-"))


def is_number(text):
    try:
        number(text)
    except ParseError:
        return False
    return True


class Filing:
    """One untouched table, with its rows of cells and its paragraphs."""

    def __init__(self, table, filing):
        self.about, self.file = filing, filing["file"]
        self.blocks = read(table)
        self.text = [b for b in self.blocks if not b["table"]]
        rows = defaultdict(list)
        for b in self.blocks:
            if b["table"]:
                rows[int(b["table"]), int(b["row"])].append(b)
        self.rows = sorted(rows.items())

    def figure(self, kind, period, line, cell, printed=None, value=None, label=""):
        printed = cell["text"] if printed is None else printed
        return dict(company=self.about["company"], kind=kind, period=str(period), line=line, as_printed=printed,
                    value=number(printed) if value is None else value, file=self.file, block=int(cell["block"]),
                    table=cell["table"], row=cell["row"], label=label)

    def one(self, pattern, what):
        """The single paragraph match for a pattern. None or several stops the load."""
        found = [(b, m) for b in self.text for m in re.finditer(pattern, b["text"])]
        if len(found) != 1:
            raise ParseError(f"{self.file}: {len(found)} matches for {what}, expected 1")
        return found[0]


def span(cell):
    start = int(cell["position"])
    return start, start + int(cell["span"]) - 1


def heading(headers, cell):
    """The text of every heading above a cell, top to bottom."""
    a, b = span(cell)
    above = [tidy(h["text"]) for h in headers if span(h)[0] <= b and a <= span(h)[1]]
    return tidy(" ".join(above)).replace("- ", "-")


def with_headings(rows):
    """(row, its headings) for every row that has a label in the first column."""
    headers, last, in_data = [], None, False
    for (table, _), cells in rows:
        if table != last:
            headers, last, in_data = [], table, False
        if int(cells[0]["column"]) == 1 and not re.match(r"\(?(thousands|millions|in millions)", tidy(cells[0]["text"]), re.I):
            in_data = True
            yield cells, headers
        else:
            headers = cells if in_data else headers + cells
            in_data = False


# ---- Sherwin-Williams ----

def profit(filing):
    """Every line from reported to adjusted profit per share, for each full year and each end of the January range."""
    out, open_table = [], None
    for cells, headers in with_headings(filing.rows):
        label = tidy(cells[0]["text"])
        if re.match(r"Diluted net income per (common )?share$", label) and any(
                "Year Ended" in heading(headers, c) for c in cells[1:]):
            open_table, line = cells[0]["table"], "reported"
            start = len(out)
        elif open_table is None:
            continue
        elif cells[0]["table"] != open_table:
            open_table = None               # an ordinary income statement: it has no adjusted line
            del out[start:]
            continue
        else:
            line = "adjusted" if label.startswith(ADJUSTED) else "subtotal" if label.startswith(SUBTOTALS) else "adjustment"
        for c in cells[1:]:
            if not is_number(c["text"]):
                continue
            above = heading(headers, c)
            year = re.search(r"December 31, (\d{4})", above)
            if not year or "Three Months" in above or re.search(r"Pre-Tax|Effect", above):
                continue
            end = re.search(r"\b(Low|High)$", above)
            kind = f"profit plan {end[1].lower()}" if end else "profit"
            out.append(filing.figure(kind, year[1], line, c, label=label))
        if line == "adjusted":
            open_table = None
    if open_table:
        del out[start:]
    return out


def range_in_text(filing):
    """The full-year ranges in the release's own sentences."""
    money = r"\$(\d*\.\d+)"
    pattern = (r"(?i)(adjusted\s+)?diluted\s+net\s+income\s+per\s+share\s+(?:for\s+\d{4}\s+)?(?:guidance\s+)?"
               r"(?:(?:will|is\s+expected\s+to|to)\s+be\s+)?(?:in\s+the\s+range\s+)?of\s+" + money + r"\s+(?:to|-|–)\s+" + money)
    out, starts, whole = [], [], ""
    for b in filing.text:                   # joined, because a page break can fall inside a sentence
        starts.append((len(whole), b))
        whole += b["text"] + "\n"
    for m in re.finditer(pattern, whole):
        for end, i in (("low", 2), ("high", 3)):
            b = [b for at, b in starts if at <= m.start(i)][-1]
            out.append(filing.figure(f"profit plan {end}, in words", filing.about["plan_year"],
                                     "adjusted" if m[1] else "reported", b, printed=f"${m[i]}", label=tidy(m[0])))
    return out


def sales_plan(filing):
    """The full-year sales plan, in the company's words."""
    year = filing.about["plan_year"]
    b, m = filing.one(rf"[Ff]or\s+the\s+full[\s-]year\s+{year},[^.]*?\b([Nn]et\s+sales\s+(?:to|will)\s+.*?)"
                      rf"(?=\s+compared\s+to|\s+from\s+{year - 1}|\s+with\s|\.\s)", f"the {year} sales plan")
    return [filing.figure("sales plan", year, "words", b, printed=m[0], value="", label="paragraph")]


def sales(filing):
    """Full-year net sales from the income statement, this year and last."""
    out = []
    units = [(int(b["block"]), b["text"].lower()) for b in filing.blocks if re.search(r"(thousands|millions)[^)]*per share data", tidy(b["text"].lower()))]
    income = {c[0]["table"] for _, c in filing.rows if tidy(c[0]["text"]).startswith("Cost of goods sold")}
    for cells, headers in with_headings(filing.rows):
        if tidy(cells[0]["text"]) != "Net sales" or cells[0]["table"] not in income:
            continue
        unit = [text for at, text in units if at < int(cells[0]["block"])]
        if not unit or ("thousands" in unit[-1]) == ("millions" in unit[-1]):
            raise ParseError(f"{filing.file}: the income statement's units aren't clear")
        scale = 1000 if "thousands" in unit[-1] else 1
        for c in cells[1:]:
            above = heading(headers, c)
            year = re.search(r"(20\d\d)", above)
            if is_number(c["text"]) and "Year" in above and "Three Months" not in above and year:
                out.append(filing.figure("sales", year[1], "net sales, $ millions", c, value=number(c["text"]) / scale,
                                         label="Net sales"))
    return out


def january(filing):
    return profit(filing) + range_in_text(filing) + sales_plan(filing) + sales(filing)


def split_notice(filing):
    cell = next((b for b in filing.blocks if "Completed a three-for-one stock split" in tidy(b["text"])), None)
    if cell is None:
        raise ParseError(f"{filing.file}: the three-for-one stock split isn't mentioned")
    return [filing.figure("stock split", SPLIT_YEAR, "shares for one", cell, printed="three-for-one", value=SPLIT)]


# ---- PPG ----

def part_of(label):
    kinds = {"volume": "volume", "selling price": "price", "currency": "currency", "divestiture": "deals",
             "acquisition": "deals"}
    found = {part for words, part in kinds.items() if words in label.lower()}
    if len(found) != 1:
        raise ParseError(f"PPG lists a part we don't know: {label!r}")
    return found.pop()


def quarter(filing):
    """Each segment's sales and parts, and the company's sales, from one quarterly release."""
    period = filing.about["period"]
    asked = f"{period[-1]}Q {period[:4]}"
    before = f"{period[-1]}Q {int(period[:4]) - 1}"
    out = []
    starts = [(int(b["block"]), s) for b in filing.text for s in SEGMENTS
              if tidy(b["text"]).lower() == f"{s} segment".lower()]
    if [s for _, s in starts] != list(SEGMENTS):
        raise ParseError(f"{filing.file}: segment headings are {starts}")
    ends = [n for n, _ in starts[1:]] + [next(int(b["block"]) for b in filing.text if int(b["block"]) > starts[-1][0]
                                             and tidy(b["text"]) in ("Outlook", f"Full-Year {period[:4]} Financial Results"))]
    places = [(0, starts[0][0], COMPANY)] + [(n, end, s) for (n, s), end in zip(starts, ends)]
    for first, last, who in places:
        rows = [cells for _, cells in filing.rows if first < int(cells[0]["block"]) < last]
        top = [tidy(c["text"]) for c in rows[0]]
        if not top[0].startswith("$ in millions") or top[1:3] != [asked, before]:
            raise ParseError(f"{filing.file}: {who} table starts {top}")
        name = tidy(rows[1][0]["text"])
        if not name.startswith("Net sales"):
            raise ParseError(f"{filing.file}: {who} has no net sales row")
        for c, when in zip(rows[1][1:3], (period, f"{int(period[:4]) - 1}{period[4:]}")):
            out.append(filing.figure("sales", when, who, c, label=name))
        if who == COMPANY:
            continue
        for cells in rows[2:]:
            label = tidy(cells[0]["text"])
            if label.startswith("Segment income"):
                break
            if len(cells) != 2:
                raise ParseError(f"{filing.file}: {who} {label} has {len(cells) - 1} values")
            out.append(filing.figure(f"part: {part_of(label)}", period, who, cells[1], label=label))
        else:
            raise ParseError(f"{filing.file}: {who} never reaches segment income")
    return out


def bullets(filing, year, who, after):
    """The '● Higher selling prices (+1%)' lines under a sentence that starts a sales explanation."""
    out = []
    for b in (b for b in filing.text if int(b["block"]) > after):
        text = tidy(b["text"])
        if text.startswith("●"):
            m = re.fullmatch(r"● (.+?) \(([+-]\d+%)\)", text)
            if not m:
                raise ParseError(f"{filing.file}: {who} bullet not understood: {text!r}")
            out.append(filing.figure(f"part: {part_of(m[1])}", year, who, b, printed=m[2], label=m[1]))
        elif text != "Partially offset by:" and "ANNUAL REPORT AND FORM 10-K" not in text:
            return out


def annual(filing):
    """The 10-K: full-year sales and parts for each segment and the whole company."""
    year = filing.about["year"]
    out = []
    first = int(filing.one(r"^\s*Performance of Reportable Business Segments\s*$", "the segment section")[0]["block"])
    for who in SEGMENTS:
        start = next(int(b["block"]) for b in filing.text if int(b["block"]) > first and tidy(b["text"]) == who)
        cells = next(c for _, c in filing.rows if int(c[0]["block"]) > start and tidy(c[0]["text"]) == "Net sales")
        head = filing.one(rf"^\s*{who}\s+(?:segment\s+)?net\s+sales\s+(?:in|de)creased\s+due\s+to\s+the\s+following:", who)[0]
        for c, when in zip(cells[1:3], (year, year - 1)):
            out.append(filing.figure("sales", when, who, c, label="Net sales"))
        out += bullets(filing, year, who, int(head["block"]))
        first = start
    head = filing.one(r"^\s*Net\s+sales\s+(?:in|de)creased\s+\$\d+\s+million\s+due\s+to\s+the\s+following:", COMPANY)[0]
    cells = [c for _, c in filing.rows if int(c[0]["block"]) < int(head["block"]) and tidy(c[0]["text"]) == "Total"][-1]
    for c, when in zip(cells[1:3], (year, year - 1)):
        out.append(filing.figure("sales", when, COMPANY, c, label="Total"))
    return out + bullets(filing, year, COMPANY, int(head["block"]))


def ppg_plan(filing):
    year = filing.about["plan_year"]
    b, m = filing.one(rf"adjusted earnings per share for the full year {year} will be in the range of "
                      r"(\$\d+\.\d+) to (\$\d+\.\d+)", f"the {year} profit plan")
    w, words = filing.one(r"organic sales growth of [^,.]*? for the year", f"the {year} sales plan")
    return [filing.figure("profit plan low", year, "adjusted", b, printed=m[1], label="paragraph"),
            filing.figure("profit plan high", year, "adjusted", b, printed=m[2], label="paragraph"),
            filing.figure("sales plan", year, "words", w, printed=words[0], value="", label="paragraph")]


def ppg_result(filing):
    """The year-end release also has the year's adjusted profit and organic sales growth."""
    year = filing.about["period"][:4]
    out = []
    for (table, row), cells in filing.rows:
        top = [tidy(c["text"]) for c in cells]
        if top[1:3] == [year, str(int(year) - 1)] and top[0] == "$ in millions, except EPS":
            line = next(c for (t, r), c in filing.rows if t == table and r > row
                        and tidy(c[0]["text"]).startswith("Adjusted EPS"))
            out.append(filing.figure("profit", year, "adjusted", line[1], label=tidy(line[0]["text"])))
    b, m = filing.one(r"For the full year, we [^.]*? resulting in (\d+%) organic sales growth", "organic growth")
    if len(out) != 1:
        raise ParseError(f"{filing.file}: {len(out)} full-year tables")
    return out + [filing.figure("organic sales growth, %", year, "result", b, printed=m[1], label=tidy(m[0]))]


# ---- everything ----

READERS = {"january": january, "split": split_notice, "quarter": quarter, "annual": annual, "ppg_plan": ppg_plan}


def figures(preserved):
    out = []
    for table, _, filing in preserved:
        if filing["kind"] in READERS:
            page = Filing(table, filing)
            out += READERS[filing["kind"]](page)
            if filing.get("period") == "2025Q4":
                out += ppg_result(page)
    return pd.DataFrame(out, columns=FIGURES)


def pick(rows, **where):
    for column, value in where.items():
        rows = rows[rows[column] == value]
    if len(rows) != 1:
        raise ParseError(f"{len(rows)} figures for {where}, expected 1")
    return rows.iloc[0]


def january_file(listed, year):
    return next(f["file"] for f in listed if f["kind"] == "january" and f["plan_year"] == year)


def scorecard(f, listed):
    """The January range against the result, for reported and adjusted profit. Results aren't rounded first."""
    out = []
    for measure in ("adjusted", "reported"):
        for year in YEARS:
            plan, after = january_file(listed, year), january_file(listed, year + 1)
            low, high = (pick(f, file=plan, kind=f"profit plan {end}", period=str(year), line=measure) for end in ("low", "high"))
            result = pick(f, file=after, kind="profit", period=str(year), line=measure)
            divide = SPLIT if year == SPLIT_YEAR else Decimal(1)
            a, b, r = low.value / divide, high.value / divide, result.value
            middle = (a + b) / 2
            out.append(dict(year=year, measure=measure, plan_file=plan, result_file=after, plan_low_printed=low.as_printed,
                            plan_high_printed=high.as_printed, result_printed=result.as_printed, split_divisor=divide,
                            plan_low=a, plan_high=b, result=r, verdict="above" if r > b else "below" if r < a else "inside",
                            plan_middle=middle, miss=r - middle, miss_percent=100 * (r - middle) / middle))
    return pd.DataFrame(out)


def splits(f):
    """PPG's parts in dollars: the printed percentage times last year's sales, give or take half a point."""
    parts = f[f.kind.str.startswith("part: ")]
    out = []
    for (file, period, who), rows in parts.groupby(["file", "period", "line"], sort=False):
        year = int(period[:4])
        sold = pick(f, file=file, kind="sales", period=period, line=who).value
        before = pick(f, file=file, kind="sales", period=f"{year - 1}{period[4:]}", line=who).value
        base = dict(file=file, period=period, segment=who, sales=sold, prior_sales=before)
        found = {}
        for part in PARTS:
            some = rows[rows.kind == f"part: {part}"]
            if len(some) > 1:
                raise ParseError(f"{file}: {who} lists {part} {len(some)} times")
            if some.empty:
                out.append(base | dict(part=part, listed="not listed", as_printed="", percent=None, dollars=None,
                                       dollars_low=None, dollars_high=None))
                continue
            r = some.iloc[0]
            found[part] = r.value
            low, mid, high = (before * p / 100 for p in (r.value - HALF, r.value, r.value + HALF))
            out.append(base | dict(part=part, listed="listed", as_printed=r.as_printed, percent=r.value, dollars=mid,
                                   dollars_low=low, dollars_high=high))
        change = 100 * (sold - before) / before
        out.append(base | dict(part="rounding and other", listed="calculated", as_printed="",
                               percent=change - sum(found.values()), dollars=sold - before - sum(before * p / 100 for p in found.values()),
                               dollars_low=None, dollars_high=None))
    return pd.DataFrame(out)


def clean(preserved):
    f = figures(preserved)
    return {"figures": f, "scorecard": scorecard(f, [x for _, _, x in preserved]), "splits": splits(f)}


def write(tables, out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    for name, t in tables.items():
        t.to_csv(out / f"{name}.csv.gz", index=False, compression={"method": "gzip", "mtime": 0})
