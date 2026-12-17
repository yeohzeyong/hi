"""Diagnose Google Flights from wherever this runs (e.g. the GitHub runner):
try one well-known direct route several ways, from the simplest query to the
exact family query the scanner sends, and show what Google answers.

    python -m flightscan probe
"""

from __future__ import annotations

import re
from datetime import date, timedelta


def _variants(dep: str, ret: str):
    """(name, tfs) pairs: fast-flights' old link once, then the scanner's own."""
    from fast_flights import FlightQuery, Passengers, create_query

    from .providers import google_tfs

    old = create_query(flights=[FlightQuery(date=dep, from_airport="KUL", to_airport="NRT"),
                                FlightQuery(date=ret, from_airport="NRT", to_airport="KUL")],
                       trip="round-trip", seat="economy", passengers=Passengers(adults=1),
                       language="en", currency="MYR").params()["tfs"]

    def q(dest="NRT", one_way=False, **kw):
        legs = [(dep, "KUL", dest)] + ([] if one_way else [(ret, dest, "KUL")])
        return google_tfs(legs, one_way=one_way, **kw)
    return [
        ("fast-flights 3.1.0 link, 1 adult (old)", old),
        ("1 adult, one-way", q(one_way=True, hide_self_transfer=False)),
        ("1 adult, round trip", q(hide_self_transfer=False)),
        ("2A+2C, round trip", q(adults=2, children=2, hide_self_transfer=False)),
        ("2A+2C, direct", q(adults=2, children=2, max_stops=0, hide_self_transfer=False)),
        ("scanner's exact query", q(adults=2, children=2, max_stops=0)),
        ("scanner's query to TPE", q(dest="TPE", adults=2, children=2, max_stops=0)),
        ("1 adult, departures 07-22", q(max_stops=0, hours=(7, 22))),
    ]


def run(days_ahead: int = 45) -> int:
    from .providers import parse_google
    from primp import Client

    dep = date.today() + timedelta(days=days_ahead)
    ret = dep + timedelta(days=7)
    print(f"Probe: KUL ⇄ Tokyo/Taipei, {dep} → {ret}")
    tries = [(n, q, {}) for n, q in _variants(dep.isoformat(), ret.isoformat())]
    base = tries[2][1]
    own = ("CBwQAhoeEgoyMDI3LTAxLTMxagcIARIDS1VMcgcIARIDTlJUGh4SCjIwMjctMDItMDdqBwgBEgNOUlRyBwgBEgNLVUxAAUgBcAGCAQsI____________AZgBAQ")
    tries = [("Google's own link, /search", own, {"_path": "/search"}),
             ("our link, /search", base, {"_path": "/search"})] + tries
    tries += [("1 adult, round trip, gl=US", base, {"gl": "US"}),
              ("1 adult, round trip, gl=MY", base, {"gl": "MY"}),
              ("1 adult, round trip, gl=MY, no curr", base, {"gl": "MY", "curr": None})]
    for name, query, extra in tries:
        client = Client(impersonate="chrome_145", impersonate_os="macos", referer=True,
                        cookie_store=True, timeout=25)
        try:
            path = extra.get("_path", "")
            res = client.get("https://www.google.com/travel/flights" + path,
                             params={k: v for k, v in {"tfs": query, "hl": "en", "curr": "MYR",
                                                       **extra}.items() if v and k != "_path"})
        except Exception as e:  # noqa: BLE001
            print(f"- {name}: request failed: {type(e).__name__}: {e}")
            continue
        html = res.text or ""
        keys = re.findall(r"AF_initDataCallback\(\{key: '([^']+)'.*?data:(.*?), sideChannel", html, re.S)
        print(f"    url {str(getattr(res, 'url', ''))[:120]}")
        print("    data blocks: " + ", ".join(f"{k} {len(d):,}" for k, d in keys)
              + f" · KUL x{html.count('KUL')} · NRT x{html.count('NRT')} · MYR x{html.count('MYR')}")
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        info = f"HTTP {res.status_code}, {len(html)} bytes, title {title.group(1)[:60]!r}" if title \
            else f"HTTP {res.status_code}, {len(html)} bytes"
        try:
            flights = parse_google(html)
            direct = [f for f in flights if len(getattr(f, "flights", []) or []) == 1]
            cheapest = min((f.price for f in flights if f.price), default=None)
            print(f"- {name}: OK {len(flights)} results ({len(direct)} direct), "
                  f"cheapest {cheapest} · {info}")
            if not flights:
                _shape(html)
        except Exception as e:  # noqa: BLE001
            print(f"- {name}: {type(e).__name__}: {str(e)[:80]} · {info}")
            if "ds:1" not in html:
                print("    page has no results block; start: "
                      + re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))[:200])
    _probe_feeds()
    return 0


def _shape(html: str) -> None:
    """Google answered but nothing was read: print the layout of its data so a
    changed page can be fixed from the log alone."""
    import json
    from selectolax.lexbor import LexborHTMLParser

    script = LexborHTMLParser(html).css_first(r"script.ds\:1")
    if script is None:
        print("    no ds:1 block")
        return
    try:
        payload = json.loads(script.text().split("data:", 1)[1].rsplit(",", 1)[0])
    except Exception as e:  # noqa: BLE001
        print(f"    ds:1 not JSON: {e}")
        return

    def sketch(x, depth=0):
        if isinstance(x, list):
            if depth >= 3:
                return f"[{len(x)}]"
            return "[" + ", ".join(sketch(v, depth + 1) for v in x[:12]) + (", …" if len(x) > 12 else "") + "]"
        return repr(x)[:24]
    print(f"    payload has {len(payload)} parts")
    for i, part in enumerate(payload[:8]):
        print(f"    [{i}] {sketch(part)[:400]}")
    for i in (2, 3):
        try:
            first = payload[i][0][0]
            print(f"    first of [{i}][0]: {json.dumps(first)[:1500]}")
        except Exception:  # noqa: BLE001
            pass
    # where do prices sit? look for any list [None, <int>] under a [[...]] at depth 2-4
    text = json.dumps(payload)
    print(f"    payload {len(text):,} chars; 'MYR' x{text.count('MYR')}; 'NRT' x{text.count('NRT')}; "
          f"'TPE' x{text.count('TPE')}")


def _probe_feeds() -> None:
    """Can this machine read the deal sites' feeds, and what would match?"""
    from pathlib import Path

    import yaml

    from . import feeds
    cfg = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text())
    print("Deal feeds:")
    for f in (cfg.get("deal_feeds") or {}).get("feeds") or feeds.DEFAULT_FEEDS:
        try:
            if f.get("telegram"):
                body = feeds._fetch(f"https://t.me/s/{f['telegram']}")
                posts = feeds.parse_telegram(body, f["name"])
            else:
                body = feeds._fetch(f["url"])
                posts = feeds.parse(body, f["name"]) or feeds.parse_html(body, f["name"], f["url"])
        except Exception as e:  # noqa: BLE001
            print(f"- {f['name']}: {type(e).__name__}: {str(e)[:100]}")
            continue
        for p in posts:
            p.currency = f.get("currency", "")
            p.origin = f.get("from", "")
        kinds = {id(p): feeds.classify(p, cfg) for p in posts}
        hits = [p for p in posts if kinds[id(p)]]
        newest = max((p.published for p in posts if p.published), default=None)
        print(f"- {f['name']}: {len(posts)} posts, newest {newest}, {len(hits)} for you")
        if not posts:
            print(f"    nothing readable ({len(str(body)):,} characters, "
                  f"{str(body).count('<item')} <item>, {str(body).count('<entry')} <entry>); it starts: "
                  + re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(body)[:3000]))[:160])
        for p in hits[:5] + [p for p in posts if not kinds[id(p)]][:3]:
            print(f"    {kinds[id(p)] or '-':8} {p.title[:600 if kinds[id(p)] else 110]}")
            if p.line:
                print(f"             because of: {p.line[:300]}")
