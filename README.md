# Analyst portfolio

Source code for a portfolio site of case studies in pricing, financial analysis and data. The main dataset is public highway construction bids: who bid, what they charged for each item, and who won.

This project is in progress. The site isn't published yet.

## How it works

1. **Fetch.** A script downloads each public source exactly as published and records the address, time, size and SHA-256 hash of every file.
2. **Parse and check.** Separate scripts turn the raw files into tables and test them. Data that fails a check is set aside, not published.
3. **Publish.** The site's figures are generated from the checked tables, not typed in by hand. The few career figures on the home page come from `site/content/facts.json`, where each one has the date it was approved.

So far, the home page and the fetch step for Texas are built.

## Data sources

| Source | Used for |
| --- | --- |
| [Texas Department of Transportation bid tabulations](https://data.texas.gov/d/de7b-7dna) | Item prices by bidder |
| Oregon Department of Transportation bid data | Item prices by bidder (planned) |
| Tennessee Department of Transportation lettings | Item prices, totals and awards (planned) |
| FHWA National Highway Construction Cost Index, FRED producer prices | Cost benchmarks (planned) |
| SEC EDGAR | Company filings for the financial case study (planned) |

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
```

`build_home` writes `site/index.html` from `pipeline/templates/home.html` and the facts file, so edit those, not the page.

The download script needs an environment variable, `SEC_USER_AGENT`, holding your name and email. It's sent to the data site as a contact.

## Folders

| Folder | Contents |
| --- | --- |
| `site/` | The published pages |
| `pipeline/` | Scripts that download, parse and check the data, and build the pages |
| `tests/` | Tests for the pipeline and the pages |
| `tools/hooks/` | A pre-commit check that blocks data files and secrets |
| `runlog/` | Short logs of data refreshes |
