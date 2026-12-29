"""Write the plan-vs-actual workbook's formulas from site/chart-data/plan/summary.json.

pipeline/fpa_excel.py runs this, has Excel recalculate the file, and compares every formula's result with the
expected value recorded here, which Python works out on its own. Typed numbers appear only on Inputs and Assumptions.
"""
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal
from statistics import median

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as letter
from openpyxl.worksheet.datavalidation import DataValidation

from pipeline import fpa_forecast as ff
from pipeline import parse_fpa as pf
from pipeline.fpa_data import OUT as SUMMARY

TABS = ["Read me", "Inputs", "Assumptions", "Plan vs actual", "Sales drivers", "Forecast", "Sensitivity", "Checks"]
SEGMENTS, COMPANY = list(pf.SEGMENTS), pf.COMPANY
PARTS = {"units": "Volume", "price": "Price", "currency": "Currency", "deals": "Acquisitions and divestitures"}
PLAIN = {"units": "volume"}                              # the name each part has in fpa_forecast
QUARTERS = ff.quarters("2025Q1", "2026Q3")
CASES = {"Base": "base", "Upside": "upside", "Downside": "downside"}
ACCENT, SOFT, EDIT = "8A4B08", "F6EDE3", "FFF7CC"
BLUE, GREEN, BLACK, GRAY = "0000FF", "007A33", "1D2733", "52606D"
MONEY, CHANGE, SHARE = '#,##0.0;(#,##0.0);"-"', '+#,##0.0;-#,##0.0;"-"', "$0.00"
PCT, PCT1, MISS = '+0.0%;-0.0%;0.0%', "0.0%", '+$0.00;-$0.00;$0.00'
THIN = Side(style="thin", color="D5DBE1")


def show(quarter):
    return f"{quarter[-1]}Q {quarter[:4]}"


def made_on(summary):
    day = date.fromisoformat(summary["forecast"]["made_on"])
    return f"{day:%B} {day.day}, {day.year}"


class Model:
    """The workbook, plus what every formula should come to."""

    def __init__(self, summary, case="Base", overrides=None):
        self.s, self.case, self.overrides = summary, case, overrides or {}
        self.wb, self.expected, self.at = Workbook(), {}, {}
        self.wb.remove(self.wb.active)
        self.sheets = {n: self.wb.create_sheet(n) for n in TABS}
        self.checks = []                    # (group, what, left, right, limit, wording, expected left, right, limit)

    # ---- writing cells ----

    def style(self, c, color=BLACK, bold=False, fmt=None, fill=None, wrap=False, size=10, italic=False, align=None):
        c.font = Font(name="Arial", size=size, bold=bold, color=color, italic=italic)
        if fmt:
            c.number_format = fmt
        if fill:
            c.fill = PatternFill("solid", fgColor=fill)
        c.alignment = Alignment(wrap_text=wrap, vertical="top", horizontal=align)
        return c

    def text(self, tab, cell, value, **look):
        c = self.sheets[tab][cell]
        c.value = value
        c.data_type = "s"                   # so a printed "-3%" or "+2%" is never read as a formula
        return self.style(c, **look)

    def typed(self, tab, cell, value, fmt=None, **look):
        self.sheets[tab][cell] = value
        return self.style(self.sheets[tab][cell], color=BLUE, fmt=fmt, **look)

    def calc(self, tab, cell, formula, expected, fmt=None, **look):
        self.sheets[tab][cell] = "=" + formula
        self.expected[tab, cell] = expected
        look.setdefault("color", GREEN if "!" in formula else BLACK)
        return self.style(self.sheets[tab][cell], fmt=fmt, **look)

    def title(self, tab, text, note):
        self.text(tab, "A1", text, bold=True, size=14, color=ACCENT)
        self.text(tab, "A2", note, color=GRAY)
        self.sheets[tab].sheet_view.showGridLines = False

    def head(self, tab, row, names, first=1):
        words = {"Company", "What", "Line or segment", "Unit", "As printed", "Filing", "Filed", "Where in the filing", "Link", "Part",
                 "How it's calculated", "Measure", "What the company said in January", "What's compared"}
        for i, n in enumerate(names):
            c = self.text(tab, f"{letter(first + i)}{row}", n, bold=True, fill=SOFT, wrap=n != "What the company said in January",
                          align="left" if i == 0 or n in words else "center")
            c.border = Border(bottom=THIN)

    def section(self, tab, row, text):
        self.text(tab, f"A{row}", text, bold=True, size=11, color=ACCENT)

    def widths(self, tab, *sizes):
        for i, w in enumerate(sizes, 1):
            self.sheets[tab].column_dimensions[letter(i)].width = w

    def ref(self, *key):
        return f"Inputs!$F${self.at[key]}"

    def value(self, *key):
        return self.values[key]

    # ---- the tabs ----

    def inputs(self):
        tab = "Inputs"
        self.title(tab, "Inputs", "Every figure taken from a filing, in blue, beside its text exactly as printed. The rest of the workbook links here.")
        self.head(tab, 4, ["ID", "Company", "What", "Period", "Line or segment", "Value", "Unit", "As printed", "Filing", "Filed", "Where in the filing", "Link"])
        self.values, self.lines = {}, defaultdict(list)
        order = ["profit plan low", "profit plan high", "profit"]
        rows = [("Sherwin-Williams", x) for x in sorted(self.s["figures"]["shw"], key=lambda x: (order.index(x["kind"]) if x["kind"] in order else 9))]
        rows += [("PPG", x) for x in self.s["figures"]["ppg"]]
        what = {"profit plan low": "January profit plan, bottom of range", "profit plan high": "January profit plan, top of range",
                "profit": "Profit per share, result", "sales": "Net sales", "sales plan": "Sales plan, in the company's words",
                "tagged sales": "Net sales, tagged for the SEC", "tagged profit": "Profit per share, tagged for the SEC",
                "stock split": "Stock split", "organic sales growth, %": "Organic sales growth, result",
                **{f"part: {k}": f"Part of the sales change: {v.lower()}" for k, v in PARTS.items()}}
        line = {"adjustment": "adjustment", "words": "sales", "net sales, $ millions": "company", "shares for one": "new shares for each old one"}
        for r, (company, x) in enumerate(rows, 5):
            source = self.s["sources"][x["file"]]
            for c, v in zip("ABCDE", (f"IN-{r - 4:03}", company, what[x["kind"]], show(x["period"]) if "Q" in x["period"] else x["period"], line.get(x["line"], x["line"]))):
                self.text(tab, f"{c}{r}", v)
            if x["value"] is not None:
                self.typed(tab, f"F{r}", x["value"], {"%": "0%", "$ millions": "#,##0.0"}.get(x["unit"], "0.00"))
            for c, v in zip("GHIJK", (x["unit"], x["printed"], source["title"], source["filed"] or "running file", x["where"])):
                self.text(tab, f"{c}{r}", v)
            link = self.text(tab, f"L{r}", source["url"], color=BLUE)
            link.hyperlink = source["url"]
            self.style(link, color=BLUE)
            key = (x["file"], x["kind"], x["period"], x["line"])
            if x["line"] == "adjustment":
                self.lines[key].append((r, x["value"]))
            elif key in self.at:
                raise ValueError(f"two figures for {key}")
            else:
                self.at[key], self.values[key] = r, x["value"]
        ws = self.sheets[tab]
        ws.freeze_panes, ws.auto_filter.ref = "F5", f"A4:L{4 + len(rows)}"
        self.widths(tab, 9, 17, 40, 9, 30, 11, 13, 24, 40, 12, 58, 40)

    def quarter_file(self, q):
        return f"fpa_ppg_{q[-1]}q{q[:4]}.htm"

    def point(self, seg, part, q):
        """The Inputs key for a listed part, or None."""
        key = (self.quarter_file(q), f"part: {part}", q, seg)
        return key if key in self.at else None

    def assumptions(self):
        tab = "Assumptions"
        self.title(tab, "Assumptions", "My choices. Change the yellow cells; everything else follows.")
        self.section(tab, 4, "1. Pick a case")
        self.text(tab, "A5", "Case")
        self.typed(tab, "B5", self.case, bold=True, fill=EDIT)
        ws = self.sheets[tab]
        pick = DataValidation(type="list", formula1='"Base,Upside,Downside"', allow_blank=False, showErrorMessage=True,
                              errorTitle="Pick a case", error="Choose Base, Upside or Downside.")
        ws.add_data_validation(pick)
        pick.add("B5")
        self.text(tab, "A6", "Direction of the typical move")
        self.calc(tab, "B6", 'IF(B5="Upside",1,IF(B5="Downside",-1,0))', ff.CASES[CASES[self.case]], "0")
        self.text(tab, "C5", "Upside and Downside move price and volume by that segment's typical change from one quarter to the next.", color=GRAY)

        self.section(tab, 8, f"2. Fourth-quarter 2026 rates, against the fourth quarter of 2025")
        self.head(tab, 9, ["Segment", "Part", "Calculated", "Your number (optional)", "Used", "Typical move", "How it's calculated"])
        first = 28                          # where the quarterly history starts
        self.h = ff.history(self.frame)
        self.driver, self.hist = {}, {}
        for i, seg in enumerate(SEGMENTS):
            chosen = {PLAIN.get(p, p): Decimal(str(v)) * 100 for (s, p), v in self.overrides.items() if s == seg}
            parts = ff.drivers(self.h[seg], ff.TARGET, chosen)
            for j, part in enumerate(PARTS):
                r, hr = 10 + 4 * i + j, first + 4 * i + j
                d, moving = parts[PLAIN.get(part, part)], part in ("units", "price")
                self.driver[seg, part], self.hist[seg, part] = r, hr
                self.text(tab, f"A{r}", seg)
                self.text(tab, f"B{r}", PARTS[part])
                self.calc(tab, f"C{r}", f"J{hr}" if moving else f"IF(ISNUMBER(I{hr}),I{hr},0)", d["rate"] / 100, PCT)
                self.typed(tab, f"D{r}", self.overrides.get((seg, part)), PCT, fill=EDIT)
                self.calc(tab, f"E{r}", f"IF(ISNUMBER(D{r}),D{r},C{r})", d["used"] / 100, PCT, bold=True)
                if moving:
                    self.calc(tab, f"F{r}", f"Q{hr}", d["step"] / 100, PCT1)
                else:
                    self.typed(tab, f"F{r}", 0, PCT1)
                self.text(tab, f"G{r}", "Average of the last three quarters" if moving else "Same as 3Q 2026" if d["listed"]
                          else "PPG didn't list it in 3Q 2026, so the forecast assumes none", color=GRAY)
        self.section(tab, 25, "3. The quarters behind those rates")
        self.text(tab, "A26", "Each part of the change in sales from a year earlier, as PPG printed it. PPG rounds to whole percentages. "
                              "A part PPG leaves out is marked not listed. It isn't the same as zero.", color=GRAY)
        self.head(tab, 27, ["Segment", "Part", *map(show, QUARTERS), "Average, last three",
                            *[f"Change into {show(q)}" for q in QUARTERS[1:]], "Typical change (median)"])
        for (seg, part), r in self.hist.items():
            self.text(tab, f"A{r}", seg)
            self.text(tab, f"B{r}", PARTS[part])
            values = []
            for c, q in zip("CDEFGHI", QUARTERS):
                key = self.point(seg, part, q)
                if key:
                    self.calc(tab, f"{c}{r}", self.ref(*key), self.value(*key), "+0%;-0%;0%")
                    values.append(Decimal(str(self.value(*key))))
                else:
                    self.text(tab, f"{c}{r}", "not listed", color=GRAY, align="right")
            if part in ("units", "price"):
                self.calc(tab, f"J{r}", f"AVERAGE(G{r}:I{r})", sum(values[-3:]) / 3, PCT)
                moves = [abs(b - a) for a, b in zip(values, values[1:])]
                for c, a, b, m in zip("KLMNOP", "CDEFGH", "DEFGHI", moves):
                    self.calc(tab, f"{c}{r}", f"ABS({b}{r}-{a}{r})", m, PCT1)
                self.calc(tab, f"Q{r}", f"MEDIAN(K{r}:P{r})", median(moves), PCT1)
        self.section(tab, 41, "4. Limits for the checks")
        for r, (what, v, fmt, why) in enumerate([
                ("Rounding in each PPG percentage", 0.005, "0.0%", "Printed to whole percentages, so each can be off by half a point"),
                ("Rounding in each PPG sales figure, $ millions", 0.5, "0.0", "Printed to $1 million"),
                ("Rounding in each per-share line, $", 0.005, "0.000", "Printed to the cent"),
                ("Allowed after the 2021 stock split, $", 0.01, "0.00", "2020's result divided by three and rounded")], 42):
            self.text(tab, f"A{r}", what)
            self.typed(tab, f"B{r}", v, fmt)
            self.text(tab, f"C{r}", why, color=GRAY)
        self.widths(tab, 44, 30, 12, 13, 12, 12, 12, 12, 12, 12, *[12] * 6, 13)

    def january(self, year):
        return next(x for x in self.s["sources"] if x.startswith(f"fpa_shw_{year}-01"))

    def plan_vs_actual(self):
        tab = "Plan vs actual"
        self.title(tab, "Plan vs actual: Sherwin-Williams, 2019 to 2025", "The profit range given each January, against what the year came to. Dollars per share.")
        split = ("fpa_shw_2021-04-27.htm", "stock split", "2021", "shares for one")
        self.block = {}
        row = 4
        for measure, note in (("adjusted", "Adjusted profit leaves out costs the company names, such as amortization. What it leaves out changes from year to year."),
                              ("reported", "Reported profit follows accounting rules and leaves nothing out.")):
            self.section(tab, row, f"{measure.capitalize()} profit per share")
            self.text(tab, f"A{row + 1}", note, color=GRAY)
            self.head(tab, row + 2, ["Year", "Plan, bottom, as printed", "Plan, top, as printed", "Divide by (stock split)", "Plan, bottom", "Plan, top", "Middle",
                                     "Result", "Miss from the middle", "Miss, %", "Size of miss", "Verdict"])
            first, sizes, verdicts = row + 3, [], []
            for r, year in enumerate(pf.YEARS, first):
                plan, after = self.january(year), self.january(year + 1)
                keys = [(plan, f"profit plan {e}", str(year), measure) for e in ("low", "high")] + [(after, "profit", str(year), measure)]
                low, high, result = (self.value(*k) for k in keys)
                n = 3 if year == 2021 else 1
                a, b = low / n, high / n
                mid = (a + b) / 2
                miss, verdict = result - mid, "above" if result > b else "below" if result < a else "inside"
                sizes.append(abs(miss / mid))
                verdicts.append(verdict)
                self.calc(tab, f"A{r}", f"VALUE(Inputs!$D${self.at[keys[0]]})", year, "0", align="left")
                self.calc(tab, f"B{r}", self.ref(*keys[0]), low, SHARE)
                self.calc(tab, f"C{r}", self.ref(*keys[1]), high, SHARE)
                self.calc(tab, f"D{r}", f"IF(A{r}=VALUE(Inputs!$D${self.at[split]}),{self.ref(*split)},1)", n, "0")
                self.calc(tab, f"E{r}", f"B{r}/D{r}", a, SHARE)
                self.calc(tab, f"F{r}", f"C{r}/D{r}", b, SHARE)
                self.calc(tab, f"G{r}", f"AVERAGE(E{r}:F{r})", mid, SHARE)
                self.calc(tab, f"H{r}", self.ref(*keys[2]), result, SHARE, bold=True)
                self.calc(tab, f"I{r}", f"H{r}-G{r}", miss, MISS)
                self.calc(tab, f"J{r}", f"I{r}/G{r}", miss / mid, PCT)
                self.calc(tab, f"K{r}", f"ABS(J{r})", abs(miss / mid), PCT1)
                self.calc(tab, f"L{r}", f'IF(H{r}>F{r},"above",IF(H{r}<E{r},"below","inside"))', verdict, bold=True, align="center")
            last = r
            for i, (what, formula, value, fmt) in enumerate([
                    ("Years inside the range", f'COUNTIF(L{first}:L{last},"inside")', verdicts.count("inside"), "0"),
                    ("Years scored", f"COUNT(A{first}:A{last})", len(verdicts), "0"),
                    ("Typical miss (median)", f"MEDIAN(K{first}:K{last})", median(sizes), PCT1),
                    ("Largest miss", f"MAX(K{first}:K{last})", max(sizes), PCT1)], last + 1):
                self.text(tab, f"A{i}", what, bold=True)
                self.calc(tab, f"E{i}", formula, value, fmt, bold=True)
            self.block[measure] = (first, last)
            row = last + 7
        self.section(tab, row, "The next plan, not scored yet")
        self.head(tab, row + 1, ["Year", "Bottom", "Top", "Measure"])
        for i, m in enumerate(("adjusted", "reported"), row + 2):
            keys = [(self.january(2026), f"profit plan {e}", "2026", m) for e in ("low", "high")]
            self.calc(tab, f"A{i}", f"VALUE(Inputs!$D${self.at[keys[0]]})", 2026, "0", align="left")
            for c, k in zip("BC", keys):
                self.calc(tab, f"{c}{i}", self.ref(*k), self.value(*k), SHARE)
            self.text(tab, f"D{i}", m)
        row += 6
        self.section(tab, row, "The sales plan, in the company's words, and what happened")
        self.text(tab, f"A{row + 1}", "Not scored. Most of these plans have no numbers, and putting numbers on them would be guessing.", color=GRAY)
        self.head(tab, row + 2, ["Year", "Sales before, $ millions", "Sales, $ millions", "Change", "What the company said in January"])
        for r, year in enumerate(pf.YEARS, row + 3):
            after = self.january(year + 1)
            before, now = ((after, "sales", str(y), "net sales, $ millions") for y in (year - 1, year))
            words = (self.january(year), "sales plan", str(year), "words")
            self.calc(tab, f"A{r}", f"VALUE(Inputs!$D${self.at[now]})", year, "0", align="left")
            self.calc(tab, f"B{r}", self.ref(*before), self.value(*before), MONEY)
            self.calc(tab, f"C{r}", self.ref(*now), self.value(*now), MONEY)
            self.calc(tab, f"D{r}", f"C{r}/B{r}-1", self.value(*now) / self.value(*before) - 1, PCT)
            self.calc(tab, f"E{r}", f"Inputs!$H${self.at[words]}", self.s["sales_plans"][str(year)]["words"])
        self.sheets[tab].freeze_panes = "B4"
        self.widths(tab, 24, 13, 13, 12, 11, 11, 11, 11, 12, 10, 10, 11)

    def sales_drivers(self):
        tab = "Sales drivers"
        self.title(tab, "What moved PPG's sales in 2025", "$ millions. PPG prints each part as a whole percentage, so every dollar amount is an estimate with a range.")
        file = "fpa_ppg_10k_2025.htm"
        self.year_at = {}
        row = 4
        for seg in [COMPANY, *SEGMENTS]:
            self.section(tab, row, seg)
            self.head(tab, row + 1, ["Part", "PPG's percentage", "Estimate", "Low end", "High end"])
            before, now = ((file, "sales", y, seg) for y in ("2024", "2025"))
            b, n = self.value(*before), self.value(*now)
            r = row + 2
            self.text(tab, f"A{r}", "Sales in 2024")
            self.calc(tab, f"C{r}", self.ref(*before), b, MONEY)
            top, amounts, rates = r, [], []
            for r, part in enumerate(PARTS, row + 3):
                self.text(tab, f"A{r}", PARTS[part])
                key = (file, f"part: {part}", "2025", seg)
                self.year_at[seg, part] = r
                if key not in self.at:
                    self.text(tab, f"B{r}", "not listed", color=GRAY, align="right")
                    continue
                p = self.value(*key)
                self.calc(tab, f"B{r}", self.ref(*key), p, "+0%;-0%;0%")
                self.calc(tab, f"C{r}", f"$C${top}*B{r}", b * p, CHANGE)
                self.calc(tab, f"D{r}", f"$C${top}*(B{r}-Assumptions!$B$42)", b * (p - 0.005), CHANGE)
                self.calc(tab, f"E{r}", f"$C${top}*(B{r}+Assumptions!$B$42)", b * (p + 0.005), CHANGE)
                amounts.append(b * p)
                rates.append(p)
            r += 1
            self.text(tab, f"A{r}", "Rounding and other")
            self.calc(tab, f"B{r}", f"B{r + 1}-SUM(B{top + 1}:B{r - 1})", n / b - 1 - sum(rates), PCT)
            self.calc(tab, f"C{r}", f"C{r + 1}-C{top}-SUM(C{top + 1}:C{r - 1})", n - b - sum(amounts), CHANGE)
            r += 1
            self.text(tab, f"A{r}", "Sales in 2025", bold=True)
            self.calc(tab, f"B{r}", f"C{r}/C{top}-1", n / b - 1, PCT, bold=True)
            self.calc(tab, f"C{r}", self.ref(*now), n, MONEY, bold=True)
            self.year_at[seg, "sales"] = (top, r)
            row = r + 2
        self.widths(tab, 34, 17, 15, 20, 16)

    def forecast(self):
        tab = "Forecast"
        chosen = {s: {PLAIN.get(p, p): Decimal(str(v)) * 100 for (x, p), v in self.overrides.items() if x == s} for s in SEGMENTS}
        f = ff.forecast(self.frame, chosen)
        self.f = f
        self.title(tab, "PPG's 2026 sales", f"$ millions. Nine months as reported plus an estimate of the fourth quarter. Made on {made_on(self.s)}, before PPG reported it.")
        self.section(tab, 4, "1. The case picked on Assumptions")
        self.calc(tab, "D4", "Assumptions!$B$5", self.case, bold=True)
        self.head(tab, 5, ["Segment", "1Q 2026", "2Q 2026", "3Q 2026", "4Q 2025", "4Q 2026 change", "4Q 2026 estimate", "2026 sales", "2025 sales", "2026 change"])
        case, rows = CASES[self.case], {}
        year = ("2026Q1", "2026Q2", "2026Q3")
        for r, seg in enumerate(SEGMENTS, 6):
            x = f["segments"][seg]
            rows[seg] = r
            self.text(tab, f"A{r}", seg)
            for c, q in zip("BCDE", (*year, "2025Q4")):
                key = (self.quarter_file(q), "sales", q, seg)
                self.calc(tab, f"{c}{r}", self.ref(*key), self.value(*key), MONEY)
            a, z = self.driver[seg, "units"], self.driver[seg, "deals"]
            self.calc(tab, f"F{r}", f"SUM(Assumptions!$E${a}:$E${z})+Assumptions!$B$6*SUM(Assumptions!$F${a}:$F${z})", x["cases"][case]["growth"] / 100, PCT)
            self.calc(tab, f"G{r}", f"E{r}*(1+F{r})", x["cases"][case]["fourth_quarter"], MONEY, bold=True)
            self.calc(tab, f"H{r}", f"SUM(B{r}:D{r})+G{r}", x["cases"][case]["full_year"], MONEY, bold=True)
            key = ("fpa_ppg_10k_2025.htm", "sales", "2025", seg)
            self.calc(tab, f"I{r}", self.ref(*key), self.value(*key), MONEY)
            self.calc(tab, f"J{r}", f"H{r}/I{r}-1", x["cases"][case]["full_year_growth"] / 100, PCT)
        t = f["total"]
        self.text(tab, "A9", COMPANY, bold=True)
        totals = [sum(self.value(self.quarter_file(q), "sales", q, s) for s in SEGMENTS) for q in (*year, "2025Q4")]
        for c, v in zip("BCDEGHI", [*totals, t["cases"][case]["fourth_quarter"], t["cases"][case]["full_year"], t["last_year"]]):
            self.calc(tab, f"{c}9", f"SUM({c}6:{c}8)", v, MONEY, bold=True)
        self.calc(tab, "F9", "G9/E9-1", t["cases"][case]["growth"] / 100, PCT, bold=True)
        self.calc(tab, "J9", "H9/I9-1", t["cases"][case]["full_year_growth"] / 100, PCT, bold=True)

        self.section(tab, 12, "2. All three cases side by side")
        self.head(tab, 13, ["Segment", "4Q 2026, downside", "4Q 2026, base", "4Q 2026, upside", "2026, downside", "2026, base", "2026, upside"])
        order = [("downside", -1), ("base", 0), ("upside", 1)]
        for r, seg in enumerate(SEGMENTS, 14):
            self.text(tab, f"A{r}", seg)
            a, z, m = self.driver[seg, "units"], self.driver[seg, "deals"], rows[seg]
            for (c, d), (name, sign) in zip(("BE", "CF", "DG"), order):
                x = f["segments"][seg]["cases"][name]
                move = "" if not sign else f"{'+' if sign > 0 else '-'}SUM(Assumptions!$F${a}:$F${z})"
                self.calc(tab, f"{c}{r}", f"$E{m}*(1+SUM(Assumptions!$E${a}:$E${z}){move})", x["fourth_quarter"], MONEY)
                self.calc(tab, f"{d}{r}", f"SUM($B{m}:$D{m})+{c}{r}", x["full_year"], MONEY)
        self.text(tab, "A17", COMPANY, bold=True)
        self.text(tab, "A18", "Change from 2025")
        for (c, d), (name, _) in zip(("BE", "CF", "DG"), order):
            x = t["cases"][name]
            self.calc(tab, f"{c}17", f"SUM({c}14:{c}16)", x["fourth_quarter"], MONEY, bold=True)
            self.calc(tab, f"{d}17", f"SUM({d}14:{d}16)", x["full_year"], MONEY, bold=True)
            self.calc(tab, f"{c}18", f"{c}17/$E$9-1", x["growth"] / 100, PCT)
            self.calc(tab, f"{d}18", f"{d}17/$I$9-1", x["full_year_growth"] / 100, PCT)
        self.past_test(tab)
        self.sheets[tab].freeze_panes = "B4"
        self.widths(tab, 44, *[13] * 12)

    def past_test(self, tab):
        self.section(tab, 21, "3. The same rule on four quarters that have already happened")
        self.text(tab, "A22", "These quarters were already public when I set the rule, so this shows how it behaves but doesn't prove it. The true test is 4Q 2026.", color=GRAY)
        self.head(tab, 23, ["Segment", "Quarter", "Year-earlier sales", "Volume", "Price", "Currency", "Acquisitions and divestitures", "Rule said", "Actual", "Miss", "Miss, %"])
        test = {(r.period, r.segment): r for r in ff.past_test(self.frame).itertuples()}
        r, totals = 24, []
        for q in ff.quarters("2025Q4", "2026Q3"):
            i = QUARTERS.index(q)
            start = r
            for seg in SEGMENTS:
                x = test[q, seg]
                d = ff.drivers({k: v for k, v in self.h[seg].items() if k < q}, q)
                self.text(tab, f"A{r}", seg)
                self.text(tab, f"B{r}", show(q), align="center")
                now = (self.quarter_file(q), "sales", q, seg)
                # The year-earlier figure comes from the same release as the quarter, where a 2025 quarter may be restated.
                prior = (self.quarter_file(q), "sales", f"{int(q[:4]) - 1}{q[4:]}", seg)
                self.calc(tab, f"C{r}", self.ref(*prior), self.value(*prior), MONEY)
                a, z = letter(3 + i - 3), letter(3 + i - 1)
                for c, part in zip("DEFG", PARTS):
                    h, rate = self.hist[seg, part], d[PLAIN.get(part, part)]["rate"] / 100
                    if part in ("units", "price"):
                        self.calc(tab, f"{c}{r}", f"AVERAGE(Assumptions!{a}{h}:{z}{h})", rate, PCT)
                    else:
                        self.calc(tab, f"{c}{r}", f"IF(ISNUMBER(Assumptions!{z}{h}),Assumptions!{z}{h},0)", rate, PCT)
                self.calc(tab, f"H{r}", f"C{r}*(1+SUM(D{r}:G{r}))", x.forecast, MONEY)
                self.calc(tab, f"I{r}", self.ref(*now), self.value(*now), MONEY)
                r += 1
            x = test[q, COMPANY]
            self.text(tab, f"A{r}", COMPANY, bold=True)
            self.text(tab, f"B{r}", show(q), bold=True, align="center")
            self.calc(tab, f"C{r}", f"SUM(C{start}:C{r - 1})", sum(self.h[s][q]["prior"] for s in SEGMENTS), MONEY, bold=True)
            self.calc(tab, f"H{r}", f"SUM(H{start}:H{r - 1})", x.forecast, MONEY, bold=True)
            self.calc(tab, f"I{r}", f"SUM(I{start}:I{r - 1})", x.actual, MONEY, bold=True)
            for k, seg in enumerate([*SEGMENTS, COMPANY], start):
                self.calc(tab, f"J{k}", f"I{k}-H{k}", test[q, seg].miss, CHANGE, bold=seg == COMPANY)
                self.calc(tab, f"K{k}", f"J{k}/H{k}", test[q, seg].miss_percent / 100, PCT, bold=seg == COMPANY)
            totals.append(r)
            r += 1
        cells = ",".join(f"ABS(J{x})" for x in totals)
        worst = max(abs(test[q, COMPANY].miss) for q in ff.quarters("2025Q4", "2026Q3"))
        self.text(tab, f"A{r + 1}", "Largest miss for the company in one quarter", bold=True)
        self.calc(tab, f"H{r + 1}", f"MAX({cells})", worst, MONEY, bold=True)
        self.text(tab, f"A{r + 2}", "Upside minus base, 4Q 2026", bold=True)
        gap = self.f["total"]["cases"]["upside"]["fourth_quarter"] - self.f["total"]["cases"]["base"]["fourth_quarter"]
        self.calc(tab, f"H{r + 2}", "D17-C17", gap, MONEY, bold=True)
        self.text(tab, f"A{r + 3}", "The cases move only price and volume, each by a typical amount. A jump in currency, or a bigger move than usual, can take sales outside all three.", color=GRAY)

    def sensitivity(self):
        tab = "Sensitivity"
        self.title(tab, "What a point is worth", "$ millions of sales. One point of price and one point of volume move sales by the same amount.")
        self.text(tab, "A3", "They don't move profit by the same amount: a price increase adds no cost to make the product, but extra volume does.", color=GRAY)
        self.section(tab, 5, "1. One point of price or volume")
        self.head(tab, 6, ["Segment", "In the fourth quarter", "Over a full year"])
        for r, seg in enumerate(SEGMENTS, 7):
            x = self.f["segments"][seg]
            self.text(tab, f"A{r}", seg)
            self.calc(tab, f"B{r}", f"Forecast!E{r - 1}*0.01", x["last_fourth_quarter"] / 100, MONEY)
            self.calc(tab, f"C{r}", f"Forecast!I{r - 1}*0.01", x["last_year"] / 100, MONEY)
        self.text(tab, "A10", COMPANY, bold=True)
        for c, k in (("B", "last_fourth_quarter"), ("C", "last_year")):
            self.calc(tab, f"{c}10", f"SUM({c}7:{c}9)", self.f["total"][k] / 100, MONEY, bold=True)
        self.section(tab, 13, "2. 2026 sales if fourth-quarter price or volume comes in higher or lower than the case picked")
        self.head(tab, 14, ["Points away from the case", "2 points lower", "1 point lower", "As the case", "1 point higher", "2 points higher"])
        for r, seg in enumerate([*SEGMENTS, COMPANY], 15):
            x = self.f["total"] if seg == COMPANY else self.f["segments"][seg]
            bold = seg == COMPANY
            self.text(tab, f"A{r}", seg, bold=bold)
            full = x["cases"][CASES[self.case]]["full_year"]
            for c, n in zip("BCDEF", (-2, -1, 0, 1, 2)):
                move = "" if not n else f"{'+' if n > 0 else '-'}{abs(n)}*$B{r - 8}"
                self.calc(tab, f"{c}{r}", f"SUM({c}15:{c}17)" if bold else f"Forecast!$H{r - 9}{move}", full + n * x["last_fourth_quarter"] / 100, MONEY, bold=bold)
        self.widths(tab, 34, 18, 18, 14, 14, 14)

    # ---- checks ----

    def check(self, group, what, left, right, limit, a, b, most):
        self.checks.append((group, what, left, right, limit, float(a), float(b), float(most)))

    def collect_checks(self):
        ppg = {k: v for k, v in self.at.items() if k[0].startswith("fpa_ppg") and k[1] == "sales"}
        half_point, half_million, half_cent, cent = (f"Assumptions!$B${r}" for r in (42, 43, 44, 45))
        whole = [COMPANY, *SEGMENTS]
        periods = [("fpa_ppg_10k_2025.htm", "2025", s) for s in whole] + [(self.quarter_file(q), q, s) for q in QUARTERS for s in SEGMENTS]
        for file, p, seg in periods:
            now, before = (file, "sales", p, seg), (file, "sales", f"{int(p[:4]) - 1}{p[4:]}", seg)
            parts = [(file, f"part: {x}", p, seg) for x in PARTS if (file, f"part: {x}", p, seg) in self.at]
            n, b, total = self.value(*now), self.value(*before), sum(self.value(*k) for k in parts)
            N, B = self.ref(*now), self.ref(*before)
            # The most the change can be off when both sales figures are rounded: this year half a million up, last year down.
            extra = max(abs((n + i) / (b + j) - n / b) for i in (-.5, .5) for j in (-.5, .5))
            spread = f"MAX(({N}+{half_million})/({B}-{half_million})-{N}/{B},{N}/{B}-({N}-{half_million})/({B}+{half_million}))"
            self.check("PPG's parts add up to its sales change", f"{show(p) if 'Q' in p else p}, {seg}", f"{N}/{B}-1", "+".join(map(lambda k: self.ref(*k), parts)),
                       f"{len(parts)}*{half_point}+{spread}", n / b - 1, total, 0.005 * len(parts) + extra)
        for part in PARTS:
            listed = [self.year_at[s, part] for s in SEGMENTS if ("fpa_ppg_10k_2025.htm", f"part: {part}", "2025", s) in self.at]
            own = self.year_at[COMPANY, part]
            seg_values = [(self.value("fpa_ppg_10k_2025.htm", "sales", "2024", s), self.value("fpa_ppg_10k_2025.htm", f"part: {part}", "2025", s))
                          for s in SEGMENTS if ("fpa_ppg_10k_2025.htm", f"part: {part}", "2025", s) in self.at]
            top, p = self.value("fpa_ppg_10k_2025.htm", "sales", "2024", COMPANY), self.value("fpa_ppg_10k_2025.htm", f"part: {part}", "2025", COMPANY)
            add = lambda c: "+".join(f"'Sales drivers'!{c}{r}" for r in listed)
            self.check("Segment dollars agree with PPG's company percentages", f"2025, {PARTS[part].lower()}", add("C"), f"'Sales drivers'!C{own}",
                       f"({add('E')}-({add('D')}))/2+('Sales drivers'!E{own}-'Sales drivers'!D{own})/2",
                       sum(b * q for b, q in seg_values), top * p, 0.005 * (sum(b for b, _ in seg_values) + top))
        for file, p in sorted({(k[0], k[2]) for k in ppg}):
            keys = [(file, "sales", p, s) for s in whole]
            self.check("PPG's segments add up to its total", f"{show(p) if 'Q' in p else p}, from {self.s['sources'][file]['title']}", "+".join(self.ref(*k) for k in keys[1:]),
                       self.ref(*keys[0]), f"4*{half_million}", sum(self.value(*k) for k in keys[1:]), self.value(*keys[0]), 2)
        for year in ("2025", "2024"):
            for seg in whole:
                quarters = [(self.quarter_file(f"2025Q{q}"), "sales", f"{year}Q{q}", seg) for q in (1, 2, 3, 4)]
                full = ("fpa_ppg_10k_2025.htm", "sales", year, seg)
                self.check("Four quarters add up to the year", f"{year}, {seg}", "+".join(self.ref(*k) for k in quarters), self.ref(*full),
                           f"5*{half_million}", sum(self.value(*k) for k in quarters), self.value(*full), 2.5)
                tagged = ("fpa_ppg_10k_2025_tagged.xml", "tagged sales", year, seg)
                self.check("PPG's sales match its tagged data", f"{year}, {seg}", self.ref(*full), self.ref(*tagged), "0", self.value(*full), self.value(*tagged), 0)
        for q in ("Q1", "Q2", "Q3"):
            for seg in whole:
                a, b = (self.quarter_file("2025" + q), "sales", "2025" + q, seg), (self.quarter_file("2026" + q), "sales", "2025" + q, seg)
                self.check("2025 quarters are the same in the 2026 releases", f"{show('2025' + q)}, {seg}", self.ref(*a), self.ref(*b), "0", self.value(*a), self.value(*b), 0)
        for (file, kind, period, _), rows in self.lines.items():
            r1, r2 = rows[0][0], rows[-1][0]
            if [r for r, _ in rows] != list(range(r1, r2 + 1)):
                raise ValueError(f"adjustments for {file} {kind} aren't together on Inputs")
            a, b = (file, kind, period, "reported"), (file, kind, period, "adjusted")
            name = {"profit": "result", "profit plan low": "bottom of the plan", "profit plan high": "top of the plan"}[kind]
            self.check("Sherwin-Williams' adjustments add up", f"{period}, {name}", f"{self.ref(*a)}+SUM(Inputs!$F${r1}:$F${r2})", self.ref(*b),
                       f"{len(rows)}*{half_cent}", self.value(*a) + sum(v for _, v in rows), self.value(*b), 0.005 * len(rows))
        for m in ("adjusted", "reported"):
            for year in list(pf.YEARS)[:-1]:
                a, b = ((self.january(y), "profit", str(year), m) for y in (year + 1, year + 2))
                split = year == 2020
                three = self.ref("fpa_shw_2021-04-27.htm", "stock split", "2021", "shares for one")
                self.check("Each result matches the next year's release", f"{year}, {m}" + (", divided by three" if split else ""), self.ref(*a) + (f"/{three}" if split else ""),
                           self.ref(*b), cent if split else "0", self.value(*a) / (3 if split else 1), self.value(*b), 0.01 if split else 0)
        for year in range(min(pf.YEARS), max(pf.YEARS)):
            a, b = ((self.january(y), "sales", str(year), "net sales, $ millions") for y in (year + 1, year + 2))
            self.check("Each result matches the next year's release", f"{year}, sales", self.ref(*a), self.ref(*b), "0", self.value(*a), self.value(*b), 0)
        year = min(pf.YEARS)
        a, b = (self.january(year + 1), "sales", str(year - 1), "net sales, $ millions"), ("fpa_shw_companyfacts.json", "tagged sales", str(year - 1), "net sales, $ millions")
        self.check("Sherwin-Williams' figures match its tagged data", f"{year - 1}, sales", self.ref(*a), self.ref(*b), "0", self.value(*a), self.value(*b), 0)
        for year in pf.YEARS:
            for kind, line in (("sales", "net sales, $ millions"), ("profit", "reported")):
                a, b = (self.january(year + 1), kind, str(year), line), ("fpa_shw_companyfacts.json", f"tagged {kind}", str(year), line)
                self.check("Sherwin-Williams' figures match its tagged data", f"{year}, {'sales' if kind == 'sales' else 'reported profit'}", self.ref(*a), self.ref(*b), "0",
                           self.value(*a), self.value(*b), 0)
        case = CASES[self.case]
        self.check("The forecast adds up", "A valid case is picked", 'COUNTIF(Assumptions!$B$5,"Base")+COUNTIF(Assumptions!$B$5,"Upside")+COUNTIF(Assumptions!$B$5,"Downside")', "1", "0", 1, 1, 0)
        self.check("The forecast adds up", "Nine months plus the fourth quarter is the year", "SUM(Forecast!B9:D9)+Forecast!G9", "Forecast!H9", "0",
                   self.f["total"]["cases"][case]["full_year"], self.f["total"]["cases"][case]["full_year"], 0)
        self.check("The forecast adds up", "The case picked matches the side-by-side table", "Forecast!H9",
                   "IF(Assumptions!$B$6=1,Forecast!G17,IF(Assumptions!$B$6=-1,Forecast!E17,Forecast!F17))", "0",
                   self.f["total"]["cases"][case]["full_year"], self.f["total"]["cases"][case]["full_year"], 0)

    def write_checks(self):
        tab = "Checks"
        self.collect_checks()
        groups = list(dict.fromkeys(c[0] for c in self.checks))
        self.title(tab, "Checks", "Each limit comes from the filings' own rounding. A limit of zero means an exact match.")
        first = 10 + len(groups) + 1
        self.checks.sort(key=lambda c: groups.index(c[0]))
        last = first + len(self.checks) - 1
        self.section(tab, 4, "Overall")
        fails = sum(round(abs(c[5] - c[6]), 6) > round(c[7], 6) for c in self.checks)
        self.calc(tab, "B4", f'IF(COUNTIF(G{first}:G{last},"PASS")=ROWS(G{first}:G{last}),"ALL CHECKS PASS","CHECK FAILED")',
                  "CHECK FAILED" if fails else "ALL CHECKS PASS", bold=True, size=12)
        self.head(tab, 6, ["Group", "Checks", "Passed"])
        for r, g in enumerate(groups, 7):
            some = [c for c in self.checks if c[0] == g]
            self.text(tab, f"A{r}", g)
            self.calc(tab, f"B{r}", f"COUNTIF(A{first}:A{last},A{r})", len(some), "0")
            self.calc(tab, f"C{r}", f'COUNTIFS(A{first}:A{last},A{r},G{first}:G{last},"PASS")',
                      sum(round(abs(c[5] - c[6]), 6) <= round(c[7], 6) for c in some), "0")
        self.text(tab, f"A{7 + len(groups) + 1}", "The pipeline also checks what a formula can't: the files' fingerprints, every character of our copies, and the text of each January plan.", color=GRAY)
        self.head(tab, first - 1, ["Group", "What's compared", "One side", "Other side", "Gap", "Limit", "Result"])
        for r, (group, what, left, right, limit, a, b, most) in enumerate(self.checks, first):
            fmt = "0.0000" if abs(a) < 1 else "#,##0.000"
            self.text(tab, f"A{r}", group)
            self.text(tab, f"B{r}", what)
            self.calc(tab, f"C{r}", left, a, fmt)
            self.calc(tab, f"D{r}", right, b, fmt)
            self.calc(tab, f"E{r}", f"ROUND(ABS(C{r}-D{r}),6)", round(abs(a - b), 6), fmt)
            self.calc(tab, f"F{r}", f"ROUND({limit},6)", round(most, 6), fmt)
            self.calc(tab, f"G{r}", f'IF(ISNUMBER(E{r}),IF(E{r}<=F{r},"PASS","FAIL"),"FAIL")', "PASS" if round(abs(a - b), 6) <= round(most, 6) else "FAIL", bold=True, align="center")
        ws = self.sheets[tab]
        red, green = PatternFill("solid", bgColor="F8D7DA"), PatternFill("solid", bgColor="DDF0E3")
        for area in (f"G{first}:G{last}", "B4"):
            word = '"FAIL"' if area != "B4" else '"CHECK FAILED"'
            ws.conditional_formatting.add(area, CellIsRule(operator="equal", formula=[word], fill=red))
            ws.conditional_formatting.add(area, CellIsRule(operator="notEqual", formula=[word], fill=green))
        ws.conditional_formatting.add(f"C7:C{6 + len(groups)}", FormulaRule(formula=["C7<B7"], fill=red))
        self.widths(tab, 52, 62, 14, 14, 12, 12, 10)

    def read_me(self):
        tab = "Read me"
        score = self.s["scorecard"]["adjusted"]
        self.title(tab, "Plan vs actual: how far can you trust a January plan?", "Built from public SEC filings. This isn't investment advice.")
        first, last = self.block["adjusted"]
        self.section(tab, 4, "At a glance")
        rows = [("Sherwin-Williams: years its result landed inside January's adjusted profit range", f"'Plan vs actual'!E{last + 1}", score["inside"], "0"),
                ("Years scored, 2019 to 2025", f"'Plan vs actual'!E{last + 2}", score["count"], "0"),
                ("Typical miss from the middle of the range", f"'Plan vs actual'!E{last + 3}", score["typical_miss"], PCT1),
                ("PPG: case picked for the 2026 sales forecast", "Assumptions!B5", self.case, None),
                ("PPG: 2026 sales in that case, $ millions", "Forecast!H9", self.f["total"]["cases"][CASES[self.case]]["full_year"], "#,##0"),
                ("PPG: change from 2025", "Forecast!J9", self.f["total"]["cases"][CASES[self.case]]["full_year_growth"] / 100, PCT),
                ("Checks", "Checks!B4", "ALL CHECKS PASS", None)]
        for r, (what, formula, value, fmt) in enumerate(rows, 5):
            self.text(tab, f"A{r}", what)
            self.calc(tab, f"B{r}", formula, value, fmt, bold=True, align="right")
        row = 13
        for heading, lines in [
                ("What's here", [
                    "Inputs: every figure from a filing, with its printed text and a link. PPG's own 2025 profit plan and result are there for reference only.",
                    "Assumptions: my choices for the forecast. This is the tab to change.",
                    "Plan vs actual: Sherwin-Williams' January profit range against the result, seven years.",
                    "Sales drivers: PPG's 2025 sales change split into volume, price, currency, and acquisitions and divestitures.",
                    "Forecast: PPG's 2026 sales in three cases, and the same rule tried on four past quarters.",
                    "Sensitivity: what one point of price or volume is worth.",
                    "Checks: whether the figures agree with each other and with the companies' tagged data."]),
                ("How to use it", [
                    "On Assumptions, pick Base, Upside or Downside in the yellow cell.",
                    "To try your own rate, type it in a yellow cell, such as 2%. Clear the cell to go back to the calculated rate.",
                    "If an input the model uses is changed by mistake, the Checks tab is set up to catch it."]),
                ("Colors", ["Blue: typed from a filing, or a choice of mine.", "Green: linked from another tab.", "Black: calculated on the same tab.",
                            "Yellow: safe to change."]),
                ("What to keep in mind", [
                    "Seven years is a small sample, and it includes the pandemic.",
                    "PPG prints each part of its sales change as a whole percentage. The dollar amounts are estimates, and what they don't explain is shown as rounding and other.",
                    "PPG publishes no figure for product mix, so there isn't one here.",
                    f"The forecast covers sales, not profit. It was made on {made_on(self.s)}, before PPG reported its fourth quarter.",
                    "Sherwin-Williams split its stock three for one in 2021, so that January's range is divided by three."])]:
            self.section(tab, row, heading)
            for line in lines:
                row += 1
                self.text(tab, f"A{row}", line, wrap=True)
            row += 2
        self.widths(tab, 96, 20)

    def build(self):
        self.frame = frame(self.s)
        self.inputs()
        self.assumptions()
        self.plan_vs_actual()
        self.sales_drivers()
        self.forecast()
        self.sensitivity()
        self.write_checks()
        self.read_me()
        for ws in self.sheets.values():
            ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.sheet_properties.tabColor = ACCENT if ws.title == "Read me" else EDIT if ws.title == "Assumptions" else None
        self.wb.active = 0
        return self


def frame(summary):
    """PPG's splits in the shape fpa_forecast reads, rebuilt from the workbook's own inputs."""
    import pandas as pd
    figures = {(x["file"], x["kind"], x["period"], x["line"]): Decimal(str(x["value"])) for x in summary["figures"]["ppg"] if x["value"] is not None}
    rows = []
    for (file, kind, period, who), sold in figures.items():
        prior = figures.get((file, "sales", f"{int(period[:4]) - 1}{period[4:]}", who))
        if kind != "sales" or prior is None or who == COMPANY or "Q" not in period:
            continue
        for part in PARTS:
            rate = figures.get((file, f"part: {part}", period, who))
            rows.append(dict(period=period, segment=who, sales=sold, prior_sales=prior, part=PLAIN.get(part, part),
                             listed="not listed" if rate is None else "listed", percent=None if rate is None else rate * 100))
    return pd.DataFrame(rows)


def build(case="Base", overrides=None):
    return Model(json.loads(SUMMARY.read_text()), case, overrides).build()
