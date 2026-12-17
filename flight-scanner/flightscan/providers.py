"""Where fares come from.

GoogleFlightsProvider  Live Google Flights prices for your exact party (adults
                       and children priced properly), through the open-source
                       fast-flights package. No API key. One request per date
                       pair, so it samples a few dates per month per run and
                       rotates them, like flight-digests does.
TravelpayoutsProvider  Aviasales' cache of prices that travellers found in the
                       last few days: one request covers a whole month, so it
                       is the cheap way to find which dates are low. Free API
                       token from https://www.travelpayouts.com/ (Tools > API).
DemoProvider           Made-up but realistic-looking fares, so you can try
                       the scanner with no token. Never book from these.

With a Travelpayouts token the scanner works in two stages (the "source
chain" idea from flight-finder): the cache finds cheap dates for every month,
then Google Flights re-prices the best ones live and explores more dates.
"""

from __future__ import annotations

import calendar
import hashlib
import os
import random
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from . import currency as cur


@dataclass
class Fare:
    origin: str                 # KUL / SIN
    destination: str            # city code, e.g. TYO
    depart: date
    ret: date
    price_per_adult: float      # config currency (SGD), return trip, as sold (no extras)
    airline: str                # IATA code of the main carrier
    transfers_out: int
    transfers_back: int
    duration_min: int | None = None   # total flying + connection time, both ways
    link: str | None = None
    source: str = ""
    extra: dict = field(default_factory=dict)
    # Set when the source priced the whole party (Google Flights). Then the
    # child-fare guesswork in scoring is skipped.
    price_total: float | None = None

    @property
    def nights(self) -> int:
        return (self.ret - self.depart).days

    def to_dict(self) -> dict:
        d = asdict(self)
        d["depart"], d["ret"] = self.depart.isoformat(), self.ret.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Fare":
        d = dict(d)
        d["depart"], d["ret"] = date.fromisoformat(d["depart"]), date.fromisoformat(d["ret"])
        return cls(**d)


class ProviderError(RuntimeError):
    pass


class TravelpayoutsProvider:
    URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
    name = "travelpayouts"

    def __init__(self, token: str | None = None, session=None, markets: dict | None = None,
                 cfg: dict | None = None, windows=()):
        # Which country's searches the cache comes from. Without it the API
        # may fall back to the Russian market, which has few KL/SG fares.
        self.markets = markets or {}
        # With the leave rules (cfg["trip"]), also pair two one-way tickets:
        # Scoot out and AirAsia back is often cheaper than either's return.
        self.cfg = cfg if cfg and cfg.get("trip") and cfg.get("search", {}).get(
            "combine_one_ways", True) else None
        self.windows = windows
        self._one_ways: dict = {}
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
        """Cached return fares leaving in `month`, coming back that month or
        the next (two requests: trips late in a month return the month after)."""
        y, m = map(int, month.split("-"))
        nxt = f"{y + (m == 12)}-{m % 12 + 1:02d}"
        out, seen = [], set()
        for back in (month, nxt):
            for f in self._search(origin, destination, month, back, max_transfers):
                key = (f.depart, f.ret, f.airline, f.price_per_adult)
                if key not in seen:
                    seen.add(key)
                    out.append(f)
        if self.cfg:
            out += self.combine_one_ways(origin, destination, month, max_transfers, out)
        return out

    def combine_one_ways(self, origin: str, destination: str, month: str, max_transfers: int,
                         returns: list[Fare]) -> list[Fare]:
        """For each date pair that fits your leave: the cheapest one-way out
        plus the cheapest one-way back, kept only when the two cost less than
        any return ticket for those dates."""
        from .leave import trip_pairs
        pairs = trip_pairs(month, self.cfg, windows=self.windows)
        if not pairs:
            return []
        outs = self._one_way(origin, destination, month, max_transfers)
        backs: dict = {}
        for m in sorted({f"{r:%Y-%m}" for _, r in pairs}):
            backs.update(self._one_way(destination, origin, m, max_transfers))
        best_return: dict = {}
        for f in returns:
            k = (f.depart, f.ret)
            best_return[k] = min(best_return.get(k, f.price_per_adult), f.price_per_adult)
        combos = []
        for dep, ret in pairs:
            a, b = outs.get(dep), backs.get(ret)
            if not a or not b:
                continue
            price = a["price"] + b["price"]
            if price >= best_return.get((dep, ret), float("inf")):
                continue
            same = a["airline"] == b["airline"]
            combos.append(Fare(
                origin=origin, destination=destination, depart=dep, ret=ret,
                price_per_adult=price, airline=a["airline"] if same else f"{a['airline']}+{b['airline']}",
                transfers_out=a["transfers"], transfers_back=b["transfers"],
                duration_min=(a["duration"] + b["duration"]) if a["duration"] and b["duration"] else None,
                link=a["link"], source="travelpayouts",
                extra={"two_tickets": True, "return_link": b["link"],
                       "legs": [f"out {a['airline']} {cur.fmt(a['price'])}",
                                f"back {b['airline']} {cur.fmt(b['price'])}"],
                       "airports": a["airports"], "depart_hour": a["hour"], "depart_minute": a["minute"]},
            ))
        return combos

    def _one_way(self, frm: str, to: str, month: str, max_transfers: int) -> dict:
        """Cheapest cached one-way fare per departure day (direct when asked)."""
        key = (frm, to, month, max_transfers)
        if key in self._one_ways:
            return self._one_ways[key]
        params = {"origin": frm, "destination": to, "departure_at": month, "one_way": "true",
                  "direct": "true" if max_transfers == 0 else "false",
                  "currency": cur.CODE.lower(), "sorting": "price", "unique": "false",
                  "limit": 1000, "page": 1}
        market = self.markets.get(frm) or self.markets.get(to)
        if market:
            params["market"] = market
        best: dict = {}
        try:
            r = self.session.get(self.URL, params=params,
                                 headers={"X-Access-Token": self.token}, timeout=30)
            r.raise_for_status()
            rows = (r.json() or {}).get("data", [])
        except Exception as e:  # noqa: BLE001  a one-way gap must not lose the return fares
            print(f"  ! one-way {frm}-{to} {month}: {e}")
            rows = []
        for row in rows:
            try:
                dt = datetime.fromisoformat(row["departure_at"])
                price = float(row["price"])
            except (KeyError, TypeError, ValueError):
                continue
            stops = int(row.get("transfers") or 0)
            if stops > max_transfers:
                continue
            day = dt.date()
            if day not in best or price < best[day]["price"]:
                link = row.get("link")
                best[day] = {"price": price, "airline": row.get("airline", "??"), "transfers": stops,
                             "duration": row.get("duration"), "hour": dt.hour, "minute": dt.minute,
                             "link": f"https://www.aviasales.com{link}" if link else None,
                             "airports": f"{row.get('origin_airport', frm)}-{row.get('destination_airport', to)}"}
        self._one_ways[key] = best
        return best

    def _search(self, origin: str, destination: str, month: str, back: str,
                max_transfers: int) -> list[Fare]:
        params = {
            "origin": origin,
            "destination": destination,
            "departure_at": month,       # YYYY-MM
            "return_at": back,
            "one_way": "false",
            "direct": "true" if max_transfers == 0 else "false",
            "currency": cur.CODE.lower(),
            "sorting": "price",
            "unique": "false",
            "limit": 1000,
            "page": 1,
        }
        if self.markets.get(origin):
            params["market"] = self.markets[origin]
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

    MONTHLY_URL = "https://api.travelpayouts.com/v1/prices/monthly"

    def monthly_lows(self, origin: str, destination: str, max_transfers: int) -> dict[str, Fare]:
        """Cheapest cached return fare per departure month, about a year ahead:
        a quick way to seed the price baseline."""
        r = self.session.get(self.MONTHLY_URL, params={
            "origin": origin, "destination": destination, "currency": cur.CODE.lower()},
            headers={"X-Access-Token": self.token}, timeout=30)
        r.raise_for_status()
        out = {}
        for month, row in (r.json().get("data") or {}).items():
            f = self._parse(origin, destination, row)
            if f and max(f.transfers_out, f.transfers_back) <= max_transfers:
                out[month[:7]] = f
        return out

    @staticmethod
    def _parse(origin: str, destination: str, row: dict) -> Fare | None:
        try:
            dep_dt = datetime.fromisoformat(row["departure_at"])
            dep = dep_dt.date()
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
            transfers_back=int(row.get("return_transfers", row.get("transfers")) or 0),
            duration_min=row.get("duration"),
            link=f"https://www.aviasales.com{link}" if link else None,
            source="travelpayouts",
            extra={"airports": f"{row.get('origin_airport', origin)}-"
                               f"{row.get('destination_airport', destination)}",
                   "depart_hour": dep_dt.hour, "depart_minute": dep_dt.minute},
        )


# ------------------------------------------------------------ Google Flights

def candidate_departures(month: str, nights: tuple[int, int], windows=(),
                         today: date | None = None) -> list[date]:
    """Departure days in a month that are far enough ahead and, with travel
    windows, leave room to be back before the window ends."""
    y, m = map(int, month.split("-"))
    today = today or date.today()
    days = [date(y, m, d) for d in range(1, calendar.monthrange(y, m)[1] + 1)]
    days = [d for d in days if d > today + timedelta(days=2)]
    if windows:
        days = [d for d in days
                if any(s <= d and d + timedelta(days=nights[0]) <= e for s, e, _ in windows)]
    return days


def fit_return(dep: date, nights: int, nights_range: tuple[int, int], windows=()) -> date | None:
    """Return date for `nights`, shortened if needed to stay inside a window."""
    if not windows:
        return dep + timedelta(days=nights)
    for s, e, _ in windows:
        if s <= dep <= e:
            n = min(nights, (e - dep).days)
            return dep + timedelta(days=n) if n >= nights_range[0] else None
    return None


class Health:
    """Counts what happened to each request, so a broken scraper is noticed
    (FareBot's daily canary idea): many requests and zero readable answers
    means Google changed its page or blocked us."""

    def __init__(self):
        self.requests = self.ok = self.empty = self.failed = 0
        self.last_error = ""
        self.seconds = 0.0       # time spent waiting for Google
        self.blocked = False     # Google showed a bot check

    @property
    def broken(self) -> bool:
        # Blocked machines also get "no flights" pages for routes that are
        # flown every day, so mostly-empty answers count as broken too.
        # A bot-check page now and then is normal on GitHub: broken only if
        # it blocked most of the run.
        return (self.blocked and self.ok < 0.25 * self.requests) \
            or (self.requests >= 10 and self.ok < 0.1 * self.requests) \
            or (self.requests >= 5 and self.ok == 0 and self.failed > self.empty)

    def to_dict(self) -> dict:
        return {"requests": self.requests, "ok": self.ok, "empty": self.empty,
                "failed": self.failed, "last_error": self.last_error[:200],
                "seconds": round(self.seconds),
                "blocked": self.blocked, "broken": self.broken}


def _pb_varint(value: int) -> bytes:
    out = b""
    while True:
        byte, value = value & 0x7F, value >> 7
        out += bytes([byte | (0x80 if value else 0)])
        if not value:
            return out


def _pb(field: int, value) -> bytes:
    """One protobuf field: an int (varint) or bytes/str (length-delimited)."""
    if isinstance(value, int):
        return _pb_varint(field << 3) + _pb_varint(value)
    data = value.encode() if isinstance(value, str) else value
    return _pb_varint(field << 3 | 2) + _pb_varint(len(data)) + data


def google_tfs(legs, adults=1, children=0, infants=0, max_stops=None, hours=None,
               one_way=False, seat=1, hide_self_transfer=True) -> str:
    """The `tfs` value of a Google Flights search link.

    Since about 16 Dec 2026 Google answers fast-flights 3.1.0's links with its
    plain home page (no flights, but HTTP 200 and no error). Its own links now
    open with fields 1=28 and 2=2, mark each airport as an airport (1=1) and
    carry 14=1, the layout punitarani/fli 0.11 uses; this builds that layout.

    legs: [(date "YYYY-MM-DD", from IATA, to IATA), ...]. Passengers: 1 adult,
    2 child, 3 infant on a lap. max_stops 0 = direct. hours: (earliest,
    latest) departure hour of the first leg. seat 1 = economy.
    """
    import base64

    body = _pb(1, 28) + _pb(2, 2)
    for i, (day, frm, to) in enumerate(legs):
        seg = _pb(2, day)
        if max_stops is not None:
            seg += _pb(5, max_stops)
        if hours and i == 0:
            seg += _pb(8, hours[0]) + _pb(9, hours[1])
        seg += _pb(13, _pb(1, 1) + _pb(2, frm)) + _pb(14, _pb(1, 1) + _pb(2, to))
        body += _pb(3, seg)
    for kind, n in ((1, adults), (2, children), (3, infants)):
        body += _pb(8, kind) * n
    body += _pb(9, seat) + _pb(14, 1)
    if hide_self_transfer:
        body += _pb(17, 1)
    body += _pb(19, 2 if one_way else 1)
    return base64.urlsafe_b64encode(body).decode().rstrip("=")


def google_url(tfs: str) -> str:
    return f"https://www.google.com/travel/flights?tfs={tfs}&hl=en&curr={cur.CODE}"


def _default_fetch(params: dict):
    # Imported here so the alert job (which holds the secrets) never needs it.
    from primp import Client

    hours = params.get("hours") or {}
    tfs = google_tfs(
        [(params["depart"], params["origin"], params["airport"]),
         (params["ret"], params["airport"], params["origin"])],
        adults=params["adults"], children=params["children"], infants=params["infants"],
        max_stops=params["max_stops"],
        hours=(hours["earliest_departure_hour"], hours["latest_departure_hour"]) if hours else None,
        hide_self_transfer=True,   # no re-checking bags with kids
    )
    url = google_url(tfs)
    # A timeout: without one a single stuck request can hold the job until
    # GitHub kills it. A bot-check page is often a one-off for that session:
    # try once more with a fresh client and no cookies (as punitarani/fli
    # does) before giving up.
    for attempt in range(2):
        client = Client(impersonate="chrome_145", impersonate_os="macos", referer=True,
                        cookie_store=True, timeout=params.get("timeout", 25))
        res = client.get("https://www.google.com/travel/flights",
                         params={"tfs": tfs, "hl": "en", "curr": cur.CODE})
        if res.status_code == 429:
            raise GoogleBlocked("Google rate limit (HTTP 429)")
        if "<title>Verifying" not in (res.text or "")[:5000]:
            return parse_google(res.text), url
        if attempt == 0:
            time.sleep(1.5)
    raise GoogleBlocked("Google showed its bot check ('Verifying...') instead of results")


def parse_google(html: str) -> list:
    """Read the flights out of a Google Flights results page.

    fast-flights 3.1.0 reads only the "other flights" list (payload[3]).
    Google puts the top results in a separate "best flights" list
    (payload[2]), and when every result is there payload[3] is empty. That
    page then crashed ("'NoneType' object is not subscriptable") or looked
    like "no flights". Both lists are read here, as punitarani/fli and
    fast-flights' own later fix do. A fare shown without a price, or one
    odd entry, is skipped instead of losing the whole page.
    """
    import json
    from selectolax.lexbor import LexborHTMLParser

    script = LexborHTMLParser(html).css_first(r"script.ds\:1")
    if script is None:
        raise ValueError("no results data in the page")
    data = script.text().split("data:", 1)[1].rsplit(",", 1)[0]
    if data.endswith("errorHasStatus: true"):
        raise NoFlightsFound("no flights found")
    payload = json.loads(data)
    if not isinstance(payload, list) or len(payload) < 4:
        # 16 Dec 2026: an out-of-date link got Google's home page, whose ds:1
        # holds no result lists. It must count as a failure, not "ok, no fares".
        raise ValueError("Google sent a page without search results (its home page?): "
                         "the search link may be out of date")

    return google_rows(payload)


def google_rows(payload) -> list:
    """The flights in Google's result data (the page's ds:1 block, or the
    GetShoppingResults answer a browser fetches): lists [2] and [3]."""
    from types import SimpleNamespace as NS

    def at(x, *path):
        for i in path:
            if not isinstance(x, list) or len(x) <= i:
                return None
            x = x[i]
        return x

    out, seen = [], set()
    for section in (at(payload, 2, 0), at(payload, 3, 0)):
        for k in section or []:
            try:
                flight, price = k[0], at(k, 1, 0, 1)
                if not price:
                    continue
                segs = [NS(duration=sf[11],
                           departure=NS(time=_js_time(sf[8])),
                           from_code=sf[3], to_code=sf[6])
                        for sf in flight[2]]
                key = (price, tuple((s.from_code, s.to_code, s.departure.time) for s in segs))
                if key in seen:
                    continue
                seen.add(key)
                out.append(NS(type=flight[0], price=price, airlines=flight[1], flights=segs))
            except (IndexError, TypeError, KeyError):
                continue
    return out


def _js_time(value) -> tuple[int, int]:
    """Google drops zero parts of a time: [8] is 08:00, [None, 31] is 00:31."""
    padded = [*(value or []), None, None]
    return (padded[0] or 0, padded[1] or 0)


class NoFlightsFound(Exception):
    """Google answered: no flights for these dates (counted as "no flights")."""


class NoFlights(Exception):
    pass


class GoogleBlocked(RuntimeError):
    """Google answered with a bot check: it is not serving this machine."""


class GoogleFlightsProvider:
    name = "google"

    def __init__(self, cfg: dict, fetch=None, sleep=time.sleep, slot: int | None = None,
                 windows=(), clock=time.monotonic):
        g = cfg.get("google", {})
        self.windows = list(windows)
        party = cfg["party"]
        self.party = (party["adults"], party["children"], party.get("infants", 0))
        self.nights = (cfg["search"]["nights_min"], cfg["search"]["nights_max"])
        self.dates_per_month = g.get("dates_per_route_month", 2)
        self.prefer_weekdays = g.get("prefer_departure_weekdays", [4, 5])
        hours = g.get("departure_hours")
        self.hours = ({"earliest_departure_hour": hours[0], "latest_departure_hour": hours[1]}
                      if hours else {})
        self.delay = g.get("delay_seconds", 2.0)
        self.timeout = g.get("request_timeout_seconds", 25)
        # Hard limits per run, so the job always finishes (and saves what it
        # found) well inside the workflow's 30-minute timeout.
        self.max_requests = g.get("max_requests_per_run", 60)
        self.deadline = clock() + 60 * g.get("time_budget_minutes", 18)
        self.clock = clock
        self.out_of_budget = False
        self.airports = {d["code"]: d.get("airports", [d["code"]]) for d in cfg["destinations"]}
        self.country = {d["code"]: d.get("country") for d in cfg["destinations"]}
        self.cfg = cfg
        limit = g.get("avoid_peak_penalty", 10)
        self.big_peaks = [(date.fromisoformat(str(p["start"])), date.fromisoformat(str(p["end"])),
                           p.get("where", "all")) for p in cfg.get("peaks", [])
                          if p.get("penalty", 0) >= limit and p.get("kind") != "school"]
        self.fetch = fetch or self._fetch_default
        self.sleep = sleep
        # Which dates to sample rotates every 2 hours (one scan), so successive runs
        # cover different days of the month.
        self.slot = slot if slot is not None else int(time.time() // (2 * 3600))
        self.health = Health()
        self._fails_in_row = 0
        self._paused = 0.0
        self.gave_up = False

    @staticmethod
    def _fetch_default(params):
        try:
            return _default_fetch(params)
        except ImportError as e:
            raise RuntimeError("fast-flights is not installed: pip install -r requirements-scan.txt") from e

    # -- date sampling
    def _calm(self, destination: str, dep: date, ret: date) -> bool:
        country = self.country.get(destination)
        return not any(s <= ret and dep <= e and w in ("all", country) for s, e, w in self.big_peaks)

    def sample_dates(self, origin: str, destination: str, month: str) -> list[tuple[date, date]]:
        if self.cfg.get("trip"):
            # only dates that fit your leave; busy periods skipped if possible
            from .leave import trip_pairs
            pairs = trip_pairs(month, self.cfg, windows=self.windows)
            pairs = [p for p in pairs if self._calm(destination, *p)] or pairs
            if not pairs:
                return []
            rnd = random.Random(f"{origin}{destination}{month}{self.slot}")
            cheap_days = [p for p in pairs if p[0].weekday() in self.prefer_weekdays] or pairs
            picks = []
            for i in range(self.dates_per_month):
                picks.append(rnd.choice(cheap_days if i % 2 == 0 else pairs))
            return sorted(set(picks))
        days = candidate_departures(month, self.nights, self.windows)
        # Busy periods (New Year, CNY, Golden Week...) are dear and score
        # badly anyway: spend the searches on other dates when there are any.
        country = self.country.get(destination)
        calm = [d for d in days
                if not any(s <= d + timedelta(days=self.nights[0]) and d <= e and w in ("all", country)
                           for s, e, w in self.big_peaks)]
        days = calm or days
        if not days:
            return []
        rnd = random.Random(f"{origin}{destination}{month}{self.slot}")
        preferred = [d for d in days if d.weekday() in self.prefer_weekdays] or days
        picks = []
        for i in range(self.dates_per_month):
            pool = preferred if i % 2 == 0 else days
            dep = rnd.choice(pool)
            ret = fit_return(dep, rnd.randint(*self.nights), self.nights, self.windows)
            if ret:
                picks.append((dep, ret))
        return sorted(set(picks))

    def search(self, origin: str, destination: str, month: str, max_transfers: int) -> list[Fare]:
        fares = []
        for dep, ret in self.sample_dates(origin, destination, month):
            fares += self.price(origin, destination, dep, ret, max_transfers)
        return fares

    # -- one date pair, every airport of the city
    def price(self, origin, destination, dep, ret, max_transfers) -> list[Fare]:
        out = []
        for airport in self.airports.get(destination, [destination]):
            out += self._one(origin, destination, airport, dep, ret, max_transfers)
        return out

    def _one(self, origin, destination, airport, dep, ret, max_transfers) -> list[Fare]:
        adults, children, infants = self.party
        params = {"origin": origin, "airport": airport, "depart": dep.isoformat(),
                  "ret": ret.isoformat(), "adults": adults, "children": children,
                  "infants": infants, "max_stops": max_transfers, "hours": self.hours,
                  "timeout": self.timeout}
        if self.gave_up or self.out_of_budget:
            return []
        left = self.deadline - self.clock()
        if self.health.requests >= self.max_requests or left <= self._paused:
            self.out_of_budget = True
            return []
        if self._paused:
            self.sleep(self._paused)
        self.health.requests += 1
        t0 = self.clock()
        try:
            result, url = self.fetch(params)
        except Exception as e:  # noqa: BLE001
            self.health.seconds += self.clock() - t0
            if type(e).__name__ in ("FlightsNotFound", "NoFlightsFound"):
                self.health.empty += 1
                self._fails_in_row = 0
                return []
            self.health.failed += 1
            self.health.last_error = f"{type(e).__name__}: {e}"
            if isinstance(e, GoogleBlocked) or type(e).__name__ == "GoogleBlocked":
                self.health.blocked = True
            if self.health.blocked and self.health.ok == 0 and self.health.failed >= 3:
                self.gave_up = True   # a bot check does not lift within one run
                return []
            self._fails_in_row += 1
            if self._fails_in_row >= 5:
                # Blocked or page changed: stop for this run. The next run, 2
                # hours later, is the real back-off; waiting minutes inside a
                # run only burns the job's time.
                self.gave_up = True
                return []
            if self._fails_in_row >= 3:
                self._paused = 30     # one short pause in case it was a blip
            return []
        self.health.seconds += self.clock() - t0
        self._fails_in_row, self._paused = 0, 0.0
        self.health.ok += 1
        self.sleep(self.delay)
        return [f for f in (self._to_fare(r, origin, destination, airport, dep, ret, url)
                            for r in result) if f]

    @staticmethod
    def _to_fare(r, origin, destination, airport, dep, ret, url) -> Fare | None:
        if not getattr(r, "price", None):
            return None
        segs = list(getattr(r, "flights", []) or [])
        stops = max(0, len(segs) - 1)
        flying = sum((s.duration or 0) for s in segs)
        names = list(getattr(r, "airlines", []) or [])
        code = r.type if r.type and r.type != "multi" else (names[0] if names else "??")
        extra = {"airports": f"{origin}-{airport}", "airline_names": names}
        try:   # local departure time of the first flight, to spot red-eyes
            h, mnt = segs[0].departure.time
            extra.update(depart_hour=int(h), depart_minute=int(mnt))
        except (IndexError, AttributeError, TypeError, ValueError):
            pass
        return Fare(
            origin=origin, destination=destination, depart=dep, ret=ret,
            price_per_adult=0.0, price_total=float(r.price), airline=code,
            transfers_out=stops, transfers_back=stops,   # return leg assumed similar
            duration_min=int(flying * 2 + stops * 2 * 90) if flying else None,
            link=url, source="google", extra=extra,
        )


# ---------------------------------------------------------------- demo data

# Rough round-trip economy level per adult, MYR, from KUL with a budget carrier
_DEMO_BASE = {"TYO": 1500, "OSA": 1400, "SPK": 1750, "FUK": 1650,
              "SEL": 1300, "PUS": 1500, "CJU": 1450, "TPE": 1050, "KHH": 1100, "BJS": 1250,
              "SYD": 1900, "MEL": 1900, "BNE": 1800, "PER": 1300, "OOL": 1700, "ADL": 2000}
# Month price level (school holidays, festivals, sakura, autumn leaves)
_DEMO_SEASON = {1: 0.95, 2: 0.9, 3: 1.05, 4: 1.2, 5: 0.95, 6: 1.0,
                7: 1.0, 8: 1.05, 9: 0.9, 10: 1.1, 11: 1.15, 12: 1.35}
_DEMO_CARRIERS = {
    "KUL": {"budget": "D7", "full": ["MH", "JL", "NH", "KE", "OZ"]},
    "SIN": {"budget": "TR", "full": ["SQ", "JL", "NH", "KE", "OZ"]},
}
_DEMO_FULL_BY_COUNTRY = {  # full-service airlines that fly each country
    "JP": ["JL", "NH"], "KR": ["KE", "OZ"], "TW": ["CI", "BR", "JX"], "AU": ["QF"],
    "CN": ["CA", "CZ", "MU"],
}
_DEMO_COUNTRY = {"TYO": "JP", "OSA": "JP", "SPK": "JP", "FUK": "JP",
                 "SEL": "KR", "PUS": "KR", "CJU": "KR", "TPE": "TW", "KHH": "TW", "BJS": "CN",
                 "SYD": "AU", "MEL": "AU", "BNE": "AU", "PER": "AU", "OOL": "AU", "ADL": "AU"}
_DEMO_DIRECT = {  # routes the demo pretends are flown non-stop
    "KUL": {"TYO", "OSA", "SPK", "SEL", "PUS", "CJU", "TPE", "KHH", "BJS", "SYD", "MEL", "PER", "OOL"},
    "SIN": {"TYO", "OSA", "FUK", "SPK", "SEL", "PUS", "CJU", "TPE", "KHH", "BJS",
            "SYD", "MEL", "BNE", "PER", "OOL", "ADL"},
}


class DemoProvider:
    """Made-up fares. Prices wobble from run to run (a new "run" every 6 hours,
    or set FLIGHTSCAN_DEMO_SLOT), and now and then a budget airline holds a
    sale, so the baseline, BUY alerts and promotion detector can be tried."""
    name = "demo"

    def __init__(self, nights=(6, 11), slot: int | None = None, windows=(), cfg: dict | None = None):
        self.nights = nights
        self.cfg = cfg if cfg and cfg.get("trip") else None
        self.windows = list(windows)
        env = os.environ.get("FLIGHTSCAN_DEMO_SLOT")
        self.slot = slot if slot is not None else int(env) if env else int(time.time() // 21600)

    def _sale(self, origin: str) -> float:
        rnd = random.Random(f"sale{self.slot}{origin}")
        return 0.68 if rnd.random() < 0.06 else 1.0

    def search(self, origin: str, destination: str, month: str,
               max_transfers: int) -> list[Fare]:
        seed = int(hashlib.sha1(f"{origin}{destination}{month}".encode()).hexdigest(), 16)
        rnd = random.Random(seed)
        wobble = random.Random(f"{seed}{self.slot}")
        y, m = map(int, month.split("-"))
        base = cur.from_myr(_DEMO_BASE.get(destination, 1600)) * _DEMO_SEASON[m]
        if origin == "SIN":
            base *= 1.05
        direct = destination in _DEMO_DIRECT[origin]
        sale = self._sale(origin)
        fares = []
        if self.cfg:
            from .leave import trip_pairs
            pairs = trip_pairs(month, self.cfg, today=date(2000, 1, 1), windows=self.windows)
            days = None
        else:
            pairs = None
            days = candidate_departures(month, self.nights, self.windows, today=date(2000, 1, 1))
        if not (pairs or days):
            return []
        for i in range(6):
            budget = i % 2 == 0
            if pairs:
                dep, ret = rnd.choice(pairs)
            else:
                dep = rnd.choice(days)
                ret = fit_return(dep, rnd.randint(*self.nights), self.nights, self.windows)
            if not ret:
                continue
            stops = 0 if direct else 1
            if not budget and rnd.random() < 0.35:
                stops = 1  # cheaper connection on a full-service airline
            if stops > max_transfers:
                continue
            price = base * (1.0 if budget else 1.55) * rnd.uniform(0.85, 1.25)
            price *= wobble.uniform(0.9, 1.12)
            if budget:
                price *= sale
            if stops and not budget:
                price *= 0.82
            carriers = _DEMO_CARRIERS[origin]
            home = "MH" if origin == "KUL" else "SQ"
            full = [home] + _DEMO_FULL_BY_COUNTRY.get(_DEMO_COUNTRY.get(destination), carriers["full"])
            airline = carriers["budget"] if budget else rnd.choice(full)
            hours = {"TYO": 7, "OSA": 6.5, "SPK": 8, "FUK": 6, "SEL": 6.5,
                     "PUS": 6, "CJU": 6, "TPE": 4.5, "KHH": 4, "BJS": 6.5, "SYD": 8, "MEL": 8,
                     "BNE": 7.5, "PER": 5, "OOL": 7.5, "ADL": 7}.get(destination, 7)
            dur = int((hours * 2 + stops * 2 * 3.5) * 60)
            # budget long-haul flights from KUL often leave around midnight
            dep_hour = rnd.choice([0, 1, 23]) if budget and hours > 6 else rnd.choice([8, 9, 10, 14])
            fares.append(Fare(origin, destination, dep, ret, round(price, 0),
                              airline, stops, stops, dur, None, "demo",
                              extra={"depart_hour": dep_hour, "depart_minute": 15}))
        return fares
