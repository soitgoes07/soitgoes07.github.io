"""Made-up Texas lettings for the tests, in the raw feed's own columns and formats."""
import itertools

import pandas as pd

from pipeline.parse_texas import ESTIMATOR, SOURCE_COLUMNS, SYSTEM_COLUMNS

ids = itertools.count(1)


def row(**values):
    r = dict.fromkeys(SOURCE_COLUMNS, "")
    r |= {"controlling_project_id_ccsj": "0001-01-001", "control_section_job_csj": "0001-01-001",
          "project_actual_let_date": "2026-01-07T13:00:00.000", "project_type": "Construction",
          "project_classification": "Overlay", "spec_book_year": "2024", "measurement_unit": "EA",
          "low_bidder_flag": "false", "sealed_engineer_s_estimate": "100.0",
          "sealed_engineer_s_estimate_1": "100.0", "engineer_s_estimate_unit": "10.0",
          "project_id": "P1", "bid_total_amount": "0.0"}
    r |= {k: str(v) for k, v in values.items()}
    return dict.fromkeys(SYSTEM_COLUMNS, "") | {":id": f"row-{next(ids)}"} | r


def item(seq, qty, price, code=None, unit="EA", **more):
    return dict(bid_item_sequence_number=f"{seq}.0", bid_item_quantity=qty,
                bid_item_unit_price_amount=price, bid_code=code or f"{100 + seq}-7001",
                specification_code=f"{100 + seq}.0", measurement_unit=unit, **more)


def bid(vendor, rank, items, total, **letting):
    return [row(vendor_name=vendor, bid_rank_sequence_number=rank, bid_submit_sequence_number=rank,
                low_bidder_flag="true" if rank == 1 else "false", bid_total_amount=total,
                **i, **letting) for i in items]


def estimate(items, total="100.0", **letting):
    return [row(vendor_name=ESTIMATOR, bid_rank_sequence_number="EE", bid_submit_sequence_number="EE",
                bid_total_amount=total, **i, **letting) for i in items]


def raw(*groups):
    rows = [r for g in groups for r in g]
    return pd.DataFrame(rows).assign(raw_file="texas/t/page_001.csv", raw_line=range(2, len(rows) + 2))


def simple(contract="0001-01-001", day="2026-01-07", prices=((5, 10), (6, 11), (7, 12)), **more):
    """Estimate plus one bidder per price pair, two items each (quantities 10 and 5)."""
    where = dict(controlling_project_id_ccsj=contract, control_section_job_csj=contract,
                 project_actual_let_date=f"{day}T13:00:00.000", **more)
    ee = [dict(engineer_s_estimate_unit="5.0"), dict(engineer_s_estimate_unit="10.0")]
    groups = [estimate([item(1, "10.0", "5.0", **ee[0]), item(2, "5.0", "10.0", **ee[1])], **where)]
    for n, (a, b) in enumerate(prices, 1):
        groups.append(bid(f"BIDDER {n}", n, [item(1, "10.0", f"{a}.0", **ee[0]), item(2, "5.0", f"{b}.0", **ee[1])],
                          f"{10 * a + 5 * b}.0", **where))
    return [r for g in groups for r in g]
