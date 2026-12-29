"""Build the plan-vs-actual workbook, have Excel calculate it, and prove the results.

Run from the repository root:  python -m pipeline.fpa_excel      (after python -m pipeline.fpa_data; needs Excel for Mac)

1. fpa_workbook.py writes the formulas. Excel opens the file and calculates it, and this script reads the results back.
   macOS doesn't let Excel save into this folder, so Excel never writes a file here.
2. Every result is compared with Python's own answer, and Excel must read every formula exactly as it was written.
3. On copies, the case and a price are changed, and an input is broken on purpose.
4. Excel's results are stored beside the formulas, so previews show numbers. Excel recalculates when the file is opened.
5. The file is written to site/downloads only if all of that holds and nothing in it names a person or a folder.
Results go to data/checks/sec_fpa/workbook.json.
"""
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from pipeline import fpa_workbook as fw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "downloads" / "plan-vs-actual-model.xlsx"
WORK = ROOT / "data" / "checks" / "sec_fpa" / "workbook"
RESULTS = WORK.parent / "workbook.json"
PUBLISHED = ROOT / "site" / "chart-data" / "plan" / "workbook.json"      # the counts the page shows
# How far Excel may be from Python (task 7 plan): $0.001 million, a hundredth of a cent, 0.0001 of a point.
POINT, CENTS, MILLIONS = 0.000001, 0.0001, 0.001
SCRIPT = """
function run(paths) {
  const excel = Application("Microsoft Excel"), out = {};
  excel.displayAlerts = false;
  for (const path of paths) {
    excel.openWorkbook({workbookFileName: path});
    const book = excel.activeWorkbook;
    if (book.fullName() !== path) throw new Error("wrong workbook in front");
    excel.calculateFull();
    out[path] = {};
    for (const sheet of book.worksheets()) {
      const used = sheet.usedRange;
      out[path][sheet.name()] = {address: used.getAddress(), values: used.value2(), formulas: used.formula()};
    }
    excel.close(book, {saving: "no"});
  }
  excel.displayAlerts = true;
  return JSON.stringify(out);
}
"""


def excel_running():
    return subprocess.run(["pgrep", "-x", "Microsoft Excel"], capture_output=True).returncode == 0


def quit_excel():
    subprocess.run(["osascript", "-e", 'tell application "Microsoft Excel" to quit saving no'], capture_output=True, timeout=60)


def recalculate(paths):
    """Open and calculate each file in Excel, unchanged on disk. {path: {(tab, cell): (value, formula)}}"""
    run = subprocess.run(["osascript", "-l", "JavaScript", "-", *map(str, paths)], input=SCRIPT, capture_output=True, text=True, timeout=120)
    if run.returncode:
        raise RuntimeError(f"Excel: {run.stderr.strip()}")
    out = {}
    for path, tabs in json.loads(run.stdout).items():
        cells = out[Path(path)] = {}
        for tab, used in tabs.items():
            if not used["address"].replace("$", "").startswith("A1:"):
                raise RuntimeError(f"{tab} doesn't start at A1: {used['address']}")
            for r, (values, formulas) in enumerate(zip(used["values"], used["formulas"]), 1):
                for c, pair in enumerate(zip(values, formulas), 1):
                    cells[tab, f"{get_column_letter(c)}{r}"] = pair
    return out


def limit_for(number_format):
    return POINT if "%" in number_format else CENTS if "$" in number_format or "0.0000" in number_format else MILLIONS


def compare(cells, model):
    """[(cell, Excel's result, Python's)] for every formula that differs, and the largest gap found."""
    odd, widest = [], 0.0
    for (tab, cell), expected in model.expected.items():
        got = cells[tab, cell][0]
        if isinstance(expected, str):
            same = got == expected
        elif isinstance(got, (int, float)) and not isinstance(got, bool):
            gap = abs(float(got) - float(expected))
            widest = max(widest, gap)
            same = gap <= limit_for(model.sheets[tab][cell].number_format)
        else:
            same = False                    # includes every error value, such as #REF!
        if not same:
            odd.append((f"{tab}!{cell}", got, str(expected)))
    return odd, widest


def plain(formula):
    return re.sub(r"\s", "", formula)


def finish(draft, cells, dest):
    """Copy the draft with Excel's results stored beside the formulas, and without the program's name as author."""
    names = [ws.title for ws in load_workbook(draft)]
    stored = 0

    def fill(tab):
        def one(m):
            nonlocal stored
            value = cells[tab, m["cell"]][0]
            stored += 1
            kind = ' t="str"' if isinstance(value, str) else ""
            shown = escape(value) if isinstance(value, str) else repr(value)
            return f'<c r="{m["cell"]}"{m["look"]}{kind}>{m["formula"]}<v>{shown}</v></c>'
        return one
    with zipfile.ZipFile(draft) as old, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as new:
        for name in old.namelist():
            data = old.read(name)
            sheet = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", name)
            if sheet:
                data = re.sub(r'<c r="(?P<cell>[A-Z]+\d+)"(?P<look>(?: s="\d+")?)>(?P<formula><f>[^<]*</f>)<v ?(?:/>|></v>)</c>',
                              fill(names[int(sheet[1]) - 1]), data.decode()).encode()
            elif name == "docProps/core.xml":
                data = re.sub(r"(<dc:creator>)[^<]*", r"\1", data.decode()).encode()
            new.writestr(name, data)
    return stored


def private_details(path):
    """Anything in the file that names this Mac's user or folders, and parts a reader wouldn't see."""
    found = []
    with zipfile.ZipFile(path) as book:
        for name in book.namelist():
            text = book.read(name).decode("utf-8", "ignore")
            words = ["/Users/", "file://", "absPath", Path.home().name]
            found += [f"{name}: {w}" for w in words if w.lower() in text.lower()]
            if re.search(r"vbaProject|externalLink|customXml|printerSettings|comments", name):
                found.append(name)
            if name == "docProps/core.xml" and re.search(r"<(dc:creator|cp:lastModifiedBy)>[^<]+", text):
                found.append(f"{name}: a person's name")
    return found + [f"{ws.title}: hidden" for ws in load_workbook(path) if ws.sheet_state != "visible"]


def changed(source, name, edits):
    """A copy of the finished workbook with some typed cells changed."""
    book = load_workbook(source)
    for (tab, cell), value in edits.items():
        assert not isinstance(book[tab][cell].value, str) or not book[tab][cell].value.startswith("="), f"{tab}!{cell} is a formula"
        book[tab][cell] = value
    path = WORK / f"{name}.xlsx"
    book.save(path)
    return path


def main():
    was_open = excel_running()
    try:
        prove()
    finally:
        if not was_open:                    # never quit an Excel the owner is using
            quit_excel()


def prove():
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    model, draft, finished = fw.build(), WORK / "draft.xlsx", WORK / "finished.xlsx"
    model.wb.calculation.fullCalcOnLoad = True
    model.wb.save(draft)
    price = ("Industrial Coatings", "price")
    price_cell, input_cell = f"D{model.driver[price]}", f"F{model.at['fpa_ppg_10k_2025.htm', 'sales', '2025', 'Industrial Coatings']}"
    tests = {"upside": (fw.build("Upside"), {("Assumptions", "B5"): "Upside"}),
             "downside": (fw.build("Downside"), {("Assumptions", "B5"): "Downside"}),
             "own price": (fw.build("Base", {price: 0.02}), {("Assumptions", price_cell): 0.02}),
             "own price, upside": (fw.build("Upside", {price: -0.01}), {("Assumptions", "B5"): "Upside", ("Assumptions", price_cell): -0.01})}
    copies = {name: changed(draft, name, edits) for name, (_, edits) in tests.items()}
    broken = changed(draft, "broken input", {("Inputs", input_cell): 6254})          # 6,524 with two digits swapped
    calculated = recalculate([draft, *copies.values(), broken])
    cells = calculated[draft]
    stored = finish(draft, cells, finished)

    odd, widest = compare(cells, model)
    ours = {k: plain(model.sheets[k[0]][k[1]].value) for k in model.expected}
    excels = {k: plain(f) for k, (_, f) in cells.items() if isinstance(f, str) and f.startswith("=")}
    kept = load_workbook(finished, data_only=True)
    lost = [f"{t}!{c}" for t, c in model.expected if kept[t][c].value != cells[t, c][0]]
    results = {"every formula matches Python": (not odd, f"{len(model.expected):,} formulas, largest gap {widest:.1e}" if not odd else odd[:10]),
               "Excel reads every formula as written": (ours == excels, f"{len(ours):,} written, {len(excels):,} read" if ours == excels
                                                        else [(k, ours.get(k), excels.get(k)) for k in ours | excels if ours.get(k) != excels.get(k)][:5]),
               "Excel's results are stored in the file": (not lost and stored == len(ours), lost[:10] or f"{stored:,} results"),
               "every check on the Checks tab passes": (cells["Checks", "B4"][0] == "ALL CHECKS PASS", f"{len(model.checks)} checks")}
    for name, (m, _) in tests.items():
        bad, gap = compare(calculated[copies[name]], m)
        results[f"changed copy: {name}"] = (not bad, bad[:10] or f"largest gap {gap:.1e}; 2026 sales ${m.f['total']['cases'][fw.CASES[m.case]]['full_year']:,.1f}M")
    after = calculated[broken]
    failing = sorted({after[t, "A" + c[1:]][0] for (t, c), (v, _) in after.items() if t == "Checks" and c[0] == "G" and v == "FAIL"})
    results["a broken input turns Checks to fail"] = (after["Checks", "B4"][0] == "CHECK FAILED" and bool(failing), failing)
    found = private_details(finished)
    results["no user name, path or hidden part"] = (not found, found or "clean")
    for name, (ok, detail) in results.items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
    RESULTS.write_text(json.dumps([dict(name=n, status="PASS" if ok else "FAIL", detail=d) for n, (ok, d) in results.items()], indent=2, default=str) + "\n")
    if not all(ok for ok, _ in results.values()):
        sys.exit("the workbook wasn't written to site/downloads")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(finished, OUT)
    PUBLISHED.write_text(json.dumps(dict(formulas=len(ours), checks=len(model.checks), copies=len(tests),
                                         tabs=len(fw.TABS), file=OUT.name), indent=1) + "\n")
    print(f"Wrote {OUT.relative_to(ROOT)}: {OUT.stat().st_size / 1000:.0f} KB")


if __name__ == "__main__":
    main()
