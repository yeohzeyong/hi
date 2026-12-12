"""Diagnose Google Flights from wherever this runs (e.g. the GitHub runner):
try one well-known direct route several ways, from the simplest query to the
exact family query the scanner sends, and show what Google answers.

    python -m flightscan probe
"""

from __future__ import annotations

import re
from datetime import date, timedelta


def _variants(dep: str, ret: str):
    from fast_flights import FlightQuery, Passengers, create_query

    def q(trip="round-trip", pax=(1, 0), stops=None, hide=False, lang="en", cur="MYR",
          dest="NRT"):
        legs = [FlightQuery(date=dep, from_airport="KUL", to_airport=dest)]
        if trip == "round-trip":
            legs.append(FlightQuery(date=ret, from_airport=dest, to_airport="KUL"))
        return create_query(flights=legs, trip=trip, seat="economy",
                            passengers=Passengers(adults=pax[0], children=pax[1]),
                            language=lang, currency=cur, max_stops=stops,
                            hide_separate_and_self_transfer=hide)
    return [
        ("1 adult, one-way, defaults", q(trip="one-way", lang="", cur="")),
        ("1 adult, one-way, en/MYR", q(trip="one-way")),
        ("1 adult, round trip", q()),
        ("2A+2C, round trip", q(pax=(2, 2))),
        ("2A+2C, max_stops=0", q(pax=(2, 2), stops=0)),
        ("2A+2C, max_stops=1", q(pax=(2, 2), stops=1)),
        ("2A+2C, hide self-transfer", q(pax=(2, 2), hide=True)),
        ("scanner's exact query", q(pax=(2, 2), stops=0, hide=True)),
        ("scanner's query to TPE", q(pax=(2, 2), stops=0, hide=True, dest="TPE")),
    ]


def run(days_ahead: int = 45) -> int:
    from fast_flights.parser import parse
    from primp import Client

    dep = date.today() + timedelta(days=days_ahead)
    ret = dep + timedelta(days=7)
    print(f"Probe: KUL ⇄ Tokyo/Taipei, {dep} → {ret}")
    for name, query in _variants(dep.isoformat(), ret.isoformat()):
        client = Client(impersonate="chrome_145", impersonate_os="macos", referer=True,
                        cookie_store=True, timeout=25)
        try:
            res = client.get("https://www.google.com/travel/flights", params=query.params())
        except Exception as e:  # noqa: BLE001
            print(f"- {name}: request failed: {type(e).__name__}: {e}")
            continue
        html = res.text or ""
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        info = f"HTTP {res.status_code}, {len(html)} bytes, title {title.group(1)[:60]!r}" if title \
            else f"HTTP {res.status_code}, {len(html)} bytes"
        try:
            flights = parse(html)
            direct = [f for f in flights if len(getattr(f, "flights", []) or []) == 1]
            cheapest = min((f.price for f in flights if f.price), default=None)
            print(f"- {name}: OK {len(flights)} results ({len(direct)} direct), "
                  f"cheapest {cheapest} · {info}")
        except Exception as e:  # noqa: BLE001
            print(f"- {name}: {type(e).__name__}: {str(e)[:80]} · {info}")
            if "ds:1" not in html:
                print("    page has no results block; start: "
                      + re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))[:200])
    _probe_feeds()
    return 0


def _probe_feeds() -> None:
    """Can this machine read the deal sites' feeds, and what would match?"""
    from pathlib import Path

    import yaml

    from . import feeds
    cfg = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text())
    print("Deal feeds:")
    for f in (cfg.get("deal_feeds") or {}).get("feeds") or feeds.DEFAULT_FEEDS:
        try:
            posts = feeds.parse(feeds._fetch(f["url"]), f["name"])
        except Exception as e:  # noqa: BLE001
            print(f"- {f['name']}: {type(e).__name__}: {str(e)[:100]}")
            continue
        hits = [p for p in posts if feeds.matches(p, cfg)]
        newest = max((p.published for p in posts if p.published), default=None)
        print(f"- {f['name']}: {len(posts)} posts, newest {newest}, {len(hits)} for you")
        for p in posts[:5]:
            print(f"    {'*' if p in hits else ' '} {p.title[:110]}")
    # Raw answers, to see bot checks and find working feed addresses.
    import requests
    for url in ["https://www.secretflying.com/feed/", "https://www.secretflying.com/posts/feed/",
                "https://www.secretflying.com/asia-deals/feed/", "https://secretflying.com/feed/",
                "https://www.secretflying.com/feed/?type=rss2"]:
        try:
            r = requests.get(url, timeout=15, headers={"User-Agent": feeds.UA})
            body = re.sub(r"\s+", " ", r.text[:300])
            print(f"- {url}: HTTP {r.status_code}, {r.headers.get('content-type')}, "
                  f"{len(r.text)} bytes, {len(feeds.parse(r.text, 'x'))} posts · {body[:160]!r}")
        except Exception as e:  # noqa: BLE001
            print(f"- {url}: {type(e).__name__}: {str(e)[:100]}")
