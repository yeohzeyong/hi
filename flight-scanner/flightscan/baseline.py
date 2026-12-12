"""Price baseline: what is normal, cheap and promotion-level for each route
and month, and the buy / wait verdict that follows from it.

All amounts are family totals in the configured currency (SGD) for the party in config.yaml, so they
compare directly with Trip.family_total.

Where the baseline comes from, best first:
  1. history      cheapest price of every scan for this origin, city and month
                  (data/price_history.json), once there are enough scans
  2. route        the same route in other months, scaled by the season
  3. fare cache   Travelpayouts' cheapest price per month for the next year
                  (`python -m flightscan baseline --bootstrap`, needs a token)
  4. guess        rough starting figures from config.yaml (`baseline_guess`).
                  A guess alone never triggers a plain BUY, only a promo-level
                  price does.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date

from .climate import MONTHS
from . import currency as cur

CONFIDENCE = {"history": "high", "route": "medium", "fare cache": "medium", "guess": "low"}


@dataclass
class Baseline:
    median: float      # a normal price
    p25: float         # cheap: a quarter of prices were at or below this
    p10: float         # promotion level: only 1 in 10 prices get this low
    low: float         # lowest seen (or expected)
    samples: int
    source: str        # history / route / fare cache / guess

    @property
    def confidence(self) -> str:
        return CONFIDENCE[self.source]

    def to_dict(self) -> dict:
        return {k: round(v) if isinstance(v, float) else v for k, v in self.__dict__.items()}


def _pct(values: list[float], q: float) -> float:
    v = sorted(values)
    if len(v) == 1:
        return v[0]
    pos = (len(v) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def from_values(values: list[float], source: str) -> Baseline:
    return Baseline(median=statistics.median(values), p25=_pct(values, 0.25),
                    p10=_pct(values, 0.10), low=min(values), samples=len(values),
                    source=source)


def season_factor(cfg: dict, month: int) -> float:
    return cfg.get("season_price_factor", {}).get(month, 1.0)


def guess(cfg: dict, origin: str, city_code: str, month: int) -> Baseline | None:
    """Starting figures: typical all-in price per person (fare + bag), return."""
    g = cfg.get("baseline_guess", {})
    per_person = g.get("per_person", {}).get(city_code)
    if not per_person:
        return None
    party = cfg["party"]
    seated = party["adults"] + party["children"]
    pax = seated + party.get("infants", 0)
    extra = cfg["origins"].get(origin, {}).get("extra_cost_per_person", 0) * pax
    median = per_person * seated * season_factor(cfg, month) + extra
    return Baseline(median=median, p25=median * 0.88, p10=median * 0.75,
                    low=median * 0.65, samples=0, source="guess")


def baseline_for(hist: dict, cfg: dict, origin: str, city_code: str, month: str) -> Baseline | None:
    min_samples = cfg.get("alerts", {}).get("min_samples", 4)
    m = int(month[5:])
    key = f"{origin}-{city_code}-{month}"

    # 1. this exact route and month
    samples = [s[1] for s in hist.get("routes", {}).get(key, {}).get("samples", [])]
    if len(samples) >= min_samples:
        return from_values(samples, "history")

    # 2. the same route in other months, adjusted for season
    scaled = []
    for k, r in hist.get("routes", {}).items():
        o, c, ym = k.split("-", 2)
        if o == origin and c == city_code and ym != month:
            f = season_factor(cfg, m) / season_factor(cfg, int(ym[5:]))
            scaled += [s[1] * f for s in r.get("samples", [])]
    if len(scaled) >= min_samples * 3:
        return from_values(samples + scaled, "route")

    # 3. one-off fare-cache bootstrap: a single "cheapest of the month" figure,
    # so treat it as the cheap end of normal, not as the median
    boot = hist.get("bootstrap", {}).get(key)
    if boot:
        cheap = boot["family_total"]
        return Baseline(median=cheap / 0.85, p25=cheap, p10=cheap * 0.88,
                        low=cheap, samples=1, source="fare cache")

    # 4. rough guess
    return guess(cfg, origin, city_code, m)


@dataclass
class Verdict:
    action: str        # BUY NOW / BUY / BUY SOON / WAIT / SKIP
    price_level: str   # promo / cheap / fair / pricey
    valuable: bool
    reasons: list[str]
    baseline: Baseline | None
    saving: float | None   # vs the normal price, MYR

    @property
    def buy(self) -> bool:
        return self.action in ("BUY NOW", "BUY", "BUY SOON")


def cheap_under(b: Baseline, rules: dict | None = None) -> float:
    """Highest price that still counts as cheap: in the cheapest 25% seen AND
    at least 10% under normal. Both are needed, because a quarter of all
    prices are in the cheapest 25% by definition, even when prices hardly move."""
    r = rules or {}
    return min(b.p25, b.median * (1 - r.get("cheap_min_under", 0.10)))


def promo_under(b: Baseline, rules: dict | None = None) -> float:
    """Highest promotion-level price: 25%+ under normal, or in the cheapest
    10% seen AND at least 15% under normal."""
    r = rules or {}
    return max(b.median * (1 - r.get("promo_min_under", 0.25)),
               min(b.p10, b.median * (1 - r.get("promo_pct_min_under", 0.15))))


def price_level(total: float, b: Baseline, rules: dict | None = None) -> str:
    if total <= promo_under(b, rules):
        return "promo"
    if total <= cheap_under(b, rules):
        return "cheap"
    if total <= b.median * 1.05:
        return "fair"
    return "pricey"


def is_valuable(trip, rules: dict) -> tuple[bool, list[str]]:
    """Worth the money: comfortable weather, no big busy period, easy flights."""
    why_not = []
    if trip.comfort < rules.get("min_comfort_buy", 80):
        why_not.append(f"weather comfort only {trip.comfort}/100")
    if trip.peaks and getattr(trip, "peak_penalty", 99) > rules.get("max_peak_penalty_buy", 14):
        why_not.append("busy period: " + ", ".join(trip.peaks))
    if max(trip.fare.transfers_out, trip.fare.transfers_back) > rules.get("max_stops_buy", 1):
        why_not.append("too many stops")
    if trip.convenience < rules.get("min_convenience_buy", 50):
        why_not.append("long, awkward journey")
    return not why_not, why_not


def verdict(trip, b: Baseline | None, rules: dict, today: date | None = None,
            google: str | None = None, insight: dict | None = None) -> Verdict:
    """google: Google Flights' own view of this price ('low' / 'typical' /
    'high', see insights.compare). It can upgrade a price that our young
    baseline cannot judge yet, and it vetoes a plain BUY when Google calls
    prices high."""
    today = today or date.today()
    valuable, why_not = is_valuable(trip, rules)
    days = (trip.fare.depart - today).days
    g_note = None
    if google and insight and insight.get("typical_low"):
        g_note = (f"Google: {google} price (typical {cur.SYM}{insight['typical_low']:,.0f}"
                  f"–{insight['typical_high']:,.0f} for these flights)")
    elif google:
        g_note = f"Google: prices are {google} now"

    if b is None and not google:
        return Verdict("WAIT", "unknown", valuable, ["no baseline yet"], None, None)
    total = trip.family_total
    level = price_level(total, b, rules) if b else "unknown"
    saving = (b.median - total) if b else None
    reasons = []
    if b and saving > 0:
        reasons.append(f"{saving / b.median:.0%} under the normal {cur.SYM}{b.median:,.0f}")
    elif b:
        reasons.append(f"normal price is {cur.SYM}{b.median:,.0f}")
    if b and b.source == "guess":
        reasons.append("baseline is still a rough guess")
    if g_note:
        reasons.append(g_note)
    trusted = b is not None and b.source != "guess"

    if not valuable:
        return Verdict("SKIP", level, False, reasons + why_not, b, saving)
    if level == "promo" and google != "high":
        return Verdict("BUY NOW", level, True, reasons + ["promotion-level price"], b, saving)
    if google == "high":
        return Verdict("WAIT", level, True, reasons + ["wait: Google says prices are high"], b, saving)
    if (level == "cheap" and trusted) or (google == "low" and level in ("cheap", "fair", "unknown")):
        return Verdict("BUY", level, True, reasons, b, saving)
    if level in ("cheap", "fair") and 0 <= days <= rules.get("buy_soon_days", 60):
        return Verdict("BUY SOON", level, True,
                       reasons + [f"only {days} days to go: fares usually climb from here"], b, saving)
    if days > 120:
        reasons.append("still months away: wait for a promotion")
    return Verdict("WAIT", level, True, reasons, b, saving)


# ----------------------------------------------------------- promotions

@dataclass
class Promo:
    airline: str
    routes: list[str]
    avg_discount: float
    best: object        # Trip


def detect_promos(trips, baselines: dict, min_routes: int = 3, min_discount: float = 0.20):
    """An airline sale shows up as the same airline being far under normal on
    several routes or months at once, in the same scan."""
    by_airline: dict[str, dict[str, tuple[float, object]]] = {}
    for t in trips:
        b = baselines.get(t.route_key)
        if not b or b.source == "guess":
            continue
        disc = 1 - t.family_total / b.median
        if disc < min_discount:
            continue
        name = (t.fare.extra.get("airline_names") or [t.fare.airline])[0]
        routes = by_airline.setdefault(name, {})
        if t.route_key not in routes or disc > routes[t.route_key][0]:
            routes[t.route_key] = (disc, t)
    promos = []
    for airline, routes in by_airline.items():
        if len(routes) >= min_routes:
            discs = [d for d, _ in routes.values()]
            best = max(routes.values(), key=lambda x: x[0])[1]
            promos.append(Promo(airline, sorted(routes), sum(discs) / len(discs), best))
    return sorted(promos, key=lambda p: p.avg_discount, reverse=True)


def sale_seasons(cfg: dict, today: date | None = None) -> list[dict]:
    """Known recurring sales (travel fairs etc.) this month or next."""
    today = today or date.today()
    soon = {today.month, today.month % 12 + 1}
    return [s for s in cfg.get("sale_calendar", []) if soon & set(s.get("months", []))]


def month_name(month: str) -> str:
    return f"{MONTHS[int(month[5:]) - 1]} {month[:4]}"
