"""Turn raw fares into what the family really pays and how good the trip is."""

from __future__ import annotations

import math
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
    family_total: float          # MYR, flights for everyone, extras and getting to the airport included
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
    hotel_part: float = 0.0      # estimated, whole stay
    daily_part: float = 0.0      # estimated food, local transport, sights
    peak_penalty: int = 0        # comfort points lost to busy periods
    notes: list[str] = field(default_factory=list)   # e.g. red-eye, school holidays
    pax: int = 1
    verdict: object = None       # baseline.Verdict, set by watch.judge()
    leave: int = 0               # days of leave the dates take (public holidays excluded)
    weekends: int = 0            # full weekends inside the trip
    holidays: list[str] = field(default_factory=list)   # weekday public holidays inside
    busy: list[str] = field(default_factory=list)       # Malaysian school / public holidays inside

    @property
    def per_person(self) -> float:
        return self.family_total / max(1, self.pax)

    @property
    def trip_total(self) -> float:
        """Flights + hotel + daily spending: what the holiday really costs."""
        return self.family_total + self.hotel_part + self.daily_part

    @property
    def per_day(self) -> float:
        return self.trip_total / max(1, self.fare.nights + 1)

    @property
    def route_key(self) -> str:
        """origin-city-YYYY-MM: the unit the price baseline is kept for."""
        return f"{self.fare.origin}-{self.fare.destination}-{self.fare.depart:%Y-%m}"


def _days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def _as_date(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


# ---------------------------------------------------------- travel windows

def travel_windows(cfg: dict) -> list[tuple[date, date, str]]:
    """Date ranges the family can travel in. Empty list = any date.
    `travel.only_school_holidays` picks a school calendar from
    `school_holidays`; `travel.extra_windows` adds your own ranges."""
    t = cfg.get("travel", {}) or {}
    out = []
    cal = t.get("only_school_holidays")
    if cal and cal != "none":
        for w in cfg.get("school_holidays", {}).get(cal, []):
            out.append((_as_date(w["start"]), _as_date(w["end"]), w.get("name", cal)))
    for w in t.get("extra_windows", []) or []:
        out.append((_as_date(w["start"]), _as_date(w["end"]), w.get("name", "your dates")))
    return sorted(out)


def in_windows(depart: date, ret: date, windows) -> bool:
    if not windows:
        return True
    return any(s <= depart and ret <= e for s, e, _ in windows)


def window_months(windows) -> set[str]:
    months = set()
    for s, e, _ in windows:
        for d in _days(s, e):
            months.add(f"{d:%Y-%m}")
    return months


# ----------------------------------------------------------------- scoring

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


def convenience_score(fare: Fare) -> tuple[int, list[str]]:
    notes = []
    score = 100 - 22 * (fare.transfers_out + fare.transfers_back)
    if fare.duration_min:
        # about 13 h of travel for a direct return trip is normal
        extra_h = max(0, fare.duration_min / 60 - 14)
        score -= 3 * extra_h
    hour = fare.extra.get("depart_hour")
    if hour is not None and 0 <= hour < 6:
        score -= 15   # hard on small children, and often a lost first day
        notes.append(f"red-eye: leaves {hour:02d}:{fare.extra.get('depart_minute', 0):02d}")
    return max(0, min(100, round(score))), notes


def is_budget(fare: Fare, cfg: dict) -> bool:
    if fare.airline in set(cfg.get("budget_airlines", [])):
        return True
    names = " ".join(fare.extra.get("airline_names", [])).lower()
    return any(n.lower() in names for n in cfg.get("budget_airline_names", []))


def ground_costs(dest: dict, fare: Fare, cfg: dict) -> tuple[float, float]:
    """Estimated hotel for the stay and daily spending, MYR (config.yaml
    `ground_costs`, used when `estimate_ground_costs` is on). Hotels follow
    the same season as flights."""
    if not cfg.get("estimate_ground_costs", False):
        return 0.0, 0.0
    g = cfg.get("ground_costs", {}).get(dest["code"])
    if not g:
        return 0.0, 0.0
    party = cfg["party"]
    seated = party["adults"] + party["children"]
    rooms = max(1, math.ceil(seated / cfg.get("ground_cost_people_per_room", 4)))
    season = cfg.get("season_price_factor", {}).get(fare.depart.month, 1.0)
    hotel = g["hotel_per_night"] * rooms * season * fare.nights
    child_share = cfg.get("ground_cost_child_share", 0.6)
    daily = g["daily_per_person"] * (party["adults"] + party["children"] * child_share) * (fare.nights + 1)
    return round(hotel), round(daily)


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
        bags = cfg.get("budget_checked_bags")
        if bags is not None:
            extras_part += bags * cfg.get("budget_checked_bag_price", 300)
    origin_cfg = cfg["origins"].get(fare.origin, {})
    transfer_part = (seated + infants) * origin_cfg.get("extra_cost_per_person", 0)

    comf, wnotes = trip_comfort(dest["climate"], fare.depart, fare.ret)
    notes = []
    peaks = overlapping_peaks(cfg.get("peaks", []), dest["country"], fare.depart, fare.ret)
    if travel_windows(cfg):
        # Travelling only in school holidays: school-holiday crowds are a
        # given, not a reason to skip; prices are judged against other
        # school-holiday prices by the baseline anyway.
        school = [p for p in peaks if p.get("kind") == "school"]
        peaks = [p for p in peaks if p.get("kind") != "school"]
        if school:
            notes.append("school holidays: book early, expect families everywhere")
    penalty = sum(p.get("penalty", 0) for p in peaks)
    conv, cnotes = convenience_score(fare)
    hotel, daily = ground_costs(dest, fare, cfg)

    trip = Trip(
        fare=fare, city=dest["name"], country=dest["country"], budget_airline=budget,
        family_total=round(fare_part + extras_part + transfer_part),
        fare_part=round(fare_part), extras_part=round(extras_part),
        transfer_part=round(transfer_part),
        comfort=max(0, comf - penalty), weather_notes=wnotes, peaks=[p["name"] for p in peaks],
        convenience=conv, hotel_part=hotel, daily_part=daily, peak_penalty=penalty,
        notes=notes + cnotes,
    )
    trip.pax = seated + infants
    if cfg.get("trip"):
        from . import leave
        info = leave.describe(fare.depart, fare.ret, cfg)
        trip.leave, trip.weekends, trip.holidays = info["leave"], info["weekends"], info["holidays"]
        trip.busy = info["busy"]
    return trip


def rank_by_price(trips: list[Trip], prefer_within: float = 50, min_comfort: int = 80) -> list[Trip]:
    """Cheapest first among trips with good weather (comfort, after crowd
    penalties, of at least `min_comfort`); the rest follow. Between trips
    whose prices are within `prefer_within` (RM), prefer both weekends and a
    public holiday inside (less leave), then dates outside Malaysian school
    and public holidays (busier from KL), then better weather."""
    if not trips:
        return []
    good = [t for t in trips if t.comfort >= min_comfort] or trips
    best = min(t.family_total for t in good)
    for t in trips:
        t.price_score = 100 * best / t.family_total
        t.value = round(t.price_score, 1)
    band = max(1.0, prefer_within)
    trips.sort(key=lambda t: (t.comfort < min_comfort, int((t.family_total - best) // band),
                              -(t.weekends >= 2) - len(t.holidays), bool(t.busy), -t.comfort,
                              t.family_total))
    min(good, key=lambda t: t.family_total).tags.append("cheapest")
    return trips


def rank(trips: list[Trip], weights: dict) -> list[Trip]:
    """Value score 0-100: what each holiday day costs, the weather, and how
    easy the flights are. Price is scored on the whole trip per day (flights +
    hotel + spending) against the best found, so a cheap flight to an
    expensive city does not win on the flight alone."""
    if not trips:
        return []
    if weights.get("mode") == "price":
        return rank_by_price(trips, weights.get("prefer_within", 50), weights.get("min_comfort", 80))
    best_day = min(t.per_day for t in trips)
    w_price = weights.get("price", 0.45)
    w_comf = weights.get("comfort", 0.40)
    w_conv = weights.get("convenience", 0.15)
    for t in trips:
        t.price_score = 100 * best_day / t.per_day
        t.value = round(w_price * t.price_score + w_comf * t.comfort
                        + w_conv * t.convenience, 1)
    trips.sort(key=lambda t: t.value, reverse=True)

    min(trips, key=lambda t: t.family_total).tags.append("cheapest flights")
    trips[0].tags.append("best value")
    max(trips, key=lambda t: (t.comfort, -t.family_total)).tags.append("nicest weather")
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


def diverse(trips: list[Trip], per_city: int = 3) -> list[Trip]:
    """Keep the ranking order but at most `per_city` trips per city, so one cheap
    destination does not fill the whole list."""
    count: dict = {}
    out = []
    for t in trips:
        if count.get(t.city, 0) < per_city:
            count[t.city] = count.get(t.city, 0) + 1
            out.append(t)
    return out
