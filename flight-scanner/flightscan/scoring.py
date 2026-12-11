"""Turn raw fares into what the family really pays and how good the trip is."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from .climate import MONTHS, comfort
from .providers import Fare


@dataclass
class Trip:
    fare: Fare
    city: str
    country: str
    budget_airline: bool
    family_total: float          # MYR, everyone, extras and getting to the airport included
    fare_part: float
    extras_part: float
    transfer_part: float
    comfort: int                 # 0-100 after crowd penalties
    weather_notes: list[str]
    peaks: list[str]
    convenience: int             # 0-100
    price_score: float = 0.0
    value: float = 0.0
    tags: list[str] = field(default_factory=list)

    @property
    def per_person(self) -> float:
        return self.family_total / max(1, self.pax)

    @property
    def route_key(self) -> str:
        """origin-city-YYYY-MM: the unit the price baseline is kept for."""
        return f"{self.fare.origin}-{self.fare.destination}-{self.fare.depart:%Y-%m}"

    pax: int = 1
    verdict: object = None   # baseline.Verdict, set by watch.judge()


def _days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def trip_comfort(climate_key: str, depart: date, ret: date) -> tuple[int, list[str]]:
    """Average comfort over the days actually spent there."""
    scores, notes = [], []
    for d in _days(depart, ret):
        c = comfort(climate_key, d.month)
        scores.append(c.score)
        for n in c.notes:
            if n not in notes:
                notes.append(n)
    return round(sum(scores) / len(scores)), notes


def overlapping_peaks(peaks: list[dict], country: str, depart: date, ret: date):
    hits = []
    for p in peaks:
        where = p.get("where", "all")
        if where not in ("all", country):
            continue
        start, end = _as_date(p["start"]), _as_date(p["end"])
        if depart <= end and ret >= start:
            hits.append(p)
    return hits


def _as_date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def convenience_score(fare: Fare) -> int:
    score = 100 - 22 * (fare.transfers_out + fare.transfers_back)
    if fare.duration_min:
        # about 13 h of travel for a direct return trip is normal
        extra_h = max(0, fare.duration_min / 60 - 14)
        score -= 3 * extra_h
    return max(0, min(100, round(score)))


def is_budget(fare: Fare, cfg: dict) -> bool:
    if fare.airline in set(cfg.get("budget_airlines", [])):
        return True
    names = " ".join(fare.extra.get("airline_names", [])).lower()
    return any(n.lower() in names for n in cfg.get("budget_airline_names", []))


def build_trip(fare: Fare, dest: dict, cfg: dict) -> Trip:
    party = cfg["party"]
    adults, children, infants = party["adults"], party["children"], party.get("infants", 0)
    budget = is_budget(fare, cfg)
    if fare.price_total:   # the source priced the whole party already
        fare_part = fare.price_total
    else:
        child_factor = party["child_fare_budget"] if budget else party["child_fare_full_service"]
        fare_part = fare.price_per_adult * (adults + children * child_factor
                                            + infants * party.get("infant_fare", 0.1))
    seated = adults + children
    extras_part = 0.0
    if budget:
        extras_part = seated * sum(cfg.get("budget_extras_per_person", {}).values())
    origin_cfg = cfg["origins"].get(fare.origin, {})
    transfer_part = (seated + infants) * origin_cfg.get("extra_cost_per_person", 0)

    comf, notes = trip_comfort(dest["climate"], fare.depart, fare.ret)
    peaks = overlapping_peaks(cfg.get("peaks", []), dest["country"], fare.depart, fare.ret)
    comf = max(0, comf - sum(p.get("penalty", 0) for p in peaks))

    trip = Trip(
        fare=fare, city=dest["name"], country=dest["country"], budget_airline=budget,
        family_total=round(fare_part + extras_part + transfer_part),
        fare_part=round(fare_part), extras_part=round(extras_part),
        transfer_part=round(transfer_part),
        comfort=comf, weather_notes=notes, peaks=[p["name"] for p in peaks],
        convenience=convenience_score(fare),
    )
    trip.pax = seated + infants
    return trip


def rank(trips: list[Trip], weights: dict) -> list[Trip]:
    """Value score 0-100. Price is scored against the cheapest family total
    found, so the cheapest trip gets 100 and one costing twice as much gets 50."""
    if not trips:
        return []
    cheapest = min(t.family_total for t in trips)
    w_price = weights.get("price", 0.45)
    w_comf = weights.get("comfort", 0.40)
    w_conv = weights.get("convenience", 0.15)
    for t in trips:
        t.price_score = 100 * cheapest / t.family_total
        t.value = round(w_price * t.price_score + w_comf * t.comfort
                        + w_conv * t.convenience, 1)
    trips.sort(key=lambda t: t.value, reverse=True)

    by_cost = sorted(trips, key=lambda t: t.family_total)
    by_cost[0].tags.append("cheapest")
    trips[0].tags.append("best value")
    best_comfort = max(trips, key=lambda t: (t.comfort, -t.family_total))
    best_comfort.tags.append("nicest weather")
    return trips


def best_per(trips: list[Trip], key) -> dict:
    """First (= highest value) trip for each key, e.g. (city, month)."""
    out: dict = {}
    for t in trips:
        out.setdefault(key(t), t)
    return out


def month_label(month: str) -> str:
    y, m = month.split("-")
    return f"{MONTHS[int(m) - 1]} {y}"
