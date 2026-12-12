from pathlib import Path

import pytest

from flightscan.__main__ import load_config

CFG = Path(__file__).resolve().parent.parent / "config.yaml"


@pytest.fixture
def family_cfg():
    """The config switched to whole-family prices (2 adults, 2 children, with
    budget-airline extras and value ranking), for the tests of that mode."""
    cfg = load_config(CFG)
    cfg["party"].update(adults=2, children=2)
    cfg["budget_extras_per_person"] = {"meals": 80, "seats": 100}
    cfg["budget_checked_bags"] = 2
    cfg["budget_checked_bag_price"] = 300
    cfg["origins"]["SIN"]["extra_cost_per_person"] = 150
    cfg["weights"]["mode"] = "value"
    cfg.pop("trip", None)
    cfg["search"].update(nights_min=6, nights_max=11)
    cfg["baseline_guess"]["per_person"] = {"TYO": 1900, "OSA": 1800, "SPK": 2200, "FUK": 2000,
                                           "SEL": 1700, "PUS": 1900, "CJU": 1800,
                                           "TPE": 1300, "KHH": 1300}
    return cfg
