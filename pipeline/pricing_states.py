"""The states on the pricing page. This list is the only place a state is named.

To add a state:
  1. Load it and add it to pipeline/wide_tables.py, so data/clean/wide/<file>.csv.gz has the shared columns.
  2. Add an entry below.
  3. Run  python -m pipeline.pricing_data  and  python -m pipeline.build_pricing.

Nothing else changes. Each section uses the states that publish what it needs: a state with no engineer's estimate is left
out of the estimate sections. A state whose table breaks the shared layout stops the run, and the page on disk stays as it
was. The states already on the page keep exactly the same figures, because each is worked out from its own table only.
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Group:
    """Contracts that are compared with each other, and never mixed with another group."""
    key: str                    # used in the output file, such as tx_construction
    label: str                  # used in sentences, such as "Texas construction"
    work: str = ""              # the wide table's "work" value; blank if the state doesn't say
    dashed: bool = False        # a second line in the state's color


@dataclass(frozen=True)
class State:
    key: str
    name: str
    code: str                   # the wide table's "state" value
    file: str                   # data/clean/wide/<file>.csv.gz and data/checks/<file>/checks.json
    agency: str
    source: str                 # what the state calls the data
    url: str
    groups: tuple               # the first one leads
    since: str = "2000-01-01"   # first bid opening used
    why_since: str = ""
    leave_out: dict = field(default_factory=dict)       # opening_id: reason, written for the page
    point_out: dict = field(default_factory=dict)       # flag: what the page says about the jobs that have it, after their number
    plain_names: dict = field(default_factory=dict)     # item code, or the state's name if it has no codes: plain name; others keep the state's wording
    painting: frozenset = frozenset()                   # first part of the item codes for painting steel bridges
    examples: dict = field(default_factory=dict)        # opening_id: plain name, for the real jobs the page opens with


# Each state's color is --state-<key> in site/style.css.
STATES = (
    State("tx", "Texas", "TX", "texas", "Texas Department of Transportation", "bid tabulations",
          "https://data.texas.gov/d/de7b-7dna",
          (Group("tx_construction", "Texas construction", "Construction"),
           Group("tx_maintenance", "Texas maintenance", "Maintenance", dashed=True)),
          painting=frozenset({"446", "4010", "5011"}),
          examples={"0028-03-119_2026-12-02": "Bridge maintenance on US 90", "1469-01-025_2026-12-02": "Road resurfacing (seal coat)"},
          plain_names={"500-7001": "Mobilization", "500-7002": "Mobilization (callout)", "110-7001": "Roadway excavation",
                       "132-7006": "Embankment, type C", "100-7002": "Clearing the right of way", "401-7001": "Flowable backfill",
                       "247-7067": "Flexible base, 8 inches",
                       "505-7001": "Crash-cushion trucks, parked", "712-7001": "Sealing joints and cracks",
                       "738-7001": "Sweeping, center median", "738-7025": "Sweeping, outside lanes"}),
    State("or", "Oregon", "OR", "oregon", "Oregon Department of Transportation", "tabulations of bids",
          "https://www.oregon.gov/odot/Business/Procurement/Pages/BT.aspx",
          (Group("or_all", "Oregon"),),
          since="2021-01-01", why_since="the years I could also compare with ODOT's yearly spreadsheets",
          leave_out={"15536": "its items are the proposer's own design units, and its opening date differs between ODOT's records"}),
    State("wa", "Washington", "WA", "washington", "Washington State Department of Transportation", "bid tabulations",
          "https://wsdot.wa.gov/business-wsdot/contracts/about-public-works-contracts/public-works-contract-history",
          (Group("wa_all", "Washington"),),
          leave_out={k: "WSDOT's records don't give its opening date" for k in ("8888", "9661", "17Z028")},
          point_out={"item_number_skipped": "skip an item number in WSDOT's file. Every total still adds up without it, so I use them.",
                     "history_differs": "have a bid whose total differs between WSDOT's tabulation and its bid history. I use the tabulation, because its items add up to its total.",
                     "rejections_differ": "have a bid that WSDOT's tabulation and bid history don't both mark as rejected. I treat it as rejected.",
                     "pages_left_out": "have fewer pages than WSDOT's report says it has. Their items add up to every total."},
          plain_names={"PLANING BITUMINOUS PAVEMENT": "Planing off old asphalt", "GRAVEL BORROW INCL. HAUL": "Gravel fill, hauling included",
                       "EROSION CONTROL AND WATER POLLUTION PREVENTION": "Erosion and water pollution control",
                       "OTHER TEMPORARY TRAFFIC CONTROL": "Other temporary traffic control", "TRAFFIC CONTROL SUPERVISOR": "Traffic control supervisor",
                       "CONC. CLASS 4000 FOR BRIDGE": "Bridge concrete, class 4000"}),
    State("tn", "Tennessee", "TN", "tennessee", "Tennessee Department of Transportation", "bid letting results",
          "https://mytdot.tn.gov/business/construction-division/bid-lettings/",
          (Group("tn_all", "Tennessee"),),
          point_out={"time_bid": "were ranked on price plus a dollar value for the days bid. I compare the price alone, and leave these jobs out of the comparison with the estimate, because TDOT doesn't say whether its estimate includes time.",
                     "set_dollar": "include set-dollar items: TDOT fixes the amount, and every bidder enters the same figure. I keep them in the totals, which makes those bids look closer together.",
                     "bid_left_out": "have a bid that's in TDOT's list of results but not in its Summary of Bids. TDOT doesn't say why, and gives no item prices for it, so I don't use that bid.",
                     "not_lowest": "were awarded to a bidder who wasn't the lowest. TDOT doesn't say why. I still use the lowest bid."}),
)
