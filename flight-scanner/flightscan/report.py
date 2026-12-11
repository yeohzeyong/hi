"""Terminal tables and a single-file HTML report."""

from __future__ import annotations

import html
from datetime import date
from urllib.parse import quote

from .climate import MONTHS, comfort
from .scoring import Trip, month_label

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


def google_flights_link(t: Trip, party: dict) -> str:
    q = (f"Flights from {t.fare.origin} to {t.fare.destination} on {t.fare.depart} "
         f"through {t.fare.ret} for {party['adults']} adults and {party['children']} children")
    return "https://www.google.com/travel/flights?q=" + quote(q)


def money(x: float) -> str:
    return f"RM {x:,.0f}"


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
    print(f"\nTop {min(limit, len(trips))} trips by value "
          f"({party['adults']} adults, {party['children']} children)\n")
    hdr = (f"{'#':>2} {'value':>5}  {'route':<9} {'city':<8} {'dates':<24} {'air':<3} "
           f"{'stops':>5} {'family total':>13} {'/person':>9} {'comfort':>7}  notes")
    print(hdr)
    print("-" * len(hdr))
    for i, t in enumerate(trips[:limit], 1):
        f = t.fare
        notes = ", ".join(t.tags + [f"busy: {p}" for p in t.peaks])
        print(f"{i:>2} {t.value:>5.1f}  {f.origin}-{f.destination:<5} {t.city:<8} "
              f"{f.depart:%d %b}-{f.ret:%d %b %Y} {f'({f.nights}n)':<5} {f.airline:<3} "
              f"{f.transfers_out}/{f.transfers_back:<3} {money(t.family_total):>13} "
              f"{money(t.per_person):>9} {t.comfort:>7}  {notes}")
    print("\nfamily total = all fares + budget-airline extras (bags, meals, seats) "
          "+ getting to the airport")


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
        tags = "".join(f"<span class='tag'>{html.escape(x)}</span>" for x in t.tags)
        tags += "".join(f"<span class='tag busy'>busy: {html.escape(p)}</span>" for p in t.peaks)
        links = f"<a href='{google_flights_link(t, party)}' target='_blank' rel='noopener'>Google Flights</a>"
        if f.link:
            links += f" · <a href='{html.escape(f.link)}' target='_blank' rel='noopener'>fare</a>"
        extras = f"+{money(t.extras_part)} extras" if t.extras_part else "bags incl."
        out.append(
            f"<tr><td class='num'>{i}</td><td class='num'><b>{t.value:.0f}</b></td>"
            f"<td>{f.origin} → {html.escape(t.city)}</td>"
            f"<td>{f.depart:%a %d %b} – {f.ret:%a %d %b %Y}<br><span class='muted'>{f.nights} nights</span></td>"
            f"<td>{f.airline}{' (budget)' if t.budget_airline else ''}<br>"
            f"<span class='muted'>{'direct' if not (f.transfers_out or f.transfers_back) else f'{f.transfers_out}/{f.transfers_back} stops'}</span></td>"
            f"<td class='num'><b>{money(t.family_total)}</b><br><span class='muted'>{extras}</span></td>"
            f"<td class='num'>{money(t.per_person)}</td><td class='num'>{t.comfort}</td>"
            f"<td style='white-space:normal;min-width:180px'>{tags}"
            f"<br><span class='muted'>{html.escape(', '.join(t.weather_notes))}</span></td>"
            f"<td>{links}</td></tr>")
    return "".join(out)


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
            f"<p class='muted'>Cheapest family total found per city and departure month "
            f"(greener = cheaper). Blank = too cold/hot/rainy, so not scanned, or no fare found.</p></div>")


def write_html(path, trips: list[Trip], cfg: dict, months: list[str], provider: str,
               min_weather: int, limit: int = 25) -> None:
    party = cfg["party"]
    dests = cfg["destinations"]
    demo = provider == "demo"
    kpis = ""
    if trips:
        best = trips[0]
        cheap = min(trips, key=lambda t: t.family_total)
        nice = max(trips, key=lambda t: (t.comfort, -t.family_total))

        def kpi(label, t):
            return (f"<div class='kpi'><small>{label}</small><b>{money(t.family_total)}</b>"
                    f"{t.fare.origin} → {html.escape(t.city)}, {t.fare.depart:%d %b}–{t.fare.ret:%d %b %Y}"
                    f"<br><small>value {t.value:.0f} · comfort {t.comfort}</small></div>")
        kpis = ("<div class='kpis'>" + kpi("Best value", best) + kpi("Cheapest", cheap)
                + kpi("Nicest weather", nice) + "</div>")

    demo_html = ("<div class='demo'>DEMO DATA: the prices below are made up so you can see how "
                 "the report works. Set TRAVELPAYOUTS_TOKEN and run without --demo for real fares.</div>"
                 if demo else "")
    body = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Family trip scanner: Japan & Korea</title><style>{CSS}</style></head><body><main>
<h1>Japan & Korea family trip scanner</h1>
<p class="sub">From Kuala Lumpur or Singapore · {party['adults']} adults, {party['children']} children
· comfortable months only · built {date.today():%d %b %Y} · fares from {provider}</p>
{demo_html}{kpis}
<h2>When is the weather comfortable?</h2>
{_heatmap(dests, min_weather)}
<h2>Top trips by value</h2>
<div class="card"><table>
<tr><th class='num'>#</th><th class='num'>Value</th><th>Route</th><th>Dates</th><th>Airline</th>
<th class='num'>Family total</th><th class='num'>Per person</th><th class='num'>Comfort</th><th>Why</th><th>Check</th></tr>
{_trip_rows(trips[:limit], party)}</table>
<p class="muted">Value = {cfg['weights']['price']:.0%} price + {cfg['weights']['comfort']:.0%} comfort
+ {cfg['weights']['convenience']:.0%} convenience. Family total adds budget-airline bags, meals and seats
and the trip to the airport, so budget and full-service fares compare fairly.
Fares are cached prices other travellers found recently: always confirm the price for your
whole family before you book.</p></div>
<h2>Cheapest family total by month</h2>
{_matrix(trips, dests, months)}
</main></body></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
