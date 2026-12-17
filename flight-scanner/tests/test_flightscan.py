from datetime import date
from pathlib import Path

import pytest

from flightscan.__main__ import load_config, main, plan_searches, upcoming_months
from flightscan.climate import comfort, comfortable_months
from flightscan.providers import DemoProvider, Fare, TravelpayoutsProvider
from flightscan.scoring import build_trip, rank

CFG = Path(__file__).resolve().parent.parent / "config.yaml"


@pytest.fixture
def cfg():
    return load_config(CFG)


def test_too_cold_and_too_hot_months_are_never_scanned():
    for city in ("tokyo", "osaka", "seoul", "busan", "jeju", "fukuoka"):
        good = comfortable_months(city)
        assert 1 not in good and 2 not in good, city      # winter
        assert 7 not in good and 8 not in good, city      # summer heat
    assert comfortable_months("tokyo") == [4, 5, 10, 11]
    assert 6 not in comfortable_months("tokyo")           # rainy season


def test_sapporo_is_the_summer_escape():
    good = comfortable_months("sapporo")
    assert {6, 7, 9}.issubset(good)
    assert 2 not in good


def test_feel_labels():
    assert comfort("seoul", 1).feel == "too cold"
    assert comfort("osaka", 8).feel == "too hot"
    assert comfort("tokyo", 6).feel == "warm"
    assert comfort("tokyo", 10).feel == "comfortable"


def test_highlight_lifts_month_but_never_rescues_bad_weather():
    assert comfort("tokyo", 11).score > comfort("tokyo", 10).score   # autumn leaves
    feb = comfort("sapporo", 2)
    assert feb.score == 0 and any("harsh" in n for n in feb.notes)


def _fare(**kw):
    base = dict(origin="KUL", destination="TYO", depart=date(2027, 10, 10),
                ret=date(2027, 10, 18), price_per_adult=1000, airline="MH",
                transfers_out=0, transfers_back=0)
    base.update(kw)
    return Fare(**base)


TOKYO = {"code": "TYO", "name": "Tokyo", "country": "Japan", "climate": "tokyo"}


def test_family_priced_fare_is_used_as_is(cfg):
    t = build_trip(_fare(price_total=6200.0, price_per_adult=0.0, airline="MH"), TOKYO, cfg)
    assert t.fare_part == 6200 and t.family_total == 6200


def test_budget_airline_by_name(cfg):
    f = _fare(airline="multi", extra={"airline_names": ["AirAsia X"]})
    assert build_trip(f, TOKYO, cfg).budget_airline


def test_budget_airline_pays_extras_and_full_child_fare(family_cfg):
    cfg = family_cfg
    full = build_trip(_fare(airline="MH"), TOKYO, cfg)
    budget = build_trip(_fare(airline="D7"), TOKYO, cfg)
    # 2 adults + 2 children at 75%
    assert full.fare_part == 3500 and full.extras_part == 0
    # kids pay full fare on budget airlines, plus meals/seats for 4 and 2 shared bags
    assert budget.fare_part == 4000
    assert budget.extras_part == 4 * 180 + 2 * 300
    assert budget.family_total > full.family_total


def test_singapore_adds_getting_there(family_cfg):
    cfg = family_cfg
    kul = build_trip(_fare(), TOKYO, cfg)
    sin = build_trip(_fare(origin="SIN"), TOKYO, cfg)
    assert sin.family_total - kul.family_total == 4 * 150


def test_peak_overlap_costs_comfort(cfg):
    calm = build_trip(_fare(depart=date(2027, 5, 10), ret=date(2027, 5, 17)), TOKYO, cfg)
    gw = build_trip(_fare(depart=date(2027, 4, 28), ret=date(2027, 5, 5)), TOKYO, cfg)
    assert "Japan Golden Week" in gw.peaks and not calm.peaks
    assert gw.comfort < calm.comfort


def test_rank_tags_and_orders(family_cfg):
    cfg = family_cfg
    trips = [build_trip(_fare(price_per_adult=p, depart=date(2027, m, 5), ret=date(2027, m, 12)),
                        TOKYO, cfg) for p, m in [(900, 7), (1000, 11), (2500, 11)]]
    ranked = rank(trips, cfg["weights"])
    assert ranked[0].fare.price_per_adult == 1000          # comfortable beats cheap+sweltering
    assert "cheapest flights" in next(t for t in ranked if t.fare.price_per_adult == 900).tags


def test_plan_only_comfortable_months(cfg):
    assert cfg["search"]["max_transfers"] == 0          # direct only by default
    jobs = plan_searches(cfg, ["2027-01", "2027-04", "2027-08"], ["KUL"], ["TYO"])
    assert [j[2] for j in jobs] == ["2027-04"]


def test_upcoming_months_wraps_year():
    assert upcoming_months(3, date(2026, 11, 20)) == ["2026-12", "2027-01", "2027-02"]


def test_travelpayouts_parsing():
    class Resp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"success": True, "currency": "myr", "data": [{
                "origin": "KUL", "destination": "TYO", "origin_airport": "KUL",
                "destination_airport": "NRT", "price": 1234, "airline": "D7",
                "flight_number": "522", "departure_at": "2027-10-03T23:45:00+08:00",
                "return_at": "2027-10-11T08:30:00+09:00", "transfers": 0,
                "return_transfers": 0, "duration": 820, "link": "/search/KUL0310TYO11101"}]}

    backs = []

    class Session:
        def get(self, url, params, headers, timeout):
            assert params["origin"] == "KUL" and headers["X-Access-Token"] == "t"
            backs.append(params["return_at"])
            return Resp()

    fares = TravelpayoutsProvider("t", Session()).search("KUL", "TYO", "2027-10", 1)
    assert backs == ["2027-10", "2027-11"]       # trips late in October come back in November
    assert len(fares) == 1 and fares[0].nights == 8 and fares[0].price_per_adult == 1234
    assert fares[0].link.startswith("https://www.aviasales.com/")


def test_demo_scan_writes_report(tmp_path):
    out = tmp_path / "r.html"
    assert main(["scan", "--demo", "--months", "2027-04", "2027-10", "--out", str(out)]) == 0
    text = out.read_text()
    assert "DEMO DATA" in text and "Cheapest trips" in text and "days leave" in text


def test_demo_is_deterministic():
    a = DemoProvider().search("KUL", "SEL", "2027-10", 1)
    b = DemoProvider().search("KUL", "SEL", "2027-10", 1)
    assert [f.price_per_adult for f in a] == [f.price_per_adult for f in b]


# ------------------------------------------------------------- baseline
from datetime import datetime, timedelta, timezone  # noqa: E402

from flightscan.baseline import (Baseline, baseline_for, detect_promos, from_values,  # noqa: E402
                                 price_level, verdict)
from flightscan.watch import (find_deals, format_alert, format_digest, health_messages,  # noqa: E402
                              judge, load_history, new_promos, send, update_history)


def _hist(samples: dict) -> dict:
    h = load_history(Path("/nonexistent"))
    now = datetime.now(timezone.utc)
    for key, values in samples.items():
        h["routes"][key] = {"samples": [[(now - timedelta(hours=6 * (len(values) - i))).isoformat(), v]
                                        for i, v in enumerate(values)]}
    return h


NORMAL = [7000, 7100, 6900, 7050, 6950, 7200, 6800, 7000, 7100, 6900]


def test_baseline_percentiles():
    b = from_values(list(range(1, 101)), "history")
    assert b.median == 50.5 and round(b.p25) == 26 and round(b.p10) == 11 and b.low == 1


def test_baseline_source_order(cfg):
    key = "KUL-TYO-2027-10"
    assert baseline_for(_hist({}), cfg, "KUL", "TYO", "2027-10").source == "guess"
    h = _hist({})
    h["bootstrap"][key] = {"family_total": 6000}
    assert baseline_for(h, cfg, "KUL", "TYO", "2027-10").source == "fare cache"
    h2 = _hist({"KUL-TYO-2027-04": NORMAL * 3})
    b = baseline_for(h2, cfg, "KUL", "TYO", "2027-10")
    assert b.source == "route"
    # October is cheaper than April in season_price_factor -> scaled down
    assert b.median < 7000
    h3 = _hist({key: NORMAL})
    assert baseline_for(h3, cfg, "KUL", "TYO", "2027-10").source == "history"


def test_price_levels_need_both_rank_and_size_of_drop():
    b = from_values(NORMAL, "history")
    assert price_level(5000, b) == "promo"            # 28% under
    assert price_level(5900, b) == "promo"            # cheapest 10% and 16% under
    assert price_level(6250, b) == "cheap"            # 11% under
    assert price_level(6700, b) == "fair"             # below p25 but only 4% under: not cheap
    assert price_level(8000, b) == "pricey"


def test_verdict_needs_cheap_and_valuable(family_cfg):
    cfg = family_cfg
    rules = cfg["alerts"]
    b = from_values(NORMAL, "history")
    oct_trip = build_trip(_fare(price_per_adult=1400), TOKYO, cfg)          # RM 4,900
    assert verdict(oct_trip, b, rules, date(2027, 1, 1)).action == "BUY NOW"
    gw = build_trip(_fare(price_per_adult=1400, depart=date(2027, 4, 28),
                          ret=date(2027, 5, 5)), TOKYO, cfg)
    v = verdict(gw, b, rules, date(2027, 1, 1))
    assert v.action == "SKIP" and any("Golden Week" in r for r in v.reasons)
    stop = build_trip(_fare(price_per_adult=1400, transfers_out=1, transfers_back=1), TOKYO, cfg)
    assert verdict(stop, b, rules, date(2027, 1, 1)).action == "SKIP"     # direct only
    normal = build_trip(_fare(price_per_adult=2000), TOKYO, cfg)          # RM 7,000
    assert verdict(normal, b, rules, date(2027, 1, 1)).action == "WAIT"
    assert verdict(normal, b, rules, date(2027, 9, 1)).action == "BUY SOON"


def test_rough_guess_alone_never_says_plain_buy(family_cfg):
    cfg = family_cfg
    g = Baseline(7000, 7000 * 0.88, 7000 * 0.75, 7000 * 0.65, 0, "guess")
    cheap = build_trip(_fare(price_per_adult=1750), TOKYO, cfg)           # 12% under
    assert verdict(cheap, g, cfg["alerts"], date(2027, 1, 1)).action == "WAIT"


def _scan(cfg, per_adult, month=10, day=10):
    return [build_trip(_fare(price_per_adult=per_adult, depart=date(2027, month, day),
                             ret=date(2027, month, day + 8)), TOKYO, cfg)]


def test_no_alerts_at_normal_prices_then_buy_on_promo(cfg):
    cfg["alerts"]["budget_family_total"] = 9000     # this test's prices are big numbers
    h = _hist({})
    for v in NORMAL:
        trips = _scan(cfg, v / 3.5)
        judge(trips, h, cfg)
        assert find_deals(trips, h, cfg) == []
        update_history(trips, h, [])
    promo = _scan(cfg, 1450)                                              # RM 5,075
    judge(promo, h, cfg)
    deals = find_deals(promo, h, cfg)
    assert len(deals) == 1 and deals[0].verdict.action == "BUY NOW"
    update_history(promo, h, deals)
    again = _scan(cfg, 1440)                                              # barely cheaper
    judge(again, h, cfg)
    assert find_deals(again, h, cfg) == []                                # no spam
    other_dates = _scan(cfg, 1440, day=12)                                # same route+month
    judge(other_dates, h, cfg)
    assert find_deals(other_dates, h, cfg) == []
    lower = _scan(cfg, 1300)                                              # 10% lower again
    judge(lower, h, cfg)
    assert len(find_deals(lower, h, cfg)) == 1


def test_error_fare_alerts_even_over_budget(cfg):
    cfg["alerts"]["budget_family_total"] = 3000
    h = _hist({"KUL-TYO-2027-10": NORMAL})
    t = _scan(cfg, 1100)                                                  # RM 3,850: 45% under
    judge(t, h, cfg)
    deals = find_deals(t, h, cfg)
    assert deals and deals[0].error_fare
    assert "mistake fare" in format_alert(deals[0], cfg["party"], "x")


def test_promotion_detected_across_routes(cfg):
    keys = [f"KUL-{c}-2027-10" for c in ("TYO", "OSA", "SEL")]
    h = _hist({k: NORMAL for k in keys})
    dests = {d["code"]: d for d in cfg["destinations"]}
    trips = [build_trip(_fare(destination=c, price_per_adult=850, airline="D7",
                              extra={"airline_names": ["AirAsia X"]}), dests[c], cfg)
             for c in ("TYO", "OSA", "SEL")]
    bases = judge(trips, h, cfg)
    promos = new_promos(trips, h, bases, cfg)
    assert len(promos) == 1 and promos[0].airline == "AirAsia X" and len(promos[0].routes) == 3
    update_history(trips, h, [], promos)
    assert new_promos(trips, h, bases, cfg) == []                         # once per 3 days
    assert detect_promos(trips[:2], bases) == []                          # 2 routes is not a sale


def test_health_reported_once_and_recovery(cfg):
    h = _hist({})
    broken = {"requests": 10, "ok": 0, "empty": 0, "failed": 10, "last_error": "x", "broken": True}
    assert "stopped" in health_messages(h, broken)[0]
    assert health_messages(h, broken) == []
    fixed = {"requests": 10, "ok": 9, "empty": 1, "failed": 0, "last_error": "", "broken": False}
    assert "works again" in health_messages(h, fixed)[0]


def test_digest(cfg):
    h = _hist({"KUL-TYO-2027-10": NORMAL})
    trips = _scan(cfg, 1900)
    judge(trips, h, cfg)
    text = format_digest(trips, h, cfg)
    assert "Tokyo" in text and "WAIT" in text


def test_send_print_fallback_and_telegram(monkeypatch, capsys):
    for v in ("TELEGRAM_BOT_TOKEN", "FLIGHT_TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    assert send(["hello"]).startswith("printed")
    assert "hello" in capsys.readouterr().out
    calls = []

    class S:
        def post(self, url, json, timeout):
            calls.append((url, json))
            return type("R", (), {"ok": True})()

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("FLIGHT_TELEGRAM_CHAT_ID", "99")
    assert send(["hi"], S()) == "sent 1 to Telegram"
    assert calls[0][0].endswith("/botabc/sendMessage") and calls[0][1]["chat_id"] == "99"
    # a bot of its own wins over the auction tracker's bot
    monkeypatch.setenv("FLIGHT_TELEGRAM_BOT_TOKEN", "flight")
    send(["hi"], S())
    assert calls[1][0].endswith("/botflight/sendMessage")


# ------------------------------------------------------- Google Flights
from types import SimpleNamespace as NS  # noqa: E402

from flightscan.providers import GoogleFlightsProvider  # noqa: E402


class FlightsNotFound(Exception):
    pass


def _gf_result(price=6400, code="D7", names=("AirAsia X",), segs=1):
    seg = NS(duration=410)
    return NS(type=code, price=price, airlines=list(names), flights=[seg] * segs)


def test_google_samples_future_dates_in_month(family_cfg):
    cfg = family_cfg
    g = GoogleFlightsProvider(cfg, fetch=lambda p: ([], "u"), sleep=lambda s: None, slot=1)
    picks = g.sample_dates("KUL", "TYO", "2027-10")
    assert len(picks) == 2
    for dep, ret in picks:
        assert dep.month == 10 and 6 <= (ret - dep).days <= 11
    assert g.sample_dates("KUL", "TYO", "2027-10") == picks                 # stable within a slot
    other = GoogleFlightsProvider(cfg, fetch=None, sleep=lambda s: None, slot=2)
    assert any(other.sample_dates("KUL", "TYO", m) != g.sample_dates("KUL", "TYO", m)
               for m in ("2027-04", "2027-05", "2027-10", "2027-11"))     # rotates


def test_google_fares_are_family_priced_per_airport(family_cfg):
    cfg = family_cfg
    seen = []

    def fetch(p):
        seen.append(p)
        return [_gf_result()], "https://www.google.com/travel/flights/search?tfs=x"

    g = GoogleFlightsProvider(cfg, fetch=fetch, sleep=lambda s: None, slot=1)
    fares = g.price("KUL", "TYO", date(2027, 10, 8), date(2027, 10, 16), 0)
    assert [p["airport"] for p in seen] == ["NRT", "HND"]                  # both Tokyo airports
    assert seen[0]["adults"] == 2 and seen[0]["children"] == 2 and seen[0]["max_stops"] == 0
    f = fares[0]
    assert f.price_total == 6400 and f.transfers_out == 0 and f.source == "google"
    t = build_trip(f, TOKYO, cfg)
    assert t.budget_airline and t.fare_part == 6400
    assert g.health.ok == 2 and not g.health.broken


def test_google_empty_is_not_a_failure_and_blocks_back_off(cfg):
    calls, sleeps = [], []

    def empty(p):
        raise FlightsNotFound("none")

    g = GoogleFlightsProvider(cfg, fetch=empty, sleep=sleeps.append, slot=1)
    assert g.price("KUL", "SEL", date(2027, 10, 8), date(2027, 10, 16), 0) == []
    assert g.health.empty == 1 and g.health.failed == 0

    def blocked(p):
        calls.append(p)
        raise AttributeError("'NoneType' object has no attribute 'text'")

    g = GoogleFlightsProvider(cfg, fetch=blocked, sleep=sleeps.append, slot=1)
    for d in range(1, 15):
        g.price("KUL", "SEL", date(2027, 10, d), date(2027, 10, d + 7), 0)
    assert g.gave_up and len(calls) == 5                                   # stops hammering
    assert sleeps.count(30) == 2 and sum(sleeps) < 60 + 5 * 2              # short pause, no long waits
    assert g.health.broken


def test_save_and_reload_scan_runs_watch(tmp_path):
    fares = tmp_path / "fares.json"
    assert main(["scan", "--demo", "--months", "2027-10", "--save", str(fares), "--no-report"]) == 0
    hist = tmp_path / "h.json"
    assert main(["watch", "--from", str(fares), "--history", str(hist), "--digest",
                 "--out", str(tmp_path / "r.html")]) == 0
    assert hist.exists() and "Price baseline" in (tmp_path / "r.html").read_text()


def test_baseline_command_and_bootstrap(tmp_path, monkeypatch, capsys):
    class Resp:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"success": True, "data": {"2027-10": {
                "price": 1500, "airline": "D7", "transfers": 0,
                "departure_at": "2027-10-09T23:00:00+08:00", "return_at": "2027-10-17T08:00:00+09:00"}}}

    import requests
    monkeypatch.setattr(requests, "Session", lambda: type("S", (), {"get": lambda *a, **k: Resp()})())
    monkeypatch.setenv("TRAVELPAYOUTS_TOKEN", "t")
    hist = tmp_path / "h.json"
    assert main(["baseline", "--bootstrap", "--months", "2027-10", "--origins", "KUL",
                 "--cities", "TYO", "--history", str(hist)]) == 0
    out = capsys.readouterr().out
    assert "Seeded the baseline for 1" in out and "fare cache" in out


def test_travelpayouts_sends_the_market_of_the_origin():
    seen = []

    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"success": True, "data": []}

    class S:
        def get(self, url, params=None, headers=None, timeout=None):
            seen.append(params.get("market"))
            return R()
    tp = TravelpayoutsProvider("t", S(), markets={"KUL": "my", "SIN": "sg"})
    tp.search("KUL", "TYO", "2027-10", 0)
    tp.search("SIN", "TYO", "2027-10", 0)
    assert seen == ["my", "my", "sg", "sg"]


def test_two_one_way_tickets_when_cheaper_than_a_return(cfg):
    from flightscan.leave import trip_pairs
    (dep, ret), (dep2, ret2) = trip_pairs("2027-10", cfg)[:2]
    returns = [{"origin_airport": "SIN", "destination_airport": "KIX", "price": 600, "airline": "SQ",
                "departure_at": f"{dep}T09:00:00+08:00", "return_at": f"{ret}T10:00:00+09:00",
                "transfers": 0, "return_transfers": 0, "duration": 800, "link": "/r"},
               {"origin_airport": "SIN", "destination_airport": "KIX", "price": 400, "airline": "SQ",
                "departure_at": f"{dep2}T09:00:00+08:00", "return_at": f"{ret2}T10:00:00+09:00",
                "transfers": 0, "return_transfers": 0, "duration": 800, "link": "/r2"}]
    out = [{"price": 200, "airline": "TR", "departure_at": f"{d}T01:00:00+08:00", "transfers": 0,
            "duration": 400, "link": "/o"} for d in (dep, dep2)]
    out.append({"price": 150, "airline": "D7", "departure_at": f"{dep}T02:00:00+08:00", "transfers": 1,
                "duration": 600, "link": "/stop"})                         # one stop: not direct
    back = [{"price": 250, "airline": "AK", "departure_at": f"{r}T11:00:00+09:00", "transfers": 0,
             "duration": 400, "link": "/b"} for r in (ret, ret2)]
    calls = []

    class Resp:
        status_code = 200
        def __init__(self, data): self.data = data
        def raise_for_status(self): pass
        def json(self): return {"success": True, "data": self.data}

    class Session:
        def get(self, url, params, headers, timeout):
            calls.append((params["origin"], params["one_way"], params["departure_at"]))
            if params["one_way"] == "false":
                return Resp(returns if params["return_at"] == "2027-10" else [])
            return Resp(out if params["origin"] == "SIN" else back)

    fares = TravelpayoutsProvider("t", Session(), cfg=cfg).search("SIN", "OSA", "2027-10", 0)
    pairs = [f for f in fares if f.extra.get("two_tickets")]
    # S$200 + S$250 beats the S$600 return, but not the S$400 one on the other dates
    assert [(f.depart, f.ret, f.price_per_adult, f.airline) for f in pairs] == [(dep, ret, 450, "TR+AK")]
    assert pairs[0].transfers_out == 0 and pairs[0].extra["return_link"].endswith("/b")
    one_ways = [c for c in calls if c[1] == "true"]
    assert len(one_ways) == len(set(one_ways))               # each one-way month asked once

    no_pairs = TravelpayoutsProvider("t", Session()).search("SIN", "OSA", "2027-10", 0)
    assert not any(f.extra.get("two_tickets") for f in no_pairs)   # without the leave rules: off
