"""Trip dates that fit your annual leave.

Rules (config.yaml `trip`):
* the trip covers at least `weekdays` weekdays (7): enough days away;
* it takes at most `max_leave_days` days of leave (7). A public holiday on a
  weekday is a day off you don't need leave for, so a holiday inside the trip
  saves leave or makes the trip longer;
* ideally it uses both weekends (Sat+Sun before and after), e.g. Sat -> Tue
  11 days later, or Thu -> Sun.

Price comes first: weekends and holidays only decide between trips whose
prices are close (`prefer_within`, RM per person).
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta


def holidays(cfg: dict) -> dict[date, str]:
    out = {}
    for h in cfg.get("public_holidays", []) or []:
        d = h["date"] if isinstance(h["date"], date) else date.fromisoformat(str(h["date"]))
        out[d] = h["name"]
    return out


def _days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def weekdays(dep: date, ret: date) -> int:
    return sum(1 for d in _days(dep, ret) if d.weekday() < 5)


def leave_needed(dep: date, ret: date, hol: dict) -> int:
    """Days of leave the trip takes: weekdays that are not public holidays
    (travel days count: you are not at work)."""
    return sum(1 for d in _days(dep, ret) if d.weekday() < 5 and d not in hol)


def full_weekends(dep: date, ret: date) -> int:
    return sum(1 for d in _days(dep, ret) if d.weekday() == 5 and d + timedelta(days=1) <= ret)


def holidays_inside(dep: date, ret: date, hol: dict) -> list[str]:
    """Weekday public holidays inside the trip (the ones that save leave)."""
    return [hol[d] for d in _days(dep, ret) if d in hol and d.weekday() < 5]


def rules(cfg: dict) -> tuple[int, int]:
    t = cfg.get("trip", {}) or {}
    return t.get("weekdays", 7), t.get("max_leave_days", 7)


def fits(dep: date, ret: date, cfg: dict, hol: dict | None = None) -> bool:
    hol = holidays(cfg) if hol is None else hol
    need_days, max_leave = rules(cfg)
    return weekdays(dep, ret) >= need_days and leave_needed(dep, ret, hol) <= max_leave


def trip_pairs(month: str, cfg: dict, today: date | None = None, windows=()) -> list[tuple[date, date]]:
    """Every (depart, return) leaving in `month` that fits the leave rules."""
    from .scoring import in_windows
    hol = holidays(cfg)
    need_days, max_leave = rules(cfg)
    y, m = map(int, month.split("-"))
    today = today or date.today()
    out = []
    for day in range(1, calendar.monthrange(y, m)[1] + 1):
        dep = date(y, m, day)
        if dep <= today + timedelta(days=2):
            continue
        # shortest trip with enough weekdays, then longer while leave allows
        for length in range(need_days, need_days + 4 + 2 * 3):
            ret = dep + timedelta(days=length - 1)
            if leave_needed(dep, ret, hol) > max_leave:
                break
            if weekdays(dep, ret) >= need_days and (not windows or in_windows(dep, ret, windows)):
                out.append((dep, ret))
    return out


def malaysian(dep: date, ret: date, cfg: dict) -> list[str]:
    """Malaysian school breaks and public holidays inside the trip: no
    effect on leave, but flights from KL are busier and dearer."""
    out = []
    for p in cfg.get("peaks", []) or []:
        if p.get("kind") == "school":
            a, b = (date.fromisoformat(str(p[k])) for k in ("start", "end"))
            if dep <= b and ret >= a:
                out.append("MY school holidays")
    for h in cfg.get("malaysia_public_holidays", []) or []:
        d = date.fromisoformat(str(h["date"]))
        if dep <= d <= ret:
            out.append(h["name"])
    return list(dict.fromkeys(out))


def describe(dep: date, ret: date, cfg: dict, hol: dict | None = None) -> dict:
    hol = holidays(cfg) if hol is None else hol
    return {"days": (ret - dep).days + 1, "leave": leave_needed(dep, ret, hol),
            "weekends": full_weekends(dep, ret), "holidays": holidays_inside(dep, ret, hol),
            "busy": malaysian(dep, ret, cfg)}


def label(info: dict) -> str:
    s = f"{info['days']} days, {info['leave']} days of leave"
    if info["weekends"] >= 2:
        s += ", both weekends"
    if info["holidays"]:
        s += ", 🎉 " + " + ".join(dict.fromkeys(info["holidays"]))
    for b in info.get("busy") or []:
        s += f", {busy_icon(b)} {b}"
    return s


def busy_icon(name: str) -> str:
    return "🏫" if "school" in name else "🇲🇾"
