"""Letting fingerprints, and replacing whole lettings when a new pull arrives.

Nothing here downloads. The monthly refresh (a later task) will call apply_pull with the rows of a
new pull, and the quarterly check will call it with a full pull, so corrections of any age are found.
"""
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass

import pandas as pd

FEWER_ROWS = 10         # percent; a new version with more than this many fewer rows is held


def letting_hashes(rows, columns):
    """One SHA-256 per letting over every source value. Row order doesn't matter."""
    lines = defaultdict(list)
    for letting, *values in zip(rows["letting_id"], *(rows[c] for c in columns)):
        lines[letting].append("\x1f".join(values))
    return {letting: hashlib.sha256("\x1e".join(sorted(v)).encode()).hexdigest()
            for letting, v in lines.items()}


@dataclass
class UpdateResult:
    rows: pd.DataFrame                  # the raw rows to clean next
    history: pd.DataFrame               # rows of every replaced version
    differences: pd.DataFrame           # what changed, line by line
    held: dict                          # letting: why it needs the owner's review
    added: list
    replaced: list
    unchanged: list
    missing: list                       # in our data, not in the pull; always kept
    possible_date_corrections: list     # contracts with the same bidders and items on two dates


def differences(letting, old, new, columns):
    """Changed values for bidder lines found in both versions; other rows as added or removed."""
    def index(rows):
        found, repeats = {}, Counter()
        for r in rows.to_dict("records"):
            key = (r["vendor_name"], r["bid_item_sequence_number"], r["bid_code"], r["force_account_description"])
            repeats[key] += 1
            found[key + (repeats[key],)] = r
        return found
    order = columns                     # sort first, so repeated lines pair up in a stable order
    a, b = index(old.sort_values(order)), index(new.sort_values(order))
    out = []
    for key in sorted(a.keys() | b.keys()):
        where = dict(letting_id=letting, vendor=key[0], item_sequence=key[1], bid_code=key[2])
        if key not in b or key not in a:
            out.append(where | dict(change="row added" if key in b else "row removed", column="", old="", new=""))
            continue
        out += [where | dict(change="value changed", column=c, old=a[key][c], new=b[key][c])
                for c in columns if a[key][c] != b[key][c]]
    return out


def apply_pull(current, pull):
    """Merge a new pull into the current raw rows, one whole letting at a time."""
    from pipeline.checks import run_checks                      # both of these import this module
    from pipeline.parse_texas import SOURCE_COLUMNS, clean

    def sizes(rows):
        """Rows of each kind, not counting exact copies: a lost line must not hide behind a doubled one."""
        rows = rows.drop_duplicates(SOURCE_COLUMNS)
        kind = rows.bid_rank_sequence_number.eq("EE").map({True: "estimate", False: "bidder"})
        return kind.mask(rows.force_account_amount != "", "force account").value_counts().to_dict()

    def failures(rows):
        rows = rows.drop(columns="letting_id").reset_index(drop=True)
        tables = clean(rows)
        return tables["lettings"].quarantined_because[0], {
            c.name for c in run_checks(rows, tables) if c.status == "FAIL"}

    def prepare(rows):
        rows = rows.assign(letting_id=rows.controlling_project_id_ccsj + "_"
                           + rows.project_actual_let_date.str[:10])
        bidders = rows[rows.bid_rank_sequence_number != "EE"].groupby("letting_id").vendor_name.nunique()
        return (letting_hashes(rows, SOURCE_COLUMNS), dict(tuple(rows.groupby("letting_id"))), bidders)

    old_hash, old_rows, old_bidders = prepare(current)
    new_hash, new_rows, new_bidders = prepare(pull)
    added = sorted(new_hash.keys() - old_hash.keys())
    unchanged = sorted(k for k in new_hash if new_hash[k] == old_hash.get(k))
    held, replaced, history, changes = {}, [], [], []
    for k in sorted(new_hash.keys() & old_hash.keys() - set(unchanged)):
        was, now = old_bidders.get(k, 0), new_bidders.get(k, 0)
        kinds_was, kinds_now = sizes(old_rows[k]), sizes(new_rows[k])
        rows_was, rows_now = sum(kinds_was.values()), sum(kinds_now.values())
        gone = [kind for kind in kinds_was if kind not in kinds_now]
        changes += differences(k, old_rows[k], new_rows[k], SOURCE_COLUMNS)
        if now < was:
            held[k] = f"fewer bidders: {now}, was {was}"
        elif gone:
            held[k] = f"no {' or '.join(gone)} rows any more"
        elif rows_now * 100 < rows_was * (100 - FEWER_ROWS):
            held[k] = f"more than {FEWER_ROWS}% fewer rows: {rows_now}, was {rows_was}"
        else:
            (_, before), (quarantine, after) = failures(old_rows[k]), failures(new_rows[k])
            if after - before:              # a failure the old version already had doesn't block a correction
                held[k] = "; ".join(filter(None, [quarantine, "newly fails: " + ", ".join(sorted(after - before))]))
        if k not in held:
            replaced.append(k)
            history.append(old_rows[k].assign(content_hash=old_hash[k], replaced_by_hash=new_hash[k]))
    keep = [old_rows[k] for k in sorted(old_hash) if k not in replaced]
    rows = pd.concat(keep + [new_rows[k] for k in sorted(added + replaced)], ignore_index=True)
    lettings = clean(rows.drop(columns="letting_id"))["lettings"]
    return UpdateResult(
        rows=rows, held=held, added=added, replaced=replaced, unchanged=unchanged,
        history=pd.concat(history, ignore_index=True) if history else rows.iloc[:0],
        differences=pd.DataFrame(changes, columns=["letting_id", "vendor", "item_sequence", "bid_code",
                                                   "change", "column", "old", "new"]),
        missing=sorted(old_hash.keys() - new_hash.keys()),
        possible_date_corrections=sorted(set(lettings.contract[lettings.flag_same_bidders_and_items])))
