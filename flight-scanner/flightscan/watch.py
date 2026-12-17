"""Deal watcher: keeps the price baseline up to date and tells you when to buy.

You get a message only when a trip is CHEAP and VALUABLE:
  * BUY NOW   promotion-level price (cheapest 10% seen and 15%+ under normal,
              or 25%+ under normal) on a comfortable, not-busy, direct trip
  * BUY       cheap price (cheapest 25% seen and 10%+ under normal) on such a trip
  * BUY SOON  fair price with under 60 days to go: fares usually climb
  * 🚨        possible mistake fare: 40%+ under normal, even over budget
  * 🔥        promotion: one airline far under normal on several routes at once
Anything else is WAIT or SKIP and is only shown in the report and digest.

Each trip is announced once; again only if it falls another 5%. A broken
scraper (Google changed its page or blocked us) is reported once, and again
when it works again. A weekly digest sums up the best trips and the trend.
Telegram: FLIGHT_TELEGRAM_BOT_TOKEN + FLIGHT_TELEGRAM_CHAT_ID (a bot of its
own), each falling back to TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (the auction
tracker's bot). Without them, messages are printed.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .baseline import (Verdict, baseline_for, cheap_under, detect_promos, month_name, promo_under,
                       sale_seasons, verdict)
from . import insights
from . import currency as cur
from .scoring import Trip, travel_windows

KEEP_SAMPLES = 720  # per route-month: about 2 months of scans every 2 hours


@dataclass
class Deal:
    trip: Trip
    verdict: Verdict
    error_fare: bool = False
    steal: bool = False          # under the fixed steal price for that country
    also: list = field(default_factory=list)   # other cheap months for the same city


def trip_key(t: Trip) -> str:
    f = t.fare
    return f"{f.origin}-{f.destination}-{f.depart}-{f.ret}-{f.airline}"


def load_history(path: Path) -> dict:
    hist = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for k in ("routes", "alerted", "alerted_routes", "promos", "bootstrap", "health", "insights",
              "checked", "best_dates"):
        hist.setdefault(k, {})
    # Prices saved in another currency (the scanner used ringgit before
    # Singapore dollars) would wreck the baseline: start the prices afresh.
    # Which routes have flights, the deal feeds and health are kept.
    was = hist.get("currency", "MYR" if hist["routes"] or hist["best_dates"] else cur.CODE)
    if was != cur.CODE:
        print(f"  price history was in {was}; starting it afresh in {cur.CODE}")
        for k in ("routes", "alerted", "alerted_routes", "promos", "bootstrap", "insights",
                  "best_dates"):
            hist[k] = {}
    hist["currency"] = cur.CODE
    return hist


def save_history(path: Path, hist: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    hist.setdefault("currency", cur.CODE)
    path.write_text(json.dumps(hist, indent=1, sort_keys=True), encoding="utf-8")


def baselines_for(trips: list[Trip], hist: dict, cfg: dict) -> dict:
    out = {}
    for t in trips:
        k = t.route_key
        if k not in out:
            out[k] = baseline_for(hist, cfg, t.fare.origin, t.fare.destination,
                                  t.fare.depart.strftime("%Y-%m"))
    return out


def judge(trips: list[Trip], hist: dict, cfg: dict) -> dict:
    """Attach a verdict to every trip (before this scan joins the history)."""
    rules = cfg.get("alerts", {})
    days = cfg.get("google_insights", {}).get("refresh_days", 7)
    bases = baselines_for(trips, hist, cfg)
    for t in trips:
        ins = insights.fresh(hist, t.route_key, days)
        t.verdict = verdict(t, bases.get(t.route_key), rules,
                            google=insights.compare(t, ins), insight=ins)
    return bases


def snapshot_medians(trips: list[Trip], min_fares: int = 8) -> dict[str, float]:
    """Median price of each route-month in this scan, where the scan has
    enough different dates (the fare cache returns a whole month)."""
    by: dict[str, dict] = {}
    for t in trips:
        by.setdefault(t.route_key, {})
        k = (t.fare.depart, t.fare.ret)
        by[t.route_key][k] = min(t.family_total, by[t.route_key].get(k, t.family_total))
    out = {}
    for rk, prices in by.items():
        vals = sorted(prices.values())
        if len(vals) >= min_fares:
            out[rk] = vals[len(vals) // 2]
    return out


def find_deals(trips: list[Trip], hist: dict, cfg: dict) -> list[Deal]:
    rules = cfg.get("alerts", {})
    budget = rules.get("budget_family_total")
    error_cut = rules.get("error_fare", 0.40)
    realert = rules.get("realert_drop", 0.05)
    min_comfort = rules.get("min_comfort", 75)

    patient = rules.get("only_best", False)
    steals = rules.get("steal_price_per_person") or {}
    snap = snapshot_medians(trips, rules.get("snapshot_min_fares", 8))
    deals: dict[str, Deal] = {}
    for t in sorted(trips, key=lambda t: t.family_total):
        v = getattr(t, "verdict", None)
        if v is None or t.comfort < min_comfort:
            continue
        b = v.baseline
        trusted = bool(b and b.source != "guess")
        # A mistake fare: far under the normal price, judged by the history
        # or, from the very first scan, by the other dates of the same month
        error = bool((trusted and t.family_total <= b.median * (1 - error_cut))
                     or (t.route_key in snap and t.family_total <= snap[t.route_key] * (1 - error_cut)))
        over_budget = bool(budget and t.family_total > budget)
        # A fixed "steal" price per country: worth a message from the very
        # first scan, before any history exists (idea from salamon30/flight-deal-alert)
        cap = steals.get(t.country)
        steal = bool(cap and t.family_total / max(1, t.pax) <= cap
                     and t.peak_penalty <= rules.get("max_peak_penalty_buy", 14))
        if patient:
            # waiting for the best: promotion-level prices (vs real history) and mistake fares only
            wanted = error or steal or (v.action == "BUY NOW" and trusted and not over_budget)
        else:
            wanted = error or steal or (v.buy and not over_budget)
        if not wanted:
            continue
        last = hist["alerted"].get(trip_key(t))
        if last and t.family_total > last["total"] * (1 - realert):
            continue  # already told you about this one
        lr = hist["alerted_routes"].get(t.route_key)
        if (lr and not error and t.family_total > lr["total"] * (1 - realert)
                and datetime.now(timezone.utc) - datetime.fromisoformat(lr["at"]) < timedelta(days=7)):
            continue  # same route and month alerted this week at a similar price
        deals.setdefault(t.route_key, Deal(t, v, error, steal))   # cheapest per route-month
    order = {"BUY NOW": 0, "BUY": 1, "BUY SOON": 2}
    ranked = sorted(deals.values(), key=lambda d: (not d.error_fare, not d.steal,
                                                   order.get(d.verdict.action, 3), -d.trip.value))
    # One message per city: its other good months ride along in that message.
    by_city: dict[str, Deal] = {}
    for d in ranked:
        first = by_city.get(d.trip.city)
        if first is None:
            by_city[d.trip.city] = d
        else:
            first.also.append(d.trip)
    return list(by_city.values())[: rules.get("max_alerts_per_run", 5)]


def new_promos(trips: list[Trip], hist: dict, bases: dict, cfg: dict) -> list:
    rules = cfg.get("alerts", {})
    promos = detect_promos(trips, bases, rules.get("promo_min_routes", 3),
                           rules.get("promo_min_discount", 0.20))
    now = datetime.now(timezone.utc)
    fresh = []
    for p in promos:
        last = hist["promos"].get(p.airline)
        if last and now - datetime.fromisoformat(last) < timedelta(days=3):
            continue
        fresh.append(p)
    return fresh


def update_history(trips: list[Trip], hist: dict, deals: list[Deal], promos=()) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    lows: dict[str, float] = {}
    for t in trips:
        lows[t.route_key] = min(lows.get(t.route_key, t.family_total), t.family_total)
    for k, low in lows.items():
        r = hist["routes"].setdefault(k, {"samples": []})
        r["samples"].append([now, low])
        r["samples"] = r["samples"][-KEEP_SAMPLES:]
        r["all_time_low"] = min(low, r.get("all_time_low", low))
    for d in deals:
        for t in [d.trip, *d.also]:
            hist["alerted"][trip_key(t)] = {"total": t.family_total, "at": now}
            hist["alerted_routes"][t.route_key] = {"total": t.family_total, "at": now}
    for p in promos:
        hist["promos"][p.airline] = now
    today = date.today().isoformat()
    hist["alerted"] = {k: v for k, v in hist["alerted"].items() if k.split("-", 2)[2][:10] >= today}
    # months that have passed are no use as a baseline any more
    this_month = today[:7]
    hist["routes"] = {k: v for k, v in hist["routes"].items() if k.split("-", 2)[2] >= this_month}
    hist["alerted_routes"] = {k: v for k, v in hist["alerted_routes"].items()
                              if k.split("-", 2)[2] >= this_month}


def health_messages(hist: dict, health: dict | None, quiet: bool = False) -> list[str]:
    """Report once when Google Flights stops working, and once when it is back.
    `quiet`: record only (the fare cache is supplying prices anyway)."""
    if not health:
        return []
    was = hist["health"].get("google", {}).get("broken", False)
    hist["health"]["google"] = {**health, "at": datetime.now(timezone.utc).isoformat(timespec="minutes")}
    if quiet:
        return []
    if health["broken"] and not was:
        if health.get("blocked") or health.get("empty", 0) > health.get("failed", 0):
            return ["⚠️ Flight scanner: Google Flights is not serving this machine "
                    f"({health.get('ok', 0)} of {health['requests']} searches answered; "
                    f"{health['last_error'][:120]}). Google blocks most cloud servers, GitHub's "
                    "included. Fix: add the free TRAVELPAYOUTS_TOKEN secret (fare cache, works "
                    "from GitHub), or run the scanner on your own computer."]
        return ["⚠️ Flight scanner: Google Flights stopped answering "
                f"({health['failed']} of {health['requests']} requests failed: {health['last_error']}). "
                "Google may have changed its page; try "
                "`pip install -U fast-flights`. Fare-cache prices still work if you have a token."]
    if was and not health["broken"] and health["ok"]:
        return ["✅ Flight scanner: Google Flights works again."]
    return []


# -------------------------------------------------------------- messages

def _stops(f) -> str:
    return "direct" if not (f.transfers_out or f.transfers_back) else f"{f.transfers_out}/{f.transfers_back} stops"


def solo(party: dict) -> bool:
    return party.get("adults", 1) + party.get("children", 0) + party.get("infants", 0) == 1


def price_text(t: Trip, party: dict) -> str:
    if solo(party):
        return f"{cur.SYM}{t.family_total:,.0f} per person, return"
    return f"{cur.SYM}{t.family_total:,.0f} for the family"


def leave_text(t: Trip) -> str:
    if not t.leave and not t.weekends:
        return ""
    from .leave import label
    return label({"days": (t.fare.ret - t.fare.depart).days + 1, "leave": t.leave,
                  "weekends": t.weekends, "holidays": t.holidays, "busy": t.busy})


def skyscanner_link(t: Trip) -> str:
    """A second place to check the price: Skyscanner Singapore, same dates, direct."""
    f = t.fare
    return (f"https://www.skyscanner.com.sg/transport/flights/{f.origin.lower()}/{f.destination.lower()}/"
            f"{f.depart:%y%m%d}/{f.ret:%y%m%d}/?adultsv2={max(1, t.pax)}&cabinclass=economy"
            f"&preferdirects=true")


def format_alert(d: Deal, party: dict, gf_link: str, rules: dict | None = None) -> str:
    t, f, v = d.trip, d.trip.fare, d.verdict
    b = v.baseline
    head = ("🚨 Possible mistake fare" if d.error_fare else
            f"💎 Steal price: under {cur.fmt((rules or {}).get('steal_price_per_person', {}).get(t.country, 0))} "
            f"to {t.country}" if d.steal else
            {"BUY NOW": "🔥 BUY NOW: promotion price", "BUY": "✅ BUY: cheap and worth it",
             "BUY SOON": "🟡 BUY SOON"}.get(v.action, v.action))
    lines = [
        f"{head}" + (" — act within hours" if d.error_fare else ""),
        f"✈️ {f.origin} → {t.city}, {t.country}",
        f"{f.depart:%a %d %b} – {f.ret:%a %d %b %Y} ({f.nights} nights)",
        *([f"🗓️ {leave_text(t)}"] if leave_text(t) else []),
        f"{' / '.join(f.extra.get('airline_names') or [f.airline])}"
        f"{' (budget)' if t.budget_airline else ''}, {_stops(f)}",
        (f"💰 {cur.SYM}{t.family_total:,.0f} per person, return, {_stops(f)}" if solo(party) else
         f"💰 Family total {cur.SYM}{t.family_total:,.0f} ({party['adults']}A+{party['children']}C, all-in)"),
    ]
    if b:
        lines.append(f"📊 Normal {cur.SYM}{b.median:,.0f} · cheap under {cur.SYM}{cheap_under(b, rules):,.0f} · "
                     f"promo under {cur.SYM}{promo_under(b, rules):,.0f} ({b.source}, {b.confidence} confidence)")
        if v.saving and v.saving > 0:
            lines.append(f"   You save about {cur.SYM}{v.saving:,.0f}")
    if t.extras_part:
        lines.append(f"   includes {cur.SYM}{t.extras_part:,.0f} for bags, meals, seats")
    if t.pax > 1:
        lines.append(f"   fare alone: {cur.SYM}{t.fare_part / max(1, t.pax):,.0f} per person, return")
    if t.transfer_part:
        lines.append(f"   includes {cur.SYM}{t.transfer_part:,.0f} to get to Singapore")
    if t.hotel_part:
        lines.append(f"🏨 Whole trip ≈ {cur.SYM}{t.trip_total:,.0f} (≈ {cur.SYM}{t.per_day:,.0f}/day) with "
                     f"hotel ~{cur.SYM}{t.hotel_part:,.0f} and spending ~{cur.SYM}{t.daily_part:,.0f} (estimates)")
    lines.append(f"☀️ Weather comfort {t.comfort}/100"
                 + (f" · {', '.join(t.weather_notes)}" if t.weather_notes else ""))
    for n in t.notes:
        lines.append(f"ℹ️ {n}")
    lines.append("Why: " + "; ".join(v.reasons))
    for o in d.also[:4]:
        lines.append(f"➕ Also {o.fare.origin} {o.fare.depart:%a %d %b}–{o.fare.ret:%a %d %b %Y}: "
                     f"{cur.fmt(o.family_total)}" + (f" ({leave_text(o)})" if leave_text(o) else ""))
    lines.append(f"Check: {gf_link}")
    lines.append(f"Skyscanner: {skyscanner_link(t)}")
    if f.extra.get("two_tickets"):
        lines.append(f"🎫 Two one-way tickets ({', '.join(f.extra.get('legs', []))}): book both. "
                     "If one flight is changed or cancelled the other airline won't help, so "
                     "check both before paying.")
        if f.link:
            lines.append(f"Outbound: {f.link}")
        if f.extra.get("return_link"):
            lines.append(f"Return: {f.extra['return_link']}")
    elif f.link and f.source != "google":
        lines.append(f"Fare: {f.link}")
    lines.append(("Mistake fares get fixed within hours. Book on the airline's own site if it "
                  "shows the same price, pay by credit card, and don't book hotels or other "
                  "non-refundable things until the ticket is issued and a few days have passed: "
                  "airlines sometimes cancel them." if d.error_fare else
                  "Confirm the price before booking."))
    return "\n".join(lines)


def format_promo(p, party: dict, gf_link: str) -> str:
    t = p.best
    routes = ", ".join(f"{r.split('-')[0]}→{r.split('-')[1]} {month_name(r.split('-', 2)[2])}"
                       for r in p.routes[:8])
    return "\n".join([
        f"🔥 Promotion spotted: {p.airline}",
        f"{len(p.routes)} routes/months about {p.avg_discount:.0%} under normal: {routes}",
        f"Best: {t.fare.origin} → {t.city} {t.fare.depart:%d %b}–{t.fare.ret:%d %b %Y}, "
        + price_text(t, party),
        "Sales often last only a few days.",
        f"Check: {gf_link}",
    ])


def format_digest(trips: list[Trip], hist: dict, cfg: dict) -> str:
    """Weekly summary: best trip per city, buy/wait, and the price trend."""
    windows = travel_windows(cfg)
    lines = ["🗓️ Weekly flight digest (direct, comfortable months"
             + (", school holidays only)" if windows else ")")]
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    # cheapest trip per city that is worth taking (comfortable, not busy,
    # direct); a city with none shows its cheapest trip and why it is skipped
    best_city: dict[str, Trip] = {}
    for t in sorted(trips, key=lambda t: (getattr(t.verdict, "action", "") == "SKIP", t.family_total)):
        best_city.setdefault(t.city, t)
    for city, t in sorted(best_city.items(), key=lambda kv: kv[1].family_total):
        v = getattr(t, "verdict", None)
        old = [s[1] for s in hist["routes"].get(t.route_key, {}).get("samples", []) if s[0] <= week_ago]
        trend = ""
        if old:
            diff = t.family_total - old[-1]
            trend = (f" ({'▲' if diff > 0 else '▼'} {cur.SYM}{abs(diff):,.0f} vs last week)"
                     if abs(diff) >= 0.03 * t.family_total else " (flat)")
        whole = f", trip ≈ {cur.SYM}{t.trip_total:,.0f}" if t.hotel_part else ""
        lv = f", {t.leave} days leave" if t.leave else ""
        what = (f"{cur.SYM}{t.family_total:,.0f} pp" if solo(cfg["party"]) else
                f"flights {cur.SYM}{t.family_total:,.0f}")
        lines.append(f"• {city}: {what} from {t.fare.origin}, "
                     f"{t.fare.depart:%a %d %b}–{t.fare.ret:%a %d %b}{lv}{trend}{whole} → {v.action if v else '?'}")
    if trips and cfg.get("weights", {}).get("mode") == "price":
        top = trips[0]
        lines.append(f"⭐ Top pick: {top.fare.origin} → {top.city} {top.fare.depart:%a %d %b}–"
                     f"{top.fare.ret:%a %d %b}, {price_text(top, cfg['party'])}"
                     + (f" ({leave_text(top)})" if leave_text(top) else "")
                     + ". Tip: open it in Google Flights and switch on 'Track prices'.")
    elif trips:
        top = trips[0]   # best value overall
        lines.append(f"⭐ Best value: {top.fare.origin} → {top.city} {top.fare.depart:%d %b}–"
                     f"{top.fare.ret:%d %b} (≈ {cur.SYM}{top.per_day:,.0f} per holiday day, all-in). "
                     "Tip: open it in Google Flights and switch on 'Track prices' for a second "
                     "pair of eyes.")
    for s in sale_seasons(cfg):
        lines.append(f"🛍️ Sale season: {s['name']}. {s.get('note', '')}")
    lines.append("BUY = cheap and comfortable; WAIT = normal price, hold for a promotion. "
                 "Full report attached.")
    return "\n".join(lines)


@dataclass
class Msg:
    """A Telegram message with optional link buttons under it."""
    text: str
    buttons: list = field(default_factory=list)   # [(label, url), ...]

    def __str__(self) -> str:
        return self.text


def _creds():
    token = os.environ.get("FLIGHT_TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("FLIGHT_TELEGRAM_CHAT_ID") or os.environ.get("TELEGRAM_CHAT_ID")
    return token, chat


def send(messages: list, session=None) -> str:
    token, chat = _creds()
    if not messages:
        return "nothing to send"
    if not token or not chat:
        for m in messages:
            print("\n" + str(m))
        return "printed (Telegram not set up)"
    if session is None:
        import requests
        session = requests
    for m in messages:
        body = {"chat_id": chat, "text": str(m)[:4000], "disable_web_page_preview": True}
        buttons = [(lbl, url) for lbl, url in getattr(m, "buttons", []) if url and len(url) < 2000]
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [[{"text": lbl, "url": url}] for lbl, url in buttons]}
        r = session.post(f"https://api.telegram.org/bot{token}/sendMessage", json=body, timeout=20)
        if not r.ok:
            raise RuntimeError(f"Telegram refused the message: {r.status_code} {r.text[:200]}")
    return f"sent {len(messages)} to Telegram"


def send_document(path, caption: str, session=None) -> str:
    """Attach a file (the HTML report) so it opens on the phone."""
    token, chat = _creds()
    if not token or not chat:
        return "report not sent (Telegram not set up)"
    if session is None:
        import requests
        session = requests
    with open(path, "rb") as fh:
        r = session.post(f"https://api.telegram.org/bot{token}/sendDocument",
                         data={"chat_id": chat, "caption": caption[:1000]},
                         files={"document": ("flight-report.html", fh, "text/html")}, timeout=60)
    if not r.ok:
        raise RuntimeError(f"Telegram refused the report: {r.status_code} {r.text[:200]}")
    return "report sent"
