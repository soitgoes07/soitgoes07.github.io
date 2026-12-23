"""The brief comparison must report differences, never hide them."""
import pandas as pd

from pipeline.texas_report import compare


def test_differences_are_reported_and_nothing_is_adjusted():
    expected = pd.DataFrame({"id": ["a", "b", "c", "d", "e"], "section": "", "figure": "",
                             "brief": ["10", "10", "8", "about 100", "about 100"]})
    got = compare(expected, {"a": "10", "b": "11", "d": "107", "e": "111"})
    assert got.match.tolist() == ["yes", "NO", "not run", "yes, roughly", "NO"]
    assert got.pipeline.tolist() == ["10", "11", "", "107", "111"]
