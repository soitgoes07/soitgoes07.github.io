# Analyst portfolio

The code behind my portfolio site, https://soitgoes07.github.io, with case studies in pricing, financial analysis and data. The main dataset is public highway construction bids: who bid, what they charged for each item, and who won.

| Case study | The question |
| --- | --- |
| [Bid pricing](https://soitgoes07.github.io/pricing.html) | What does it cost to win? |
| [Plan vs actual](https://soitgoes07.github.io/plan-vs-actual.html) | How far can you trust a January plan? |
| [Highway budgets](https://soitgoes07.github.io/change-orders.html) | On budget, compared with what? |
| [Stock risk and return](https://soitgoes07.github.io/market-data.html) | Did the riskier stocks pay investors more? |

The project is still in progress.

## How it works

1. **Fetch.** A script downloads each public source exactly as published and records the address, time, size and SHA-256 hash of every file.
2. **Parse and check.** Separate scripts turn the raw files into tables and test them. Records with unresolved problems are set aside. Smaller differences, often in the source itself, are flagged and kept, and the case studies show their check results, including the checks that fail.
3. **Publish.** The site's figures are generated from the checked tables, not typed in by hand. The few career figures on the home page come from `site/content/facts.json`, where each one has the date it was approved.

The bid data covers Texas, Oregon, Washington and Tennessee, and each state has its own download, parsing and checking scripts.

## Data sources

| Source | Used for |
| --- | --- |
| [Texas Department of Transportation bid tabulations](https://data.texas.gov/d/de7b-7dna) | Item prices by bidder |
| [TxDOT completed highway projects](https://www.txdot.gov/business/resources/highway/construction-reports/completed-highway-projects.html) | Award, net change orders and amount paid per contract |
| [Oregon Department of Transportation bid tabulations](https://www.oregon.gov/odot/Business/Procurement/Pages/BT.aspx) | Item prices by bidder |
| [Washington State Department of Transportation bid tabulations](https://wsdot.wa.gov/business-wsdot/contracts/about-public-works-contracts/public-works-contract-history) | Item prices by bidder, engineer's estimates |
| [Tennessee Department of Transportation lettings](https://mytdot.tn.gov/business/construction-division/bid-lettings/) | Item prices, totals and awards |
| FHWA National Highway Construction Cost Index, FRED producer prices | Cost benchmarks (planned) |
| [SEC EDGAR](https://www.sec.gov/edgar/search/) | Sherwin-Williams and PPG filings for the plan-vs-actual case study; checks on the stock-market page |
| Yahoo Finance via yfinance | Stock-market case study. Only derived figures are published, never prices |
| FRED: Treasury yields, fed funds rate, VIX | Stock-market case study |

Texas data is credited to the Texas Department of Transportation (TxDOT). This project isn't affiliated with or endorsed by any agency or company listed here.

The data files are too large for this repository. I plan to publish the public bid data as downloads under Releases, but it isn't there yet.

## Run it

Requires Python 3.13.

```
pip install -r requirements.txt
git config core.hooksPath tools/hooks
python -m pytest
```

Each case study has its own steps, run in this order with `python -m pipeline.<name>`:

| Page | Download | Check and load | Build |
| --- | --- | --- | --- |
| Bid pricing | `fetch_texas`, `fetch_oregon`, `fetch_washington`, `fetch_tennessee` | `checks` (Texas), `checks_oregon`, `checks_washington`, `checks_tennessee`, `wide_tables` | `pricing_data`, `build_pricing` |
| Plan vs actual | `fetch_fpa` | `checks_fpa` | `fpa_data`, `fpa_excel`, `build_fpa` |
| Highway budgets | `fetch_texas`, `fetch_completed` | `checks`, `checks_completed`, `low_bid_test` | `change_order_data`, `build_change_orders` |
| Stock risk and return | | | `market_data`, `build_market` |
| Home | | | `build_home` |

Build the home page last, because it takes its findings from the other pages' files.

`build_home` writes `site/index.html` from `pipeline/templates/home.html` and the facts file, so edit those, not the page.

`build_market` writes `site/market-data.html` from its template and the JSON files in `site/chart-data/market/`. Those files come from `python -m pipeline.market_data`, which reads a private database of Yahoo prices. The database isn't published, because Yahoo's data is for personal use, so that step and one test run only on the author's computer.

`checks` first saves the raw Texas download as one untouched, read-only table in `data/source/texas/`. Then it parses the download, runs every check, and writes the analysis tables to `data/clean/texas/`, the results to `data/checks/texas/`, and a log of every row moved and value standardized to `data/changes/texas/`. That folder also has a guide saying which columns are the state's and which are calculated. Raw values are never changed: each fix is a new column with a flag, and every row keeps the raw file and line it came from. `verify_texas` doesn't use the parser's results on trust: it compares every state field in the analysis tables with the untouched table, and for every bid opening it compares the row count, total quantity and total price on the state's server, in the raw files and in the clean tables, so a dropped or changed row shows up. `texas_golden` drafts two bid openings and a 20-contract sheet to compare by hand with outside records.

`checks_completed` does the same for TxDOT's completed-project Excel files. It keeps every cell of every sheet in a read-only table, uses one row per contract (the latest), recalculates the budget results, and compares each award with the winning bid. `low_bid_test` runs one test of whether contracts won by a wide margin cost more by the end. Its method was fixed in `pipeline/low_bid_test.json` before it was run.

The download scripts need an environment variable, `SEC_USER_AGENT`, holding your name and email. It's sent to the data sites as a contact. For Oregon, first save its two lists of files from a browser, as the note at the top of `fetch_oregon.py` explains.

`checks_fpa` checks the SEC filings the same way, down to the place in the filing where each figure was found. `fpa_excel` writes the Excel model on the plan-vs-actual page, has Excel calculate it, and compares every formula's result with a separate calculation in Python. That step needs Excel for Mac.

`verify_texas` and the scripts ending in `_golden` are extra checks. The golden scripts read a few records a second way, so I could compare them by hand with the original documents.

## Folders

| Folder | Contents |
| --- | --- |
| `site/` | The published pages |
| `pipeline/` | Scripts that download, parse and check the data, and build the pages |
| `tests/` | Tests for the pipeline and the pages |
| `tools/hooks/` | A pre-commit check that blocks data files and secrets |
| `runlog/` | Short logs of data refreshes |
