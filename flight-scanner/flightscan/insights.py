"""Google's own verdict on a price, through SerpApi's Google Flights API.

Google Flights says whether prices for a search are "low", "typical" or
"high" and gives the typical price range, worked out from years of prices.
That is a far better baseline on day one than a few days of our own scans.

Optional: set SERPAPI_KEY (free plan at serpapi.com). Each lookup costs one
search from the monthly quota, so the scanner looks up only the most
promising route-months, a few a day (google_insights.max_per_day), and
reuses each answer for a week (google_insights.refresh_days).

Runs in the alert job (trusted code only), never next to the scraper.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone

from . import currency as cur

URL = "https://serpapi.com/search.json"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def lookup(trip, cfg: dict, key: str, session=None) -> dict | None:
    """Ask Google (via SerpApi) about this trip's exact search."""
    if session is None:
        import requests
        session = requests
    f = trip.fare
    dests = {d["code"]: d for d in cfg["destinations"]}
    airports = ",".join(dests[f.destination].get("airports", [f.destination]))
    party = cfg["party"]
    stops = cfg["search"].get("max_transfers", 0)
    params = {
        "engine": "google_flights", "type": 1,                 # round trip
        "departure_id": f.origin, "arrival_id": airports,
        "outbound_date": f.depart.isoformat(), "return_date": f.ret.isoformat(),
        "adults": party["adults"], "children": party["children"],
        "infants_on_lap": party.get("infants", 0),
        "stops": {0: 1, 1: 2}.get(stops, 0),                   # 1 = non-stop only
        "currency": cur.CODE, "hl": "en", "gl": "sg", "api_key": key,
    }
    r = session.get(URL, params=params, timeout=40)
    if r.status_code in (401, 403):
        raise RuntimeError("SerpApi refused the key")
    r.raise_for_status()
    pi = (r.json() or {}).get("price_insights") or {}
    rng = pi.get("typical_price_range") or []
    if len(rng) != 2 and not pi.get("price_level"):
        return None
    return {
        "level": (pi.get("price_level") or "").lower() or None,
        "typical_low": rng[0] if len(rng) == 2 else None,
        "typical_high": rng[1] if len(rng) == 2 else None,
        "lowest": pi.get("lowest_price"),
        "dates": f"{f.depart}/{f.ret}",
        "at": _now().isoformat(timespec="minutes"),
    }


def fresh(hist: dict, route_key: str, days: int) -> dict | None:
    ins = hist.get("insights", {}).get(route_key)
    if not ins:
        return None
    if _now() - datetime.fromisoformat(ins["at"]) > timedelta(days=days):
        return None
    return ins


def refresh(trips, hist: dict, cfg: dict, session=None, key: str | None = None) -> int:
    """Look up the best-value route-months that have no fresh answer yet,
    within the daily quota. Returns the number of lookups made."""
    key = key or os.environ.get("SERPAPI_KEY")
    if not key:
        return 0
    g = cfg.get("google_insights", {})
    per_day, refresh_days = g.get("max_per_day", 3), g.get("refresh_days", 7)
    hist.setdefault("insights", {})
    calls = hist.setdefault("insight_calls", {})
    today = date.today().isoformat()
    for d in [d for d in calls if d < today]:
        del calls[d]
    done = 0
    seen = set()
    for t in trips:                       # trips come ranked by value
        if calls.get(today, 0) >= per_day:
            break
        k = t.route_key
        if k in seen or fresh(hist, k, refresh_days):
            continue
        if getattr(t.verdict, "action", "") == "SKIP":
            continue
        seen.add(k)
        calls[today] = calls.get(today, 0) + 1
        try:
            ins = lookup(t, cfg, key, session)
        except Exception as e:  # never let this stop the alerts
            print(f"  ! Google price insight for {k}: {e}")
            continue
        if ins:
            hist["insights"][k] = ins
            done += 1
            print(f"  Google price check (SerpApi) {k} {ins['dates']}: {ins['level'] or '?'}, "
                  f"lowest {ins.get('lowest')}, typical {ins.get('typical_low')}–{ins.get('typical_high')}")
        else:
            print(f"  Google price check (SerpApi) {k}: no price verdict from Google")
    if seen:
        print(f"  SerpApi: {calls.get(today, 0)} of {per_day} lookups used today, {done} answered")
    return done


def compare(trip, ins: dict | None) -> str | None:
    """'low' / 'typical' / 'high' for this trip's own price against Google's
    typical range (Google prices the whole party, so compare the fare part)."""
    if not ins:
        return None
    lo, hi = ins.get("typical_low"), ins.get("typical_high")
    if lo and hi:
        price = trip.fare_part
        if price < lo:
            return "low"
        if price > hi:
            return "high"
        return "typical"
    return ins.get("level")
