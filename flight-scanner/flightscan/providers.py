"""Where fares come from.

TravelpayoutsProvider  Real fares: Aviasales' cache of prices that travellers
                       found in the last few days. Free API token from
                       https://www.travelpayouts.com/ (Tools > API).
DemoProvider           Made-up but realistic-looking fares, so you can try
                       the scanner with no token. Never book from these.
"""

from __future__ import annotations

import hashlib
import os
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta


@dataclass
class Fare:
    origin: str                 # KUL / SIN
    destination: str            # city code, e.g. TYO
    depart: date
    ret: date
    price_per_adult: float      # MYR, return trip, as sold (no extras)
    airline: str                # IATA code of the main carrier
    transfers_out: int
    transfers_back: int
    duration_min: int | None = None   # total flying + connection time, both ways
    link: str | None = None
    source: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def nights(self) -> int:
        return (self.ret - self.depart).days


class ProviderError(RuntimeError):
    pass


class TravelpayoutsProvider:
    URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
    name = "travelpayouts"

    def __init__(self, token: str | None = None, session=None):
        self.token = token or os.environ.get("TRAVELPAYOUTS_TOKEN")
        if not self.token:
            raise ProviderError(
                "No TRAVELPAYOUTS_TOKEN. Get a free one at travelpayouts.com "
                "(Tools > API), then: export TRAVELPAYOUTS_TOKEN=...  "
                "Or run with --demo to try the scanner first.")
        if session is None:
            import requests
            session = requests.Session()
        self.session = session

    def search(self, origin: str, destination: str, month: str,
               max_transfers: int) -> list[Fare]:
        params = {
            "origin": origin,
            "destination": destination,
            "departure_at": month,       # YYYY-MM
            "return_at": month,
            "one_way": "false",
            "direct": "true" if max_transfers == 0 else "false",
            "currency": "myr",
            "sorting": "price",
            "unique": "false",
            "limit": 1000,
            "page": 1,
        }
        r = self.session.get(self.URL, params=params,
                             headers={"X-Access-Token": self.token}, timeout=30)
        if r.status_code == 401:
            raise ProviderError("Travelpayouts rejected the token (401).")
        r.raise_for_status()
        body = r.json()
        if not body.get("success", True):
            raise ProviderError(f"Travelpayouts error: {body.get('error')}")
        return [f for f in (self._parse(origin, destination, row)
                            for row in body.get("data", [])) if f]

    @staticmethod
    def _parse(origin: str, destination: str, row: dict) -> Fare | None:
        try:
            dep = datetime.fromisoformat(row["departure_at"]).date()
            ret = datetime.fromisoformat(row["return_at"]).date()
        except (KeyError, TypeError, ValueError):
            return None
        link = row.get("link")
        return Fare(
            origin=origin,
            destination=destination,
            depart=dep,
            ret=ret,
            price_per_adult=float(row["price"]),
            airline=row.get("airline", "??"),
            transfers_out=int(row.get("transfers") or 0),
            transfers_back=int(row.get("return_transfers") or 0),
            duration_min=row.get("duration"),
            link=f"https://www.aviasales.com{link}" if link else None,
            source="travelpayouts",
            extra={"airports": f"{row.get('origin_airport', origin)}-"
                               f"{row.get('destination_airport', destination)}"},
        )


# ---------------------------------------------------------------- demo data

# Rough round-trip economy level per adult, MYR, from KUL with a budget carrier
_DEMO_BASE = {"TYO": 1500, "OSA": 1400, "SPK": 1750, "FUK": 1650,
              "SEL": 1300, "PUS": 1500, "CJU": 1450}
# Month price level (school holidays, festivals, sakura, autumn leaves)
_DEMO_SEASON = {1: 0.95, 2: 0.9, 3: 1.05, 4: 1.2, 5: 0.95, 6: 1.0,
                7: 1.0, 8: 1.05, 9: 0.9, 10: 1.1, 11: 1.15, 12: 1.35}
_DEMO_CARRIERS = {
    "KUL": {"budget": "D7", "full": ["MH", "JL", "NH", "KE", "OZ"]},
    "SIN": {"budget": "TR", "full": ["SQ", "JL", "NH", "KE", "OZ"]},
}
_DEMO_DIRECT = {  # routes the demo pretends are flown non-stop
    "KUL": {"TYO", "OSA", "SPK", "SEL", "PUS", "CJU"},
    "SIN": {"TYO", "OSA", "FUK", "SPK", "SEL", "PUS", "CJU"},
}


class DemoProvider:
    name = "demo"

    def __init__(self, nights=(6, 11)):
        self.nights = nights

    def search(self, origin: str, destination: str, month: str,
               max_transfers: int) -> list[Fare]:
        seed = int(hashlib.sha1(f"{origin}{destination}{month}".encode()).hexdigest(), 16)
        rnd = random.Random(seed)
        y, m = map(int, month.split("-"))
        base = _DEMO_BASE.get(destination, 1600) * _DEMO_SEASON[m]
        if origin == "SIN":
            base *= 1.05
        direct = destination in _DEMO_DIRECT[origin]
        fares = []
        for i in range(6):
            budget = i % 2 == 0
            day = rnd.randint(1, 20)
            dep = date(y, m, day)
            ret = dep + timedelta(days=rnd.randint(*self.nights))
            stops = 0 if direct else 1
            if not budget and rnd.random() < 0.35:
                stops = 1  # cheaper connection on a full-service airline
            if stops > max_transfers:
                continue
            price = base * (1.0 if budget else 1.55) * rnd.uniform(0.85, 1.25)
            if stops and not budget:
                price *= 0.82
            carriers = _DEMO_CARRIERS[origin]
            airline = carriers["budget"] if budget else rnd.choice(carriers["full"])
            hours = {"TYO": 7, "OSA": 6.5, "SPK": 8, "FUK": 6, "SEL": 6.5,
                     "PUS": 6, "CJU": 6}.get(destination, 7)
            dur = int((hours * 2 + stops * 2 * 3.5) * 60)
            fares.append(Fare(origin, destination, dep, ret, round(price, 0),
                              airline, stops, stops, dur, None, "demo"))
        return fares
