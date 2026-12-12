"""Which Google Flights searches to spend this run's requests on.

A Google request prices one date pair and is slow (seconds) and limited (too
many and Google blocks the runner). There are ~180 date pairs per city and
month, far too many to check every run (every 2 hours). So, instead of random dates:

1. Re-check: the cheapest date pairs found so far, best deals first (about
   40% of the requests). Fares on a given date move as seats sell and sales
   start, and a drop on an already-cheap date is exactly the alert we want.
2. Explore: new dates in the route-months checked least recently, nearest
   months first. Routes that keep coming back with no direct flights are
   only tried once a week.

It reads the price history (data/price_history.json, written by the alert
job) and only reads it: the scan job cannot write to the repository.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from .scoring import in_windows


def _age_days(iso: str | None, now: datetime) -> float:
    if not iso:
        return 1e9
    try:
        return (now - datetime.fromisoformat(iso)).total_seconds() / 86400
    except ValueError:
        return 1e9


def _median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else None


def plan_google(jobs: list, hist: dict, cfg: dict, provider, today: date | None = None,
                now: datetime | None = None, windows=()) -> list[tuple]:
    """Returns [(origin, city_code, depart, return, why)] within the request budget."""
    today = today or date.today()
    now = now or datetime.now(timezone.utc)
    g = cfg.get("google", {})
    budget = g.get("max_requests_per_run", 60)
    share = g.get("recheck_share", 0.4)
    dead_after = g.get("dead_route_after_empty", 3)
    airports = {d["code"]: len(d.get("airports", [d["code"]])) for d in cfg["destinations"]}
    wanted = {f"{o}-{d['code']}-{m}": (o, d["code"], m) for o, d, m in jobs}

    plan, used, seen = [], 0, set()

    def add(origin, code, dep, ret, why) -> bool:
        nonlocal used
        key = (origin, code, dep, ret)
        cost = airports.get(code, 1)
        if key in seen or used + cost > budget:
            return False
        seen.add(key)
        plan.append((origin, code, dep, ret, why))
        used += cost
        return True

    # 1. Re-check the best dates found so far, best deal (vs that month's
    #    normal price) first.
    picks = []
    for rk, pairs in hist.get("best_dates", {}).items():
        if rk not in wanted:
            continue
        samples = [s[1] for s in hist.get("routes", {}).get(rk, {}).get("samples", [])]
        normal = _median(samples)
        for p in pairs:
            dep, ret = date.fromisoformat(p["depart"]), date.fromisoformat(p["ret"])
            if dep <= today or (windows and not in_windows(dep, ret, windows)):
                continue
            picks.append((p["total"] / normal if normal else 1.0, p["total"], rk, dep, ret))
    picks.sort()
    for _, _, rk, dep, ret in picks:
        if used >= budget * share:
            break
        o, code, _ = wanted[rk]
        add(o, code, dep, ret, "recheck")

    # 2. Explore new dates: least recently checked first; near months before
    #    far ones; dead routes (no direct flights found lately) weekly.
    checked = hist.get("checked", {})

    def priority(rk):
        c = checked.get(rk, {})
        age = _age_days(c.get("at"), now)
        dead = c.get("empty_streak", 0) >= dead_after
        if dead and age < 7:
            return None
        o, code, m = wanted[rk]
        months_ahead = (int(m[:4]) - today.year) * 12 + int(m[5:]) - today.month
        far = 0.5 if months_ahead > 8 else 0.0      # fares that far out rarely drop
        return (-(min(age, 30) - far), months_ahead)

    order = sorted((p, rk) for rk in wanted if (p := priority(rk)) is not None)
    per_route = g.get("dates_per_route_month", 2)
    for round_ in range(per_route):
        for _, rk in order:
            if used >= budget:
                break
            o, code, m = wanted[rk]
            dates = provider.sample_dates(o, code, m)
            if round_ < len(dates):
                dep, ret = dates[round_]
                add(o, code, dep, ret, "explore")
    return plan


def remember(hist: dict, trips, checked: dict, keep: int = 3) -> None:
    """After a run: note which route-months were checked (and whether any
    direct flight came back), and keep the cheapest date pairs per
    route-month for re-checking. Called by the alert job."""
    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    log = hist.setdefault("checked", {})
    for rk, n in checked.items():
        old = log.get(rk, {})
        log[rk] = {"at": now, "empty_streak": 0 if n else old.get("empty_streak", 0) + 1}
    best = hist.setdefault("best_dates", {})
    found: dict = {}
    for t in trips:
        f = t.fare
        found.setdefault(t.route_key, {})
        k = (f.depart.isoformat(), f.ret.isoformat())
        if k not in found[t.route_key] or t.family_total < found[t.route_key][k]["total"]:
            found[t.route_key][k] = {"depart": k[0], "ret": k[1], "total": t.family_total,
                                     "airline": f.airline, "at": now}
    today = date.today().isoformat()
    for rk, pairs in found.items():
        merged = {(p["depart"], p["ret"]): p for p in best.get(rk, [])}
        merged.update(pairs)    # the latest price for a date pair replaces the old one
        # a pair not seen again for 10 days has probably sold out or gone up
        live = [p for p in merged.values()
                if p["depart"] > today and _age_days(p.get("at"), datetime.now(timezone.utc)) < 10]
        best[rk] = sorted(live, key=lambda p: p["total"])[:keep]
    this_month = today[:7]
    for name in ("best_dates", "checked"):
        hist[name] = {k: v for k, v in hist[name].items() if k.split("-", 2)[2] >= this_month}
