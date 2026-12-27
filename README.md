# Analyst portfolio

Source code for a portfolio site of case studies in pricing, financial analysis and data. The main dataset is public highway construction bids: who bid, what they charged for each item, and who won.

This project is in progress. The site's address is https://soitgoes07.github.io.

## How it works

1. **Fetch.** A script downloads each public source exactly as published and records the address, time, size and SHA-256 hash of every file.
2. **Parse and check.** Separate scripts turn the raw files into tables and test them. Data that fails a check is set aside, not published.
3. **Publish.** The site's figures are generated from the checked tables, not typed in by hand. The few career figures on the home page come from `site/content/facts.json`, where each one has the date it was approved.

So far, the home page and three case studies are built: stock-market risk and return, highway change orders (Texas), and bid pricing (Texas, Oregon, Washington and Tennessee). Each state has its own download, parsing and checking scripts.

## Data sources

| Source | Used for |
| --- | --- |
| [Texas Department of Transportation bid tabulations](https://data.texas.gov/d/de7b-7dna) | Item prices by bidder |
| [TxDOT completed highway projects](https://www.txdot.gov/business/resources/highway/construction-reports/completed-highway-projects.html) | Award, net change orders and amount paid per contract |
| Oregon Department of Transportation bid data | Item prices by bidder |
| Washington State Department of Transportation bid tabulations | Item prices by bidder, engineer's estimates |
| Tennessee Department of Transportation lettings | Item prices, totals and awards |
| FHWA National Highway Construction Cost Index, FRED producer prices | Cost benchmarks (planned) |
| SEC EDGAR | Checks on the stock-market page; company filings for the financial case study (planned) |
| Yahoo Finance via yfinance | Stock-market case study. Only derived figures are published, never prices |
| FRED: Treasury yields, fed funds rate, VIX | Stock-market case study |

Texas data is credited to the Texas Department of Transportation (TxDOT). This project isn't affiliated with or endorsed by any agency listed here.

The data files are too large for this repository. They will be published as downloads under Releases.

## Run it

Requires Python 3.13.

```
pip install -r requirements.txt
git config core.hooksPath tools/hooks
python -m pytest
python -m pipeline.build_home
python -m pipeline.fetch_texas
python -m pipeline.checks
python -m pipeline.verify_texas
python -m pipeline.texas_golden
python -m pipeline.fetch_completed
python -m pipeline.checks_completed
python -m pipeline.completed_golden
python -m pipeline.low_bid_test
python -m pipeline.build_market
```

`build_home` writes `site/index.html` from `pipeline/templates/home.html` and the facts file, so edit those, not the page.

`build_market` writes `site/market-data.html` from its template and the JSON files in `site/chart-data/market/`. Those files come from `python -m pipeline.market_data`, which reads a private database of Yahoo prices. The database isn't published, because Yahoo's data is for personal use, so that step and one test run only on the author's computer.

`checks` first saves the raw Texas download as one untouched, read-only table in `data/source/texas/`. Then it parses the download, runs every check, and writes the analysis tables to `data/clean/texas/`, the results to `data/checks/texas/`, and a log of every row moved and value standardized to `data/changes/texas/`. That folder also has a guide saying which columns are the state's and which are calculated. Raw values are never changed: each fix is a new column with a flag, and every row keeps the raw file and line it came from. `verify_texas` doesn't use the parser's results on trust: it compares every state field in the analysis tables with the untouched table, and for every bid opening it compares the row count, total quantity and total price on the state's server, in the raw files and in the clean tables, so a dropped or changed row shows up. `texas_golden` drafts two bid openings and a 20-contract sheet to compare by hand with outside records.

`checks_completed` does the same for TxDOT's completed-project Excel files. It keeps every cell of every sheet in a read-only table, uses one row per contract (the latest), recalculates the budget results, and compares each award with the winning bid. `low_bid_test` runs one test of whether contracts won by a wide margin cost more by the end. Its method was fixed in `pipeline/low_bid_test.json` before it was run.

The download scripts need an environment variable, `SEC_USER_AGENT`, holding your name and email. It's sent to the data sites as a contact.

## Folders

| Folder | Contents |
| --- | --- |
| `site/` | The published pages |
| `pipeline/` | Scripts that download, parse and check the data, and build the pages |
| `tests/` | Tests for the pipeline and the pages |
| `tools/hooks/` | A pre-commit check that blocks data files and secrets |
| `runlog/` | Short logs of data refreshes |
