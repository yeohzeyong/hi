"""Terminal tables and a single-file HTML report."""

from __future__ import annotations

import html
from datetime import date
from urllib.parse import quote

from .climate import MONTHS, comfort
from .baseline import cheap_under, promo_under
from . import currency as cur
from .leave import busy_icon
from .scoring import Trip, diverse, month_label, travel_windows

FEEL_COLORS = {
    "too cold": ("#1e4f8a", "#fff"),
    "chilly": ("#8fb8e8", "#0b1f33"),
    "cool": ("#bfe3c6", "#0d2b14"),
    "comfortable": ("#2f9e5b", "#fff"),
    "mild": ("#7cc48f", "#0d2b14"),
    "warm": ("#f2b950", "#3a2600"),
    "too hot": ("#c8432f", "#fff"),
    "rainy": ("#8c8f99", "#fff"),
}


def _people(party: dict) -> str:
    a, c = party["adults"], party["children"]
    out = f"{a} adult{'s' if a != 1 else ''}"
    return out + (f" and {c} child{'ren' if c != 1 else ''}" if c else "")


def google_flights_link(t: Trip, party: dict) -> str:
    if t.fare.source == "google" and t.fare.link:
        return t.fare.link   # the exact search: family, direct, these dates
    q = (f"Flights from {t.fare.origin} to {t.fare.destination} on {t.fare.depart} "
         f"through {t.fare.ret} for " + _people(party))
    return "https://www.google.com/travel/flights?q=" + quote(q)


def money(x: float) -> str:
    return cur.fmt(x)


def _action(t: Trip) -> str:
    return t.verdict.action if t.verdict else "-"


VERDICT_STYLE = {"BUY NOW": ("#1d7a43", "#fff"), "BUY": ("#2f9e5b", "#fff"),
                 "BUY SOON": ("#f2b950", "#3a2600"), "WAIT": ("#e8eef7", "#1f4f86"),
                 "SKIP": ("#eee", "#61656e"), "-": ("#eee", "#61656e")}


# ------------------------------------------------------------------ terminal

def print_seasons(dests: list[dict], min_weather: int) -> None:
    print("\nWeather comfort by month (100 = ideal for a family from KL/SG)")
    print("  legend: ok = comfortable, ~ = borderline, C = too cold/chilly, H = too hot/warm, R = rainy\n")
    print(f"{'':9}" + "".join(f"{m:>6}" for m in MONTHS))
    for d in dests:
        cells = []
        for m in range(1, 13):
            c = comfort(d["climate"], m)
            mark = {"too cold": "C", "chilly": "C", "too hot": "H", "warm": "H",
                    "rainy": "R"}.get(c.feel, "ok" if c.weather >= min_weather else "~")
            cells.append(f"{c.score:>4}{mark:<2}")
        print(f"{d['name']:9}" + "".join(cells))
    print()


def print_trips(trips: list[Trip], party: dict, limit: int = 15) -> None:
    if not trips:
        print("No trips found.")
        return
    solo = party["adults"] + party["children"] + party.get("infants", 0) == 1
    print("\nCheapest trips, at most 3 per city "
          + ("(per person, return, direct)\n" if solo else
             f"({party['adults']} adults, {party['children']} children)\n"))
    hdr = (f"{'#':>2} {'value':>5}  {'route':<9} {'city':<8} {'dates':<24} {'air':<3} "
           f"{'stops':>5} {'price':>10} {'leave':>5} {'comfort':>7}  {'verdict':<9} notes")
    print(hdr)
    print("-" * len(hdr))
    for i, t in enumerate(diverse(trips)[:limit], 1):
        f = t.fare
        notes = ", ".join(t.tags + (["both weekends"] if t.weekends >= 2 else [])
                          + [f"🎉 {h}" for h in dict.fromkeys(t.holidays)]
                          + [f"{busy_icon(b)} {b}" for b in t.busy]
                          + [f"busy: {p}" for p in t.peaks if not (t.busy and "school" in p)]
                          + t.notes)
        print(f"{i:>2} {t.value:>5.1f}  {f.origin}-{f.destination:<5} {t.city:<8} "
              f"{f.depart:%d %b}-{f.ret:%d %b %Y} {f'({f.nights}n)':<5} {f.airline:<3} "
              f"{f.transfers_out}/{f.transfers_back:<3} {money(t.family_total):>10} "
              f"{(str(t.leave) + 'd') if t.leave else '-':>5} {t.comfort:>7}  {_action(t):<9} {notes}")
    print("\nprice = per person, return, direct (or the whole party if set in config.yaml); "
          "leave = days off work the dates need (public holidays excluded)")


# ---------------------------------------------------------------------- html

CSS = """
:root{--bg:#f7f7f5;--card:#fff;--ink:#1b1d21;--muted:#61656e;--line:#e3e3df;--accent:#2f6fb2}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:1100px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:32px 0 8px}
.sub{color:var(--muted);margin:0 0 16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;overflow-x:auto}
.demo{background:#fff4d6;border:1px solid #e7c66b;border-radius:10px;padding:12px 16px;margin:16px 0;font-weight:600}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{font-weight:600;color:var(--muted);font-size:12px;text-transform:uppercase;letter-spacing:.03em}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.heat td{text-align:center;font-size:12px;padding:6px 4px;border:2px solid var(--card);border-radius:6px}
.heat td.city{text-align:left;font-weight:600;font-size:14px}
.tag{display:inline-block;padding:1px 7px;border-radius:999px;font-size:12px;margin-right:4px;background:#e8eef7;color:#1f4f86}
.tag.busy{background:#fde7e3;color:#8a2a1a}
.legend span{display:inline-block;padding:2px 8px;border-radius:6px;margin:2px 4px 2px 0;font-size:12px}
.muted{color:var(--muted)}a{color:var(--accent)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:12px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi b{display:block;font-size:20px}.kpi small{color:var(--muted)}
"""


def _heatmap(dests: list[dict], min_weather: int) -> str:
    rows = ["<tr><th></th>" + "".join(f"<th>{m}</th>" for m in MONTHS) + "</tr>"]
    for d in dests:
        cells = [f"<td class='city'>{html.escape(d['name'])}"
                 f"<br><span class='muted' style='font-weight:400;font-size:12px'>{d['country']}</span></td>"]
        for m in range(1, 13):
            c = comfort(d["climate"], m)
            bg, fg = FEEL_COLORS[c.feel]
            star = " ★" if (c.weather >= min_weather and c.feel in ("comfortable", "cool", "mild")) else ""
            tip = f"{d['name']} {MONTHS[m-1]}: high {c.high:.0f}°C, low {c.low:.0f}°C. " + "; ".join(c.notes)
            cells.append(f"<td style='background:{bg};color:{fg}' title='{html.escape(tip, quote=True)}'>"
                         f"<b>{c.high:.0f}°</b>/{c.low:.0f}°<br>{c.feel}{star}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    legend = "".join(f"<span style='background:{b};color:{f}'>{k}</span>" for k, (b, f) in FEEL_COLORS.items())
    return (f"<div class='card'><table class='heat'>{''.join(rows)}</table>"
            f"<p class='legend'>{legend}</p><p class='muted'>Average daytime high / night low. "
            f"★ = scanned for flights (comfortable, no rainy season). Hover a cell for details.</p></div>")


def _trip_rows(trips: list[Trip], party: dict) -> str:
    out = []
    for i, t in enumerate(trips, 1):
        f = t.fare
        bg, fg = VERDICT_STYLE.get(_action(t), VERDICT_STYLE["-"])
        v = t.verdict
        tags = (f"<span class='tag' style='background:{bg};color:{fg};font-weight:600'>{_action(t)}</span>"
                if v else "")
        if v:
            tags += f"<span class='muted'>{html.escape('; '.join(v.reasons))}</span><br>"
        tags += "".join(f"<span class='tag'>{html.escape(x)}</span>" for x in t.tags)
        tags += "".join(f"<span class='tag busy'>busy: {html.escape(p)}</span>" for p in t.peaks
                        if not (t.busy and "school" in p))
        tags += "".join(f"<br><span class='muted'>ℹ️ {html.escape(n)}</span>" for n in t.notes)
        links = f"<a href='{google_flights_link(t, party)}' target='_blank' rel='noopener'>Google Flights</a>"
        if f.link:
            links += f" · <a href='{html.escape(f.link)}' target='_blank' rel='noopener'>fare</a>"
        extras = (f"+{money(t.extras_part)} extras" if t.extras_part else
                  "per person" if t.pax == 1 else "bags incl.")
        out.append(
            f"<tr><td class='num'>{i}</td><td class='num'><b>{t.value:.0f}</b></td>"
            f"<td>{f.origin} → {html.escape(t.city)}</td>"
            f"<td>{f.depart:%a %d %b} – {f.ret:%a %d %b %Y}<br><span class='muted'>{f.nights} nights</span></td>"
            f"<td>{f.airline}{' (budget)' if t.budget_airline else ''}<br>"
            f"<span class='muted'>{'direct' if not (f.transfers_out or f.transfers_back) else f'{f.transfers_out}/{f.transfers_back} stops'}</span></td>"
            f"<td class='num'><b>{money(t.family_total)}</b><br><span class='muted'>{extras}</span></td>"
            + (f"<td class='num'><b>{money(t.trip_total)}</b><br><span class='muted'>{money(t.per_day)}/day</span></td>"
               if t.hotel_part else f"<td>{_leave_cell(t)}</td>") +
            f"<td class='num'>{t.comfort}</td>"
            f"<td style='white-space:normal;min-width:260px'>{tags}"
            f"<br><span class='muted'>{html.escape(', '.join(t.weather_notes))}</span></td>"
            f"<td>{links}</td></tr>")
    return "".join(out)


def _leave_cell(t: Trip) -> str:
    if not (t.leave or t.weekends):
        return "<span class='muted'>–</span>"
    out = f"<b>{t.leave}</b> days leave"
    if t.weekends >= 2:
        out += "<br><span class='muted'>both weekends</span>"
    for h in dict.fromkeys(t.holidays):
        out += f"<br><span class='tag'>🎉 {html.escape(h)}</span>"
    for b in t.busy:
        out += f"<br><span class='tag busy'>{busy_icon(b)} {html.escape(b)}</span>"
    return out


def _matrix(trips: list[Trip], dests: list[dict], months: list[str]) -> str:
    cheapest: dict = {}
    for t in trips:
        k = (t.city, t.fare.depart.strftime("%Y-%m"))
        if k not in cheapest or t.family_total < cheapest[k].family_total:
            cheapest[k] = t
    used = [m for m in months if any(k[1] == m for k in cheapest)]
    if not used:
        return ""
    head = "<tr><th>City</th>" + "".join(f"<th class='num'>{month_label(m)}</th>" for m in used) + "</tr>"
    allv = [t.family_total for t in cheapest.values()]
    lo, hi = min(allv), max(allv)
    rows = []
    for d in dests:
        cells = [f"<td><b>{html.escape(d['name'])}</b></td>"]
        for m in used:
            t = cheapest.get((d["name"], m))
            if not t:
                cells.append("<td class='num muted'>–</td>")
                continue
            share = 0 if hi == lo else (t.family_total - lo) / (hi - lo)
            bg = f"rgba(47,158,91,{0.35 * (1 - share):.2f})"
            cells.append(f"<td class='num' style='background:{bg}'>{money(t.family_total)}"
                         f"<br><span class='muted'>{t.fare.origin}</span></td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return (f"<div class='card'><table>{head}{''.join(rows)}</table>"
            f"<p class='muted'>Cheapest price found per city and departure month "
            f"(greener = cheaper). Blank = too cold/hot/rainy, so not scanned, or no fare found.</p></div>")


def _gauge(current: float | None, b, rules: dict) -> str:
    """Where the price sits: promo | cheap | fair | pricey, with a marker."""
    pu, cu = promo_under(b, rules), cheap_under(b, rules)
    lo, hi = b.median * 0.6, b.median * 1.3
    span = hi - lo

    def x(v):
        return max(0.0, min(100.0, (v - lo) / span * 100))
    bands = [("#1d7a43", lo, pu), ("#7cc48f", pu, cu),
             ("#e9e5d6", cu, b.median * 1.05), ("#f0b7a9", b.median * 1.05, hi)]
    rects = "".join(f"<rect x='{x(a):.1f}%' y='4' width='{max(0, x(c) - x(a)):.1f}%' height='10' fill='{col}'/>"
                    for col, a, c in bands)
    mark = (f"<rect x='{x(current) - 0.6:.1f}%' y='0' width='1.2%' height='18' fill='#1b1d21'/>"
            if current else "")
    return f"<svg width='160' height='18' role='img'>{rects}{mark}</svg>"


def _spark(samples: list) -> str:
    vals = [s[1] for s in samples][-60:]
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    rng = (hi - lo) or 1
    pts = " ".join(f"{i / (len(vals) - 1) * 118 + 1:.1f},{17 - (v - lo) / rng * 15:.1f}"
                   for i, v in enumerate(vals))
    return (f"<svg width='120' height='18'><polyline points='{pts}' fill='none' "
            f"stroke='#2f6fb2' stroke-width='1.5'/></svg>")


def _baseline_table(trips: list[Trip], hist: dict, bases: dict, rules: dict) -> str:
    if not bases:
        return ""
    best: dict = {}
    for t in trips:
        if t.route_key not in best or t.family_total < best[t.route_key].family_total:
            best[t.route_key] = t
    rows = []
    for key in sorted(bases, key=lambda k: (k.split("-", 2)[2], k)):
        b = bases[key]
        if not b:
            continue
        o, c, m = key.split("-", 2)
        t = best.get(key)
        cur = t.family_total if t else None
        samples = hist.get("routes", {}).get(key, {}).get("samples", []) if hist else []
        rows.append(
            f"<tr><td>{o} → {c}</td><td>{month_label(m)}</td>"
            f"<td class='num'>{money(b.median)}</td><td class='num'>{money(cheap_under(b, rules))}</td>"
            f"<td class='num'>{money(promo_under(b, rules))}</td>"
            f"<td class='num'><b>{money(cur) if cur else '–'}</b></td>"
            f"<td>{_gauge(cur, b, rules)}</td><td>{_action(t) if t else '–'}</td>"
            f"<td>{_spark(samples)}</td><td>{_google(hist, key)}</td>"
            f"<td class='muted'>{b.source} · {b.confidence}</td></tr>")
    return ("<div class='card'><table><tr><th>Route</th><th>Month</th><th class='num'>Normal</th>"
            "<th class='num'>Cheap under</th><th class='num'>Promo under</th><th class='num'>Now</th>"
            "<th>Where it sits</th><th>Verdict</th><th>Trend</th><th>Google says</th><th>Baseline from</th></tr>"
            + "".join(rows) + "</table><p class='muted'>Prices as in the table above. Gauge: dark green = "
            "promotion level, light green = cheap, beige = normal, pink = expensive; the black mark is "
            "today's cheapest. Baseline from history (your own scans) is the most reliable; "
            "a guess is replaced as soon as real prices are collected. Google says = Google Flights' own "
            "low / typical / high verdict for those dates (needs SERPAPI_KEY).</p></div>")


def _google(hist: dict, key: str) -> str:
    ins = (hist or {}).get("insights", {}).get(key)
    if not ins or not ins.get("level"):
        return "<span class='muted'>–</span>"
    lo, hi = ins.get("typical_low"), ins.get("typical_high")
    rng = f"<br><span class='muted'>typical {money(lo)}–{money(hi)}</span>" if lo and hi else ""
    return f"{html.escape(str(ins['level']))}{rng}"


def write_html(path, trips: list[Trip], cfg: dict, months: list[str], provider: str,
               min_weather: int, limit: int = 25, hist: dict | None = None,
               bases: dict | None = None) -> None:
    party = cfg["party"]
    dests = cfg["destinations"]
    demo = provider == "demo"
    price_mode = cfg.get("weights", {}).get("mode") == "price"
    solo = party["adults"] + party["children"] + party.get("infants", 0) == 1
    who = ("1 adult: prices per person, return, ticket only" if solo else
           f"{party['adults']} adults, {party['children']} children")
    unit = "per person" if solo else "family total"
    kpis = ""
    if trips:
        best = trips[0]
        cheap = min(trips, key=lambda t: t.family_total)
        nice = max(trips, key=lambda t: (t.comfort, -t.family_total))

        def kpi(label, t):
            extra = f"{t.leave} days leave · " if t.leave else f"value {t.value:.0f} · "
            return (f"<div class='kpi'><small>{label}</small><b>{money(t.family_total)}</b>"
                    f"{t.fare.origin} → {html.escape(t.city)}, {t.fare.depart:%a %d %b}–{t.fare.ret:%a %d %b %Y}"
                    f"<br><small>{extra}comfort {t.comfort}</small></div>")
        if price_mode:
            both = [t for t in trips if t.weekends >= 2]
            kpis = ("<div class='kpis'>" + kpi("Cheapest", cheap)
                    + (kpi("Cheapest using both weekends", min(both, key=lambda t: t.family_total))
                       if both else "")
                    + kpi("Nicest weather", nice) + "</div>")
        else:
            kpis = ("<div class='kpis'>" + kpi("Best value", best) + kpi("Cheapest", cheap)
                    + kpi("Nicest weather", nice) + "</div>")

    tr = cfg.get("trip") or {}
    order_note = (
        f"Order: cheapest first; trips within {cur.SYM}{cfg['weights'].get('prefer_within', 50)} of each other "
        "are ordered by both weekends, then a public holiday inside, then dates clear of Malaysian "
        "school and public holidays (🏫 / 🇲🇾, busier from KL), then weather. Leave = weekdays off "
        f"work (public holidays don't count); every trip covers at least {tr.get('weekdays', 7)} weekdays "
        f"and takes at most {tr.get('max_leave_days', 7)} days of leave."
        if price_mode else
        f"Value = {cfg['weights']['price']:.0%} price + {cfg['weights']['comfort']:.0%} comfort + "
        f"{cfg['weights']['convenience']:.0%} convenience.")
    wins = travel_windows(cfg)
    windows_txt = (" · school holidays: " + ", ".join(f"{a:%d %b}–{b:%d %b}" for a, b, _ in wins[:6])
                   if wins else "")
    baseline_html = _baseline_table(trips, hist or {}, bases or {}, cfg.get("alerts", {}))
    demo_html = ("<div class='demo'>DEMO DATA: the prices below are made up so you can see how "
                 "the report works. Set TRAVELPAYOUTS_TOKEN and run without --demo for real fares.</div>"
                 if demo else "")
    body = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Flight scanner: Japan, Korea, Taiwan, Beijing & Australia</title><style>{CSS}</style></head><body><main>
<h1>Japan, Korea, Taiwan, Beijing & Australia flight scanner</h1>
<p class="sub">From Kuala Lumpur or Singapore · {who}
· direct flights, comfortable months only{windows_txt} · built {date.today():%d %b %Y} · fares from {provider}</p>
{demo_html}{kpis}
<h2>When is the weather comfortable?</h2>
{_heatmap(dests, min_weather)}
<h2>{"Cheapest trips" if price_mode else "Top trips by value"} <span class='muted' style='font-size:14px;font-weight:400'>(at most 3 per city)</span></h2>
<div class="card"><table>
<tr><th class='num'>#</th><th class='num'>Value</th><th>Route</th><th>Dates</th><th>Airline</th>
<th class='num'>{"Price" if solo else "Flights"}</th><th>{"Whole trip" if cfg.get("estimate_ground_costs") else "Leave"}</th><th class='num'>Comfort</th><th>Why</th><th>Check</th></tr>
{_trip_rows(diverse(trips)[:limit], party)}</table>
<p class="muted">Verdict: BUY NOW = promotion-level price, BUY = cheap, BUY SOON = fair price close
to departure; all three need comfortable weather, no busy period and direct flights.
WAIT = normal price, hold out for a promotion. SKIP = not worth it (weather, crowds, stops).<br>
{order_note}
Always confirm the price on the airline's site before you book.</p></div>
<h2>Price baseline: when is it cheap?</h2>
{baseline_html}
<h2>Cheapest {unit} by month</h2>
{_matrix(trips, dests, months)}
</main></body></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
