"""Family flight scanner.

  python -m flightscan seasons                  which months are comfortable
  python -m flightscan scan [--demo]            find and rank trips, buy/wait verdicts
  python -m flightscan watch [--demo]           scan + update baseline + alerts
  python -m flightscan baseline [--bootstrap]   show (or seed) the price baseline
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from .baseline import baseline_for, cheap_under, month_name, promo_under
from .climate import comfortable_months
from .providers import (DemoProvider, Fare, GoogleFlightsProvider, ProviderError,
                        TravelpayoutsProvider)
from .report import google_flights_link, print_seasons, print_trips, write_html
from . import insights
from . import currency as cur
from .scoring import build_trip, in_windows, rank, travel_windows, window_months
from . import leave
from .planner import plan_google, remember
from .watch import (Msg, find_deals, send_document, format_alert, format_digest, format_promo, health_messages,
                    judge, load_history, new_promos, save_history, send, update_history)

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    cur.configure(cfg)
    return cfg


def upcoming_months(n: int, today: date | None = None) -> list[str]:
    today = today or date.today()
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        m += 1
        if m > 12:
            y, m = y + 1, 1
        out.append(f"{y:04d}-{m:02d}")
    return out


def plan_searches(cfg: dict, months: list[str], origins: list[str], cities: list[str] | None):
    """(origin, destination dict, month) for every comfortable city-month,
    inside your travel windows if you set any."""
    min_w = cfg["search"].get("min_weather_score", 70)
    windows = travel_windows(cfg)
    if windows:
        allowed = window_months(windows)
        months = [m for m in months if m in allowed]
    jobs = []
    for dest in cfg["destinations"]:
        if cities and dest["code"] not in cities and dest["name"].lower() not in cities:
            continue
        good = set(comfortable_months(dest["climate"], min_w))
        for month in months:
            if int(month[5:]) in good:
                for o in origins:
                    jobs.append((o, dest, month))
    return jobs


def _apply_args(args, cfg):
    if getattr(args, "adults", None) is not None:
        cfg["party"]["adults"] = args.adults
    if getattr(args, "children", None) is not None:
        cfg["party"]["children"] = args.children
    if getattr(args, "allow_stops", False):
        cfg["search"]["max_transfers"] = 1
        cfg.setdefault("alerts", {})["max_stops_buy"] = 1


def _months_and_jobs(args, cfg):
    s = cfg["search"]
    months = args.months or upcoming_months(s.get("months_ahead", 12))
    origins = args.origins or list(cfg["origins"])
    cities = [c.upper() if len(c) == 3 else c.lower() for c in (args.cities or [])] or None
    return months, plan_searches(cfg, months, origins, cities)


def _google_available() -> bool:
    try:
        import fast_flights  # noqa: F401
        return True
    except ImportError:
        return False


def _markets(cfg: dict) -> dict:
    """Fare-cache market per origin, e.g. {"KUL": "my", "SIN": "sg"}."""
    return {code: o["market"] for code, o in cfg.get("origins", {}).items() if o.get("market")}


def fetch_fares(args, cfg) -> dict | None:
    """Collect raw fares. Returns {"fares", "months", "provider", "health"}."""
    s = cfg["search"]
    max_t = s.get("max_transfers", 0)
    months, jobs = _months_and_jobs(args, cfg)
    source = "demo" if args.demo else (args.source or cfg.get("source", "auto"))
    token = os.environ.get("TRAVELPAYOUTS_TOKEN")
    print(f"Scanning {len(jobs)} comfortable route-months "
          f"({'direct only' if max_t == 0 else f'up to {max_t} stop'}) via {source} …")

    def run(provider):
        out = []
        for origin, dest, month in jobs:
            try:
                out += provider.search(origin, dest["code"], month, max_t)
            except Exception as e:  # keep going with the other routes
                print(f"  ! {origin}-{dest['code']} {month}: {e}", file=sys.stderr)
        return out

    health = None
    windows = travel_windows(cfg)
    if windows:
        print("Only inside: " + "; ".join(f"{n} {a:%d %b}–{b:%d %b %Y}" for a, b, n in windows))
    if source == "demo":
        fares, name = run(DemoProvider((s["nights_min"], s["nights_max"]), windows=windows,
                                       cfg=cfg)), "demo"
    elif source == "travelpayouts" or (source == "auto" and token):
        shard, shards = _shard(args)
        if shard > 0 and source == "auto" and _google_available():
            # the other parallel jobs only explore with Google
            g = GoogleFlightsProvider(cfg, windows=windows)
            more, checked = _explore_with_google(g, jobs, load_history(_history_path(args)),
                                                 cfg, windows, max_t, (shard, shards))
            _google_summary(g)
            return {"fares": more, "months": months, "provider": "travelpayouts + google",
                    "health": g.health.to_dict(), "checked": checked}
        try:
            fares = run(TravelpayoutsProvider(markets=_markets(cfg), cfg=cfg, windows=windows))
        except ProviderError as e:
            print(e, file=sys.stderr)
            return None
        routes = {(f.origin, f.destination, f"{f.depart:%Y-%m}") for f in fares}
        print(f"  Fare cache: {len(fares)} fares for {len(routes)} of {len(jobs)} route-months")
        pairs = [f for f in fares if f.extra.get("two_tickets")]
        if pairs:
            best = min(pairs, key=lambda f: f.price_per_adult)
            print(f"  … {len(pairs)} of them are two one-way tickets cheaper than a return; best "
                  f"{best.origin}-{best.destination} {best.depart}/{best.ret} {cur.fmt(best.price_per_adult)} "
                  f"({', '.join(best.extra['legs'])})")
        name = "travelpayouts"
        if source == "auto" and _google_available():
            # The cache only holds what Aviasales users searched in the last
            # 48 hours: few KL/SG fares. Re-price its best finds live, then
            # spend the rest of Google's budget exploring as without a token.
            g = GoogleFlightsProvider(cfg, windows=windows)
            fares = _verify_with_google(fares, cfg, g)
            more, checked = _explore_with_google(g, jobs, load_history(_history_path(args)),
                                                 cfg, windows, max_t, (shard, shards))
            _google_summary(g)
            return {"fares": fares + more, "months": months, "provider": "travelpayouts + google",
                    "health": g.health.to_dict(), "checked": checked}
    elif source in ("google", "auto"):
        if not _google_available():
            print("No price source: install fast-flights (pip install -r requirements-scan.txt) "
                  "for Google Flights, or set TRAVELPAYOUTS_TOKEN, or run with --demo.",
                  file=sys.stderr)
            return None
        g = GoogleFlightsProvider(cfg, windows=windows)
        fares, checked = _explore_with_google(g, jobs, load_history(_history_path(args)),
                                              cfg, windows, max_t, _shard(args))
        _google_summary(g)
        return {"fares": fares, "months": months, "provider": "google",
                "health": g.health.to_dict(), "checked": checked}
    else:
        print(f"Unknown source {source!r}", file=sys.stderr)
        return None
    return {"fares": fares, "months": months, "provider": name, "health": health}


def _shard(args) -> tuple[int, int]:
    try:
        i, n = (int(x) for x in str(getattr(args, "shard", "0/1") or "0/1").split("/"))
    except ValueError:
        raise SystemExit("--shard must look like 0/4")
    if not 0 <= i < n:
        raise SystemExit("--shard I/N needs 0 <= I < N")
    return i, n


def _explore_with_google(g, jobs, hist, cfg, windows, max_t, shard=(0, 1)):
    """Spend what is left of Google's budget on the planner's date pairs.
    With shards, every parallel job makes the same plan for all of them (same
    history, same clock slot) and takes every N-th search. Returns (fares, checked)."""
    if g.gave_up or g.out_of_budget:
        return [], {}
    i, n = shard
    if n > 1:
        per_job = cfg.get("google", {}).get("requests_per_job", 30)
        g.max_requests = min(g.max_requests, per_job)
        cfg = copy.deepcopy(cfg)
        cfg.setdefault("google", {})["max_requests_per_run"] = per_job * n
    plan = plan_google(jobs, hist, cfg, g, windows=windows)[i::n]
    n_re = sum(1 for p in plan if p[4] == "recheck")
    print(f"  plan: re-check {n_re} best-known date pairs, explore {len(plan) - n_re} new ones")
    fares, checked = [], {}
    for origin, code, dep, ret, _why in plan:
        if g.gave_up or g.out_of_budget:
            break
        failed = g.health.failed
        got = g.price(origin, code, dep, ret, max_t)
        fares += got
        h = g.health
        if h.requests and h.requests % 10 == 0 and h.requests != getattr(g, "_shown", 0):
            g._shown = h.requests
            print(f"  … {h.requests} requests: {h.ok} ok, {h.empty} no flights, "
                  f"{h.failed} failed, {h.seconds:.0f}s waiting for Google", flush=True)
        if g.health.failed == failed:     # answered (maybe "no flights"), not an error
            rk = f"{origin}-{code}-{dep:%Y-%m}"
            checked[rk] = checked.get(rk, 0) + len(got)
    if g.health.broken:
        checked = {}    # a blocked run says nothing about which routes have flights
    return fares, checked


def _google_summary(g) -> None:
    h = g.health
    print(f"  Google Flights: {h.requests} requests ({h.ok} ok, {h.empty} no flights, "
          f"{h.failed} failed) in {h.seconds:.0f}s"
          + (" · stopped at the per-run limit" if g.out_of_budget else "")
          + (" · gave up after repeated errors" if g.gave_up else ""))
    if h.failed and h.last_error:
        print(f"    last error: {h.last_error[:160]}")


def _verify_with_google(fares: list[Fare], cfg: dict, g) -> list[Fare]:
    """Re-price the best cache finds live (Google's price replaces the cache's)."""
    trips = to_trips(fares, cfg)     # only dates that fit your leave, direct, in season
    seen, verified, done = set(), [], set()
    for t in trips:
        f = t.fare
        key = (f.origin, f.destination, f.depart, f.ret)
        if key in seen:
            continue
        seen.add(key)
        live = g.price(f.origin, f.destination, f.depart, f.ret, cfg["search"].get("max_transfers", 0))
        if live:
            verified += live
            done.add(key)
        if len(seen) >= cfg.get("google", {}).get("verify_top", 15) or g.gave_up:
            break
    rest = [f for f in fares if (f.origin, f.destination, f.depart, f.ret) not in done]
    print(f"  Google Flights re-priced {len(done)} of the best {len(seen)} cache dates live")
    return verified + rest


def to_trips(fares: list[Fare], cfg: dict, stats: dict | None = None):
    """Fares that fit the rules, ranked. `stats` (if given) counts why the
    others were dropped."""
    stats = {} if stats is None else stats
    stats.update(fares=len(fares), city=0, window=0, leave=0, stops=0)
    s = cfg["search"]
    dests = {d["code"]: d for d in cfg["destinations"]}
    windows = travel_windows(cfg)
    hol = leave.holidays(cfg)
    trips = []
    for f in fares:
        if f.destination not in dests:
            stats["city"] += 1
            continue
        if not in_windows(f.depart, f.ret, windows):
            stats["window"] += 1
            continue
        if cfg.get("trip"):
            if not leave.fits(f.depart, f.ret, cfg, hol):
                stats["leave"] += 1
                continue
        elif not (s["nights_min"] <= f.nights <= s["nights_max"]):
            stats["leave"] += 1
            continue
        if max(f.transfers_out, f.transfers_back) > s.get("max_transfers", 0):
            stats["stops"] += 1
            continue
        trips.append(build_trip(f, dests[f.destination], cfg))
    return rank(trips, cfg["weights"])


def coverage(hist: dict, jobs, trips, hours: float = 24) -> str:
    """How much of the search space was looked at lately: city-months that got
    a live Google search or a fare-cache price in the last `hours`."""
    now = datetime.now(timezone.utc)
    wanted = {f"{o}-{d['code']}-{m}" for o, d, m in jobs}
    recent = set()
    for rk, c in (hist.get("checked") or {}).items():
        try:
            if (now - datetime.fromisoformat(c.get("at", ""))).total_seconds() < hours * 3600:
                recent.add(rk)
        except (TypeError, ValueError):
            pass
    priced = {t.route_key for t in trips}
    seen = (recent | priced) & wanted
    missing = sorted(wanted - seen)
    text = (f"Coverage: {len(seen)} of {len(wanted)} city-months checked in the last "
            f"{hours:.0f} h ({len(priced & wanted)} with prices this run)")
    if missing:
        text += "; not yet: " + ", ".join(missing[:6]) + (" …" if len(missing) > 6 else "")
    return text


def merge_scans(scans: list[dict]) -> dict:
    """Put the parallel jobs' scans back together."""
    from .providers import Health
    if len(scans) == 1:
        return scans[0]
    h, checked, fares = Health(), {}, []
    err = ""
    for s in scans:
        fares += s["fares"]
        for k, v in (s.get("checked") or {}).items():
            checked[k] = checked.get(k, 0) + v
        d = s.get("health") or {}
        h.requests += d.get("requests", 0)
        h.ok += d.get("ok", 0)
        h.empty += d.get("empty", 0)
        h.failed += d.get("failed", 0)
        h.seconds += d.get("seconds", 0)
        h.blocked = h.blocked or d.get("blocked", False)
        err = d.get("last_error") or err
    h.last_error = err
    if h.broken:
        checked = {}
    providers = sorted({s.get("provider", "") for s in scans}, key=len, reverse=True)
    print(f"Merged {len(scans)} scans: {len(fares)} fares; Google {h.requests} requests, {h.ok} ok")
    return {"fares": fares, "months": scans[0].get("months", []), "provider": providers[0],
            "health": h.to_dict() if h.requests else None, "checked": checked}


def save_scan(path: Path, scan: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**scan, "fares": [f.to_dict() for f in scan["fares"]],
                                "scanned_at": datetime.now(timezone.utc).isoformat()}),
                    encoding="utf-8")


def load_scan(path: Path) -> dict:
    d = json.loads(path.read_text(encoding="utf-8"))
    d["fares"] = [Fare.from_dict(f) for f in d["fares"]]
    return d


def _history_path(args) -> Path:
    if getattr(args, "history", None):
        return Path(args.history)
    return ROOT / ("output/demo_history.json" if getattr(args, "demo", False) else "data/price_history.json")


def _get_scan(args, cfg):
    if getattr(args, "from_file", None):
        files = args.from_file if isinstance(args.from_file, list) else [args.from_file]
        return merge_scans([load_scan(Path(f)) for f in files])
    scan = fetch_fares(args, cfg)
    if scan and getattr(args, "save", None):
        save_scan(Path(args.save), scan)
        print(f"Saved {len(scan['fares'])} fares to {args.save}")
    return scan


# -------------------------------------------------------------- commands

def cmd_scan(args, cfg) -> int:
    _apply_args(args, cfg)
    scan = _get_scan(args, cfg)
    if scan is None:
        return 1
    if args.save and args.no_report:
        return 0
    trips = to_trips(scan["fares"], cfg)
    hist = load_history(_history_path(args))
    bases = judge(trips, hist, cfg)
    if scan["provider"] == "demo":
        print("\n*** DEMO DATA - made-up prices, do not book from these ***")
    print_trips(trips, cfg["party"], args.top)
    write_html(Path(args.out), trips, cfg, scan["months"], scan["provider"],
               cfg["search"].get("min_weather_score", 70), hist=hist, bases=bases)
    print(f"\nReport: {Path(args.out).resolve()}")  # scan
    return 0


def watch_once(args, cfg) -> int:
    _apply_args(args, cfg)
    scan = _get_scan(args, cfg)
    if scan is None:
        return 1
    stats = {}
    trips = to_trips(scan["fares"], cfg, stats)
    print(f"  {stats['fares']} fares → {len(trips)} trips (dropped: {stats['leave']} don't fit "
          f"your leave, {stats['stops']} not direct, {stats['window']} outside travel dates)")
    sources = {}
    for f in scan["fares"]:
        sources[f.source] = sources.get(f.source, 0) + 1
    print("  sources: " + ", ".join(f"{k} {v}" for k, v in sorted(sources.items())))
    shown = set()
    for t in trips:
        f = t.fare
        if (f.origin, f.destination, f.depart, f.ret) in shown:
            continue                       # the same dates on another airline
        shown.add((f.origin, f.destination, f.depart, f.ret))
        if len(shown) > 8:
            break
        print(f"    {cur.SYM}{t.family_total:>6,.0f}  {f.origin}→{f.destination} {f.depart:%a %d %b}–"
              f"{f.ret:%a %d %b %Y}  {f.airline:<3} {f.source:<13} {t.leave} leave, comfort {t.comfort}")
    hist_path = _history_path(args)
    hist = load_history(hist_path)

    # With the fare cache working, Google re-pricing only some dates is no
    # reason to message you.
    quiet = "travelpayouts" in scan["provider"] and bool(scan["fares"])
    msgs = health_messages(hist, scan.get("health"), quiet=quiet)
    bases = judge(trips, hist, cfg)
    if insights.refresh(trips, hist, cfg):      # Google's view on the best ones
        bases = judge(trips, hist, cfg)
    deals = find_deals(trips, hist, cfg)
    promos = new_promos(trips, hist, bases, cfg)
    party = cfg["party"]
    msgs = [Msg(m) for m in msgs]
    for p in promos:
        link = google_flights_link(p.best, party)
        msgs.append(Msg(format_promo(p, party, link), [("✈️ Best one on Google Flights", link)]))
    for d in deals:
        link = google_flights_link(d.trip, party)
        buttons = [("✈️ Check & track on Google Flights", link)]
        if d.trip.fare.link and d.trip.fare.source != "google":
            buttons.append(("💺 See the fare", d.trip.fare.link))
        msgs.append(Msg(format_alert(d, party, link, cfg.get("alerts")), buttons))
    # Deal sites' bug fares and sales. Normally the quick "bugs" job reads them
    # every 15 minutes (deal_feeds.own_job); then this 2-hourly scan doesn't.
    own_job = (cfg.get("deal_feeds") or {}).get("own_job", True)
    if scan["provider"] != "demo" and not own_job:
        from . import feeds
        for p in feeds.check(hist, cfg):
            msgs.append(Msg(feeds.format_post(p), [("🔎 See the deal", p.link)]))
    update_history(trips, hist, deals, promos)
    remember(hist, trips, scan.get("checked", {}))
    cov = coverage(hist, _months_and_jobs(args, cfg)[1], trips)
    print("  " + cov)
    if args.digest and trips:
        msgs.append(Msg(format_digest(trips, hist, cfg) + "\n\n🔭 " + cov))
    save_history(hist_path, hist)

    out = Path(args.out)
    write_html(out, trips, cfg, scan["months"], scan["provider"],
               cfg["search"].get("min_weather_score", 70), hist=hist, bases=bases)
    if scan["provider"] == "demo":
        for m in msgs:
            m.text = "[DEMO - made-up price]\n" + m.text
    status = send(msgs)
    if args.digest and trips:
        status += " · " + send_document(out, "Full flight report: weather, top trips, price baseline")
    print(f"{len(trips)} trips checked · {len(deals)} buy alert(s) · {len(promos)} promotion(s) · "
          f"{len(msgs) - len(deals) - len(promos)} other message(s): {status}")
    print(f"Report: {out.resolve()}")
    return 0


def cmd_bugs(args, cfg) -> int:
    """Read the deal sites now and send new bug fares / deals to Telegram.

    Quick (no flight search, about 30 s), so it can run every 15 minutes:
    bug fares often last less than an hour. What was sent is kept in
    data/deal_feeds.json, apart from the price history, so this job and the
    2-hourly scan never overwrite each other's file."""
    from . import feeds
    from .watch import send
    path = Path(args.state) if args.state else ROOT / "data" / "deal_feeds.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not state:          # first run: carry over what the 2-hourly scan already sent
        old = ROOT / "data" / "price_history.json"
        if old.exists():
            h = json.loads(old.read_text(encoding="utf-8"))
            state = {k: h[k] for k in ("feeds_seen", "feeds_known") if k in h}
    if args.test:
        sample = feeds.Post("TEST", "⚠️ ERROR FARE ⚠️ Business Class from Kuala Lumpur to Tokyo "
                            "for only $480 USD roundtrip (sample)", "https://www.secretflying.com/",
                            datetime.now(timezone.utc), "This is a test message: bug-fare alerts "
                            "will look like this.")
        feeds.classify(sample, cfg)
        sample.kind = "premium"
        status = send([Msg("[TEST] " + feeds.format_post(sample), [("🔎 See the deal", sample.link)])])
        print(f"test alert: {status}")
        return 0 if status.startswith("sent") else 1
    posts = feeds.check(state, cfg)
    msgs = [Msg(feeds.format_post(p), [("🔎 See the deal", p.link)]) for p in posts]
    try:
        status = send(msgs)
    except Exception:
        feeds.forget(state, posts)          # not delivered: try them again next run
        _save_json(path, state)
        raise
    _save_json(path, state)
    print(f"{len(posts)} post(s) for you: {status}")
    for p in posts:
        print(f"  {p.kind:8} {p.feed}: {p.title[:100]}")
    return 0


def _save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")


def cmd_watch(args, cfg) -> int:
    if not args.every:
        return watch_once(args, cfg)
    while True:  # on your own PC: python -m flightscan watch --every 360
        try:
            watch_once(args, copy.deepcopy(cfg))
        except Exception as e:  # never let one bad run stop the watcher
            print(f"scan failed: {e}", file=sys.stderr)
        print(f"next scan in {args.every} min")
        time.sleep(args.every * 60)


def cmd_baseline(args, cfg) -> int:
    hist_path = _history_path(args)
    hist = load_history(hist_path)
    months, jobs = _months_and_jobs(args, cfg)
    if args.bootstrap:
        n = bootstrap(hist, cfg, jobs)
        save_history(hist_path, hist)
        print(f"Seeded the baseline for {n} route-months from the fare cache.")
    print(f"\nPrice baseline · {cur.CODE} · {cfg['party']['adults']} adults + "
          f"{cfg['party']['children']} children · direct only\n")
    print(f"{'route':<11}{'month':<10}{'normal':>9}{'cheap <':>9}{'promo <':>9}  {'from':<11}{'scans':>5}")
    for origin, dest, month in jobs:
        b = baseline_for(hist, cfg, origin, dest["code"], month)
        if b:
            rules = cfg.get("alerts", {})
            print(f"{origin + '→' + dest['code']:<11}{month_name(month):<10}{b.median:>9,.0f}"
                  f"{cheap_under(b, rules):>9,.0f}{promo_under(b, rules):>9,.0f}  "
                  f"{b.source:<11}{b.samples:>5}")
    return 0


def bootstrap(hist: dict, cfg: dict, jobs) -> int:
    """Seed with the fare cache's cheapest price per month for the next year."""
    tp = TravelpayoutsProvider(markets=_markets(cfg))
    dests = {d["code"]: d for d in cfg["destinations"]}
    wanted = {(o, d["code"], m) for o, d, m in jobs}
    n = 0
    for origin, code in sorted({(o, c) for o, c, _ in wanted}):
        for month, fare in tp.monthly_lows(origin, code, cfg["search"].get("max_transfers", 0)).items():
            if (origin, code, month) not in wanted:
                continue
            t = build_trip(fare, dests[code], cfg)
            hist["bootstrap"][f"{origin}-{code}-{month}"] = {
                "family_total": t.family_total, "airline": fare.airline,
                "at": datetime.now(timezone.utc).isoformat(timespec="minutes")}
            n += 1
    return n


def cmd_seasons(args, cfg) -> int:
    print_seasons(cfg["destinations"], cfg["search"].get("min_weather_score", 70))
    if args.out:
        write_html(Path(args.out), [], cfg, [], "none (weather only)",
                   cfg["search"].get("min_weather_score", 70))
        print(f"Report: {Path(args.out).resolve()}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="flightscan", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("seasons", help="show which months are comfortable (no prices)")
    sp.add_argument("--out", help="also write an HTML weather guide here")

    def common(sc):
        sc.add_argument("--demo", action="store_true", help="made-up fares, no internet needed")
        sc.add_argument("--source", choices=["auto", "google", "travelpayouts"])
        sc.add_argument("--months", nargs="+", metavar="YYYY-MM")
        sc.add_argument("--origins", nargs="+", choices=["KUL", "SIN"])
        sc.add_argument("--cities", nargs="+", help="e.g. TYO SEL or tokyo seoul")
        sc.add_argument("--adults", type=int)
        sc.add_argument("--children", type=int)
        sc.add_argument("--allow-stops", action="store_true", help="also allow one-stop flights")
        sc.add_argument("--history", help="price history file (default data/price_history.json)")
        sc.add_argument("--save", metavar="FILE", help="save the raw fares as JSON")
        sc.add_argument("--from", dest="from_file", metavar="FILE", nargs="+",
                        help="use fares saved with --save instead of searching (several: merged)")
        sc.add_argument("--shard", default="0/1", metavar="I/N",
                        help="run part I of N of the Google searches (parallel jobs, own IPs)")
        sc.add_argument("--out", default=str(ROOT / "output" / "report.html"))

    sc = sub.add_parser("scan", help="find and rank flights with buy/wait verdicts")
    common(sc)
    sc.add_argument("--top", type=int, default=15)
    sc.add_argument("--no-report", action="store_true", help="with --save: only fetch")

    sw = sub.add_parser("watch", help="scan, update the baseline, alert when to buy")
    common(sw)
    sw.add_argument("--digest", action="store_true", help="also send the weekly digest")
    sw.add_argument("--every", type=int, metavar="MINUTES",
                    help="keep running and scan again every N minutes")

    sb = sub.add_parser("baseline", help="show the price baseline per route and month")
    sb.add_argument("--bootstrap", action="store_true",
                    help="seed it from the fare cache (needs TRAVELPAYOUTS_TOKEN)")
    sb.add_argument("--months", nargs="+", metavar="YYYY-MM")
    sb.add_argument("--origins", nargs="+", choices=["KUL", "SIN"])
    sb.add_argument("--cities", nargs="+")
    sb.add_argument("--history")
    sb.add_argument("--demo", action="store_true", help="use the demo history file")

    sp = sub.add_parser("probe", help="check what Google Flights answers from this machine")
    sp.add_argument("--browser", action="store_true", help="try a headless Chrome instead (needs playwright)")

    sg = sub.add_parser("bugs", help="read the deal sites now; send new bug fares to Telegram")
    sg.add_argument("--state", help="what was sent (default data/deal_feeds.json)")
    sg.add_argument("--test", action="store_true", help="send one sample alert to check Telegram")

    args = p.parse_args(argv)
    if args.cmd == "probe":
        if args.browser:
            from .browser import probe as browser_probe
            return browser_probe()
        from .probe import run as probe
        return probe()
    cfg = load_config(Path(args.config))
    return {"scan": cmd_scan, "seasons": cmd_seasons, "watch": cmd_watch,
            "baseline": cmd_baseline, "bugs": cmd_bugs}[args.cmd](args, cfg)


if __name__ == "__main__":
    sys.exit(main())
