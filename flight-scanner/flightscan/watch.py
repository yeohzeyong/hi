"""Deal watcher: remembers prices between scans and alerts on cheap flights.

A trip counts as a deal when its weather is comfortable and ANY of these holds:
  * the family total is at or under your budget (alerts.budget_family_total)
  * it is well below the usual price for that route and month
    (alerts.below_typical, compared with the median of earlier scans)
  * it is a new lowest price for that route and month (alerts.new_low)

Each trip is announced once; it is announced again only if its price falls
further (alerts.realert_drop). Alerts go to Telegram when TELEGRAM_BOT_TOKEN
and TELEGRAM_CHAT_ID are set (FLIGHT_TELEGRAM_CHAT_ID overrides the chat),
otherwise they are printed.
"""

from __future__ import annotations

import json
import os
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .scoring import Trip

KEEP_SAMPLES = 120  # per route-month: about 2 weeks of scans every 3 hours


@dataclass
class Deal:
    trip: Trip
    reasons: list[str]
    typical: float | None


def route_key(t: Trip) -> str:
    return f"{t.fare.origin}-{t.fare.destination}-{t.fare.depart:%Y-%m}"


def trip_key(t: Trip) -> str:
    f = t.fare
    return f"{f.origin}-{f.destination}-{f.depart}-{f.ret}-{f.airline}"


def load_history(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"routes": {}, "alerted": {}}


def save_history(path: Path, hist: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(hist, indent=1, sort_keys=True), encoding="utf-8")


def find_deals(trips: list[Trip], hist: dict, rules: dict) -> list[Deal]:
    """Compare this scan with history. Call before update_history()."""
    budget = rules.get("budget_family_total")
    below = rules.get("below_typical", 0.15)
    new_low = rules.get("new_low", 0.05)
    min_samples = rules.get("min_samples", 4)
    min_comfort = rules.get("min_comfort", 75)
    realert = rules.get("realert_drop", 0.05)

    deals: dict[str, Deal] = {}
    for t in sorted(trips, key=lambda t: t.family_total):
        if t.comfort < min_comfort:
            continue
        past = [s[1] for s in hist["routes"].get(route_key(t), {}).get("samples", [])]
        typical = statistics.median(past) if len(past) >= min_samples else None
        reasons = []
        if budget and t.family_total <= budget:
            reasons.append(f"under your budget of RM {budget:,.0f}")
        if typical and t.family_total <= typical * (1 - below):
            reasons.append(f"{1 - t.family_total / typical:.0%} below the usual "
                           f"RM {typical:,.0f} for this route and month")
        if len(past) >= min_samples and t.family_total <= min(past) * (1 - new_low):
            reasons.append(f"new lowest price (was RM {min(past):,.0f})")
        if not reasons:
            continue
        last = hist["alerted"].get(trip_key(t))
        if last and t.family_total > last["total"] * (1 - realert):
            continue  # already told you about this one
        # one alert per route-month per run: the cheapest
        deals.setdefault(route_key(t), Deal(t, reasons, typical))
    ranked = sorted(deals.values(), key=lambda d: d.trip.value, reverse=True)
    return ranked[: rules.get("max_alerts_per_run", 5)]


def update_history(trips: list[Trip], hist: dict, deals: list[Deal]) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    lows: dict[str, float] = {}
    for t in trips:
        k = route_key(t)
        lows[k] = min(lows.get(k, t.family_total), t.family_total)
    for k, low in lows.items():
        r = hist["routes"].setdefault(k, {"samples": []})
        r["samples"].append([now, low])
        r["samples"] = r["samples"][-KEEP_SAMPLES:]
        r["all_time_low"] = min(low, r.get("all_time_low", low))
    for d in deals:
        hist["alerted"][trip_key(d.trip)] = {"total": d.trip.family_total, "at": now}
    # forget alerts for trips that have already departed
    today = datetime.now(timezone.utc).date().isoformat()
    hist["alerted"] = {k: v for k, v in hist["alerted"].items()
                       if k.split("-", 2)[2][:10] >= today}


def format_alert(d: Deal, party: dict, gf_link: str) -> str:
    t, f = d.trip, d.trip.fare
    stops = "direct" if not (f.transfers_out or f.transfers_back) else f"{f.transfers_out}/{f.transfers_back} stops"
    lines = [
        f"✈️ Cheap flight: {f.origin} → {t.city}, {t.country}",
        f"{f.depart:%a %d %b} – {f.ret:%a %d %b %Y} ({f.nights} nights)",
        f"{f.airline}{' (budget)' if t.budget_airline else ''}, {stops}",
        f"Family total RM {t.family_total:,.0f} ({party['adults']}A+{party['children']}C)"
        f" · RM {f.price_per_adult:,.0f} per adult fare",
    ]
    if t.extras_part:
        lines.append(f"  includes RM {t.extras_part:,.0f} for bags, meals, seats")
    if t.transfer_part:
        lines.append(f"  includes RM {t.transfer_part:,.0f} to get to Singapore")
    lines.append("Why: " + "; ".join(d.reasons))
    lines.append(f"Weather comfort {t.comfort}/100"
                 + (f" · {', '.join(t.weather_notes)}" if t.weather_notes else ""))
    if t.peaks:
        lines.append("⚠️ Busy period: " + ", ".join(t.peaks))
    lines.append(f"Check: {gf_link}")
    if f.link:
        lines.append(f"Fare: {f.link}")
    lines.append("Prices are cached - confirm for the whole family before booking.")
    return "\n".join(lines)


def send(messages: list[str], session=None) -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("FLIGHT_TELEGRAM_CHAT_ID") or os.environ.get("TELEGRAM_CHAT_ID")
    if not messages:
        return "no deals"
    if not token or not chat:
        for m in messages:
            print("\n" + m)
        return "printed (Telegram not set up)"
    if session is None:
        import requests
        session = requests
    for m in messages:
        r = session.post(f"https://api.telegram.org/bot{token}/sendMessage",
                         json={"chat_id": chat, "text": m, "disable_web_page_preview": True},
                         timeout=20)
        if not r.ok:
            raise RuntimeError(f"Telegram refused the message: {r.status_code} {r.text[:200]}")
    return f"sent {len(messages)} to Telegram"
