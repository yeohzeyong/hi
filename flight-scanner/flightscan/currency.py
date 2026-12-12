"""The currency prices are asked for and shown in (config.yaml `currency`).

Both price sources are asked for this currency directly, so nothing is
converted at run time. `configure()` is called when the config is loaded.
"""

from __future__ import annotations

SYMBOLS = {"SGD": "S$", "MYR": "RM ", "USD": "US$", "AUD": "A$"}
# Rough value of one unit in ringgit: used only to scale the demo's made-up
# prices, which were written in ringgit.
MYR_PER_UNIT = {"MYR": 1.0, "SGD": 3.3, "USD": 4.4, "AUD": 2.9}

CODE = "SGD"
SYM = "S$"


def configure(cfg: dict) -> None:
    global CODE, SYM
    CODE = str(cfg.get("currency", "SGD")).upper()
    SYM = SYMBOLS.get(CODE, CODE + " ")


def fmt(x: float) -> str:
    return f"{SYM}{x:,.0f}"


def from_myr(x: float) -> float:
    return x / MYR_PER_UNIT.get(CODE, 1.0)
