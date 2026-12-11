"""python -m flightscan seasons | scan [--demo] | watch [--demo] [--every MIN]"""

from __future__ import annotations

import argparse
import copy
import sys
import time
from datetime import date
from pathlib import Path

import yaml

from .climate import comfortable_months
from .providers import DemoProvider, ProviderError, TravelpayoutsProvider
from .report import google_flights_link, print_seasons, print_trips, write_html
from .scoring import build_trip, rank
from .watch import find_deals, format_alert, load_history, save_history, send, update_history

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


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
    """(origin, destination dict, month) for every comfortable city-month."""
    min_w = cfg["search"].get("min_weather_score", 70)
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


def run_scan(args, cfg):
    """Search every comfortable route-month. Returns (trips, months, provider) or None."""
    s = cfg["search"]
    months = args.months or upcoming_months(s.get("months_ahead", 12))
    origins = args.origins or list(cfg["origins"])
    cities = [c.upper() if len(c) == 3 else c.lower() for c in (args.cities or [])] or None
    if args.adults is not None:
        cfg["party"]["adults"] = args.adults
    if args.children is not None:
        cfg["party"]["children"] = args.children

    if args.demo:
        provider = DemoProvider((s["nights_min"], s["nights_max"]))
    else:
        try:
            provider = TravelpayoutsProvider()
        except ProviderError as e:
            print(e, file=sys.stderr)
            return None

    jobs = plan_searches(cfg, months, origins, cities)
    print(f"Scanning {len(jobs)} route-months with comfortable weather "
          f"({', '.join(origins)} → {len({j[1]['code'] for j in jobs})} cities) …")
    trips, failures = [], 0
    for origin, dest, month in jobs:
        try:
            fares = provider.search(origin, dest["code"], month, s.get("max_transfers", 1))
        except Exception as e:  # keep scanning other routes
            failures += 1
            print(f"  ! {origin}-{dest['code']} {month}: {e}", file=sys.stderr)
            continue
        for f in fares:
            if not (s["nights_min"] <= f.nights <= s["nights_max"]):
                continue
            if max(f.transfers_out, f.transfers_back) > s.get("max_transfers", 1):
                continue
            trips.append(build_trip(f, dest, cfg))

    if failures and not trips:
        print("Every search failed - check the token and your internet connection.", file=sys.stderr)
        return None
    return rank(trips, cfg["weights"]), months, provider


def _write_report(args, cfg, trips, months, provider):
    out = Path(args.out)
    write_html(out, trips, cfg, months, provider.name, cfg["search"].get("min_weather_score", 70))
    print(f"\nReport: {out.resolve()}")


def cmd_scan(args, cfg) -> int:
    res = run_scan(args, cfg)
    if res is None:
        return 1
    trips, months, provider = res
    if args.demo:
        print("\n*** DEMO DATA - made-up prices, do not book from these ***")
    print_trips(trips, cfg["party"], args.top)
    _write_report(args, cfg, trips, months, provider)
    return 0


def watch_once(args, cfg) -> int:
    res = run_scan(args, cfg)
    if res is None:
        return 1
    trips, months, provider = res
    hist_path = Path(args.history or (ROOT / ("output/demo_history.json" if args.demo
                                               else "data/price_history.json")))
    hist = load_history(hist_path)
    deals = find_deals(trips, hist, cfg.get("alerts", {}))
    update_history(trips, hist, deals)
    save_history(hist_path, hist)

    party = cfg["party"]
    msgs = [format_alert(d, party, google_flights_link(d.trip, party)) for d in deals]
    if args.demo:
        msgs = ["[DEMO - made-up price]\n" + m for m in msgs]
    status = send(msgs)
    print(f"{len(trips)} trips checked, {len(deals)} deal(s): {status}")
    _write_report(args, cfg, trips, months, provider)
    return 0


def cmd_watch(args, cfg) -> int:
    if not args.every:
        return watch_once(args, cfg)
    while True:  # run on your own PC: python -m flightscan watch --every 180
        try:
            watch_once(args, copy.deepcopy(cfg))
        except Exception as e:  # never let one bad run stop the watcher
            print(f"scan failed: {e}", file=sys.stderr)
        print(f"next scan in {args.every} min")
        time.sleep(args.every * 60)


def cmd_seasons(args, cfg) -> int:
    print_seasons(cfg["destinations"], cfg["search"].get("min_weather_score", 70))
    if args.out:
        out = Path(args.out)
        write_html(out, [], cfg, [], "none (weather only)",
                   cfg["search"].get("min_weather_score", 70))
        print(f"Report: {out.resolve()}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="flightscan", description=__doc__)
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("seasons", help="show which months are comfortable (no prices)")
    sp.add_argument("--out", help="also write an HTML weather guide here")

    def scan_args(sc):
        sc.add_argument("--demo", action="store_true", help="made-up fares, no token needed")
        sc.add_argument("--months", nargs="+", metavar="YYYY-MM")
        sc.add_argument("--origins", nargs="+", choices=["KUL", "SIN"])
        sc.add_argument("--cities", nargs="+", help="e.g. TYO SEL or tokyo seoul")
        sc.add_argument("--adults", type=int)
        sc.add_argument("--children", type=int)
        sc.add_argument("--out", default=str(ROOT / "output" / "report.html"))

    sc = sub.add_parser("scan", help="find and rank flights")
    scan_args(sc)
    sc.add_argument("--top", type=int, default=15)

    sw = sub.add_parser("watch", help="scan, remember prices, alert on cheap flights")
    scan_args(sw)
    sw.add_argument("--every", type=int, metavar="MINUTES",
                    help="keep running and scan again every N minutes")
    sw.add_argument("--history", help="price history file (default data/price_history.json)")

    args = p.parse_args(argv)
    cfg = load_config(Path(args.config))
    return {"scan": cmd_scan, "seasons": cmd_seasons, "watch": cmd_watch}[args.cmd](args, cfg)


if __name__ == "__main__":
    sys.exit(main())
