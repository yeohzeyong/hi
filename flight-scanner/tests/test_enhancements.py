"""Taiwan, travel windows, whole-trip cost, Google price insights, Telegram."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from flightscan import insights
from flightscan.__main__ import load_config, plan_searches
from flightscan.baseline import Baseline, verdict
from flightscan.climate import comfort, comfortable_months
from flightscan.providers import DemoProvider, Fare, candidate_departures, fit_return
from flightscan.scoring import (build_trip, convenience_score, diverse, in_windows, rank,
                                travel_windows)
from flightscan.watch import Msg, format_alert, format_digest, send, send_document

CFG = Path(__file__).resolve().parent.parent / "config.yaml"
RULES = {"min_comfort_buy": 80, "max_stops_buy": 0, "min_convenience_buy": 50}


@pytest.fixture
def cfg():
    return load_config(CFG)


def _fare(**kw):
    base = dict(origin="KUL", destination="TPE", depart=date(2027, 12, 6),
                ret=date(2027, 12, 14), price_per_adult=1000, airline="MH",
                transfers_out=0, transfers_back=0)
    base.update(kw)
    return Fare(**base)


def _base(median, p25, p10, source):
    return Baseline(median=median, p25=p25, p10=p10, low=p10 * 0.95, samples=30, source=source)


def _dest(cfg, code):
    return next(d for d in cfg["destinations"] if d["code"] == code)


def _school(cfg, cal="MY-B"):
    cfg["travel"] = {"only_school_holidays": cal, "extra_windows": []}
    return cfg


# ------------------------------------------------------------------ Taiwan

def test_taiwan_is_a_cool_season_destination():
    assert comfortable_months("taipei") == [1, 2, 3, 11, 12]
    assert 12 in comfortable_months("kaohsiung")
    for m in (6, 7, 8):                       # plum rain, heat, typhoons
        assert m not in comfortable_months("taipei")
    assert comfort("taipei", 6).score < 60


def test_taiwan_is_in_the_config(cfg):
    codes = {d["code"] for d in cfg["destinations"]}
    assert {"TPE", "KHH"} <= codes
    assert cfg["ground_costs"]["TPE"]["hotel_per_night"] < cfg["ground_costs"]["TYO"]["hotel_per_night"]


# ------------------------------------------------------------- travel windows

def test_no_windows_means_any_date(cfg):
    assert travel_windows(cfg) == []
    assert in_windows(date(2027, 1, 3), date(2027, 1, 9), [])


def test_school_windows_limit_months_and_dates(cfg):
    _school(cfg)
    wins = travel_windows(cfg)
    assert wins and all(s <= e for s, e, _ in wins)
    months = [f"2027-{m:02d}" for m in range(1, 13)]
    jobs = plan_searches(cfg, months, ["KUL"], None)
    assert jobs
    assert {m for _, _, m in jobs} <= {"2027-03", "2027-05", "2027-06", "2027-08", "2027-09", "2027-12"}
    assert in_windows(date(2027, 12, 6), date(2027, 12, 14), wins)
    assert not in_windows(date(2027, 11, 10), date(2027, 11, 18), wins)


def test_departures_leave_room_to_return_inside_the_window(cfg):
    wins = travel_windows(_school(cfg))
    days = candidate_departures("2027-12", (6, 11), wins, today=date(2027, 1, 1))
    assert days and min(days) >= date(2027, 12, 4) and max(days) <= date(2027, 12, 25)
    ret = fit_return(date(2027, 12, 22), 11, (6, 11), wins)
    assert ret == date(2027, 12, 31)           # cut short to fit the holiday
    assert fit_return(date(2027, 12, 28), 8, (6, 11), wins) is None
    assert fit_return(date(2027, 11, 1), 8, (6, 11), wins) is None


def test_demo_respects_windows(cfg):
    wins = travel_windows(_school(cfg))
    fares = DemoProvider(slot=1, windows=wins).search("KUL", "TPE", "2027-12", 0)
    assert fares and all(in_windows(f.depart, f.ret, wins) for f in fares)


def test_school_crowds_are_not_held_against_school_travellers(cfg):
    f = _fare(destination="TYO", depart=date(2027, 12, 6), ret=date(2027, 12, 14))
    free = build_trip(f, _dest(cfg, "TYO"), cfg)
    assert any("school" in p for p in free.peaks)
    bound = build_trip(f, _dest(cfg, "TYO"), _school(cfg))
    assert not any("school" in p for p in bound.peaks)
    assert bound.comfort > free.comfort
    assert any("school holidays" in n for n in bound.notes)


def test_small_busy_period_does_not_block_a_buy(cfg):
    rules = dict(RULES, max_peak_penalty_buy=14)
    t = build_trip(_fare(depart=date(2027, 4, 1), ret=date(2027, 4, 4)), _dest(cfg, "TPE"), cfg)
    t.comfort, t.peak_penalty = 90, 8
    b = _base(t.family_total * 1.3, t.family_total * 1.1, t.family_total * 0.95, "history")
    assert verdict(t, b, rules, today=date(2027, 1, 1)).action == "BUY"
    t.peak_penalty = 20
    assert verdict(t, b, rules, today=date(2027, 1, 1)).action == "SKIP"


# --------------------------------------------------------- whole-trip cost

def test_ground_costs_and_per_day(cfg):
    cfg["estimate_ground_costs"] = True
    t = build_trip(_fare(), _dest(cfg, "TPE"), cfg)
    assert t.hotel_part > 0 and t.daily_part > 0
    assert t.trip_total == t.family_total + t.hotel_part + t.daily_part
    assert t.per_day == pytest.approx(t.trip_total / 9)
    tokyo = build_trip(_fare(destination="TYO"), _dest(cfg, "TYO"), cfg)
    assert tokyo.hotel_part > t.hotel_part     # Tokyo costs more on the ground


def test_cheap_flight_to_dear_city_loses_to_cheap_city(family_cfg):
    cfg = family_cfg
    cfg["estimate_ground_costs"] = True
    a = build_trip(_fare(destination="TYO", price_per_adult=950), _dest(cfg, "TYO"), cfg)
    b = build_trip(_fare(destination="TPE", price_per_adult=1000), _dest(cfg, "TPE"), cfg)
    a.comfort = b.comfort = 90
    ranked = rank([a, b], cfg["weights"])
    assert ranked[0] is b
    assert "cheapest flights" in a.tags and "best value" in b.tags


def test_red_eye_costs_convenience():
    day, _ = convenience_score(_fare(extra={"depart_hour": 9}))
    night, notes = convenience_score(_fare(extra={"depart_hour": 1, "depart_minute": 5}))
    assert day - night == 15 and notes == ["red-eye: leaves 01:05"]


def test_diverse_caps_trips_per_city(cfg):
    trips = [build_trip(_fare(price_per_adult=900 + i), _dest(cfg, "KHH"), cfg) for i in range(5)]
    trips.append(build_trip(_fare(), _dest(cfg, "TPE"), cfg))
    out = diverse(trips, per_city=2)
    assert [t.city for t in out] == ["Kaohsiung", "Kaohsiung", "Taipei"]


# ----------------------------------------------------- Google price insights

class FakeResp:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.ok = data, status, status < 400

    def json(self):
        return self.data

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


class FakeSession:
    def __init__(self, data, status=200):
        self.data, self.status, self.calls = data, status, []

    def get(self, url, params=None, timeout=None):
        self.calls.append(params)
        return FakeResp(self.data, self.status)


INSIGHT = {"price_insights": {"lowest_price": 4100, "price_level": "Low",
                              "typical_price_range": [4500, 6000]}}


def test_lookup_asks_for_the_exact_family_search(family_cfg):
    cfg = family_cfg
    t = build_trip(_fare(destination="TYO"), _dest(cfg, "TYO"), cfg)
    s = FakeSession(INSIGHT)
    ins = insights.lookup(t, cfg, "k", s)
    p = s.calls[0]
    assert p["engine"] == "google_flights" and p["arrival_id"] == "NRT,HND"
    assert p["stops"] == 1 and p["adults"] == 2 and p["children"] == 2 and p["currency"] == "SGD"
    assert ins["level"] == "low" and ins["typical_low"] == 4500 and ins["typical_high"] == 6000


def test_lookup_bad_key_and_empty_answer(cfg):
    t = build_trip(_fare(), _dest(cfg, "TPE"), cfg)
    with pytest.raises(RuntimeError):
        insights.lookup(t, cfg, "k", FakeSession({}, 401))
    assert insights.lookup(t, cfg, "k", FakeSession({"best_flights": []})) is None


def test_refresh_keeps_to_the_daily_quota_and_reuses_answers(cfg):
    cfg["google_insights"] = {"max_per_day": 2, "refresh_days": 7}
    trips = [build_trip(_fare(depart=date(2027, m, 6), ret=date(2027, m, 14)), _dest(cfg, "TPE"), cfg)
             for m in (1, 2, 3, 11)]
    hist, s = {}, FakeSession(INSIGHT)
    assert insights.refresh(trips, hist, cfg, s, key="k") == 2
    assert insights.refresh(trips, hist, cfg, s, key="k") == 0      # quota used up today
    assert len(s.calls) == 2 and len(hist["insights"]) == 2


def test_refresh_without_key_does_nothing(cfg, monkeypatch):
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    s = FakeSession(INSIGHT)
    assert insights.refresh([build_trip(_fare(), _dest(cfg, "TPE"), cfg)], {}, cfg, s) == 0
    assert not s.calls


def test_stale_answers_are_refreshed():
    old = (datetime.now(timezone.utc) - timedelta(days=9)).isoformat(timespec="minutes")
    hist = {"insights": {"k": {"level": "low", "at": old}}}
    assert insights.fresh(hist, "k", 7) is None
    assert insights.fresh(hist, "k", 10)


def test_compare_uses_our_family_fare(cfg):
    t = build_trip(_fare(price_total=4000.0, price_per_adult=0.0), _dest(cfg, "TPE"), cfg)
    assert insights.compare(t, {"typical_low": 4500, "typical_high": 6000}) == "low"
    assert insights.compare(t, {"typical_low": 3000, "typical_high": 4500}) == "typical"
    assert insights.compare(t, {"typical_low": 2000, "typical_high": 3000}) == "high"
    assert insights.compare(t, {"level": "high"}) == "high"
    assert insights.compare(t, None) is None


def test_google_low_buys_and_high_vetoes(cfg):
    t = build_trip(_fare(), _dest(cfg, "TPE"), cfg)
    t.comfort = 90
    today = date(2027, 1, 1)
    guess = _base(t.family_total * 1.05, t.family_total * 0.95, t.family_total * 0.85, "guess")
    assert verdict(t, guess, RULES, today).action == "WAIT"
    ins = {"typical_low": 9000, "typical_high": 12000}
    v = verdict(t, guess, RULES, today, google="low", insight=ins)
    assert v.action == "BUY" and any(r.startswith("Google: low") for r in v.reasons)
    assert verdict(t, None, RULES, today, google="low").action == "BUY"
    cheap = _base(t.family_total * 1.3, t.family_total * 1.1, t.family_total * 0.95, "history")
    assert verdict(t, cheap, RULES, today).action == "BUY"
    assert verdict(t, cheap, RULES, today, google="high").action == "WAIT"


# --------------------------------------------------------------- Telegram

class Post:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, data=None, files=None, timeout=None):
        self.calls.append((url, json, data, files))
        return FakeResp({})


def _tg(monkeypatch):
    for v in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("FLIGHT_TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("FLIGHT_TELEGRAM_CHAT_ID", "1")


def test_messages_carry_link_buttons(monkeypatch):
    _tg(monkeypatch)
    s = Post()
    send(["plain", Msg("deal", [("Open", "https://www.google.com/travel/flights?q=x")])], s)
    assert "reply_markup" not in s.calls[0][1]
    kb = s.calls[1][1]["reply_markup"]["inline_keyboard"]
    assert kb == [[{"text": "Open", "url": "https://www.google.com/travel/flights?q=x"}]]


def test_report_is_attached(monkeypatch, tmp_path):
    _tg(monkeypatch)
    f = tmp_path / "r.html"
    f.write_text("<html></html>")
    s = Post()
    assert send_document(f, "Full report", s) == "report sent"
    url, _, data, files = s.calls[0]
    assert url.endswith("/bott/sendDocument") and data["chat_id"] == "1"
    assert files["document"][0] == "flight-report.html"


def test_send_document_without_telegram(monkeypatch, tmp_path):
    for v in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "FLIGHT_TELEGRAM_BOT_TOKEN",
              "FLIGHT_TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(v, raising=False)
    assert "not set up" in send_document(tmp_path / "missing.html", "x", Post())


def test_alert_and_digest_show_the_whole_trip(cfg):
    cfg["estimate_ground_costs"] = True
    from flightscan.watch import Deal
    t = build_trip(_fare(extra={"depart_hour": 1}), _dest(cfg, "TPE"), cfg)
    t.comfort = 90
    b = _base(t.family_total * 1.3, t.family_total * 1.1, t.family_total * 0.95, "history")
    v = verdict(t, b, RULES, date(2027, 1, 1))
    t.verdict = v
    text = format_alert(Deal(t, v), cfg["party"], "https://example.test", cfg.get("alerts"))
    assert "Whole trip" in text and "/day" in text and "red-eye" in text
    digest = format_digest([t], {"routes": {}}, cfg)
    assert "Taipei" in digest and "Track prices" in digest


# ------------------------------------------------------ run limits (speed)

def _google(cfg, fetch, clock=None, **g):
    from flightscan.providers import GoogleFlightsProvider
    cfg["google"].update(g)
    kw = {"clock": clock} if clock else {}
    return GoogleFlightsProvider(cfg, fetch=fetch, sleep=lambda s: None, slot=1, **kw)


def test_request_cap_stops_the_run(cfg):
    calls = []
    g = _google(cfg, lambda p: calls.append(p) or ([], "u"), max_requests_per_run=5)
    for m in ("2027-10", "2027-11"):
        for dest in ("TYO", "OSA", "SEL"):
            g.search("KUL", dest, m, 0)
    assert len(calls) == 5 and g.out_of_budget and not g.health.broken
    assert calls[0]["timeout"] == 25


def test_time_budget_stops_the_run(cfg):
    t = [0.0]

    def fetch(p):
        t[0] += 120          # every request takes 2 minutes
        return [], "u"
    g = _google(cfg, fetch, clock=lambda: t[0], time_budget_minutes=5, max_requests_per_run=99)
    for dest in ("TYO", "OSA", "SEL", "PUS", "CJU"):
        g.search("KUL", dest, "2027-10", 0)
    assert g.health.requests == 3 and g.out_of_budget
    assert g.health.to_dict()["seconds"] == 360


def test_backoff_never_sleeps_past_the_budget(cfg):
    t, slept = [0.0], []

    def fetch(p):
        t[0] += 1
        raise RuntimeError("blocked")

    def sleep(s):
        slept.append(s)
        t[0] += s
    from flightscan.providers import GoogleFlightsProvider
    cfg["google"].update(time_budget_minutes=0.5, max_requests_per_run=99)
    g = GoogleFlightsProvider(cfg, fetch=fetch, sleep=sleep, slot=1, clock=lambda: t[0])
    for dest in ("TYO", "OSA", "SEL", "PUS", "CJU", "SPK"):
        g.search("KUL", dest, "2027-10", 0)
    assert t[0] <= 30 and g.out_of_budget and not slept


def test_default_fetch_passes_timeout(monkeypatch):
    pytest.importorskip("fast_flights")
    import primp
    from flightscan.providers import _default_fetch
    seen = {}

    class FakeClient:
        def __init__(self, **kw):
            seen.update(kw)

        def get(self, url, params=None):
            seen["url"] = url

            class R:
                status_code = 429
                text = ""
            return R()
    monkeypatch.setattr(primp, "Client", FakeClient)
    with pytest.raises(RuntimeError, match="429"):
        _default_fetch({"origin": "KUL", "airport": "TPE", "depart": "2027-12-06",
                        "ret": "2027-12-14", "adults": 2, "children": 2, "infants": 0,
                        "max_stops": 0, "hours": {}, "timeout": 7})
    assert seen["timeout"] == 7 and seen["url"].startswith("https://www.google.com/travel/flights")


# ------------------------------------------------------- search planner

def _planner(cfg, **g):
    from flightscan.providers import GoogleFlightsProvider
    cfg["google"].update(g)
    return GoogleFlightsProvider(cfg, fetch=lambda p: ([], "u"), sleep=lambda s: None, slot=1)


NOW = datetime(2026, 12, 12, 2, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 12)


def _jobs(cfg):
    from flightscan.__main__ import upcoming_months
    return plan_searches(cfg, upcoming_months(12, TODAY), ["KUL", "SIN"], None)


def test_plan_keeps_to_the_budget_and_spreads_over_cities(cfg):
    from flightscan.planner import plan_google
    g = _planner(cfg, max_requests_per_run=60)
    plan = plan_google(_jobs(cfg), {}, cfg, g, today=TODAY, now=NOW)
    cost = sum(2 if code == "TYO" else 1 for _, code, *_ in plan)
    assert 55 <= cost <= 60
    assert len({code for _, code, *_ in plan}) >= 7
    assert all(why == "explore" for *_, why in plan)
    months = sorted({f"{d:%Y-%m}" for _, _, d, _, _ in plan})
    assert months[0] == "2027-01"          # nearest comfortable months first


def test_plan_rechecks_best_dates_first(cfg):
    from flightscan.planner import plan_google
    hist = {"routes": {"KUL-TPE-2027-01": {"samples": [["x", 6000]] * 5}},
            "best_dates": {"KUL-TPE-2027-01": [{"depart": "2027-01-15", "ret": "2027-01-22",
                                                "total": 4500, "airline": "D7", "at": "x"}],
                           "KUL-TYO-2026-11": [{"depart": "2026-11-01", "ret": "2026-11-08",
                                                "total": 1, "airline": "D7", "at": "x"}]}}
    plan = plan_google(_jobs(cfg), hist, cfg, _planner(cfg), today=TODAY, now=NOW)
    assert plan[0] == ("KUL", "TPE", date(2027, 1, 15), date(2027, 1, 22), "recheck")
    assert sum(1 for p in plan if p[4] == "recheck") == 1      # the past one is ignored


def test_recently_checked_and_dead_routes_wait(cfg):
    from flightscan.planner import plan_google
    jobs = _jobs(cfg)
    fresh = (NOW - timedelta(hours=6)).isoformat()
    old = (NOW - timedelta(days=2)).isoformat()
    keys = [f"{o}-{d['code']}-{m}" for o, d, m in jobs]
    checked = {k: {"at": fresh, "empty_streak": 0} for k in keys}
    checked["SIN-KHH-2027-01"] = {"at": old, "empty_streak": 0}
    checked["KUL-KHH-2027-01"] = {"at": old, "empty_streak": 5}          # no direct flights lately
    plan = plan_google(jobs, {"checked": checked}, cfg, _planner(cfg, max_requests_per_run=1),
                       today=TODAY, now=NOW)
    assert [(o, c) for o, c, *_ in plan] == [("SIN", "KHH")]


def test_remember_tracks_checks_and_best_dates(cfg):
    from flightscan.planner import remember
    hist = {"checked": {"KUL-FUK-2027-04": {"at": "x", "empty_streak": 2}}}
    t1 = build_trip(_fare(depart=date(2027, 12, 6), ret=date(2027, 12, 14), price_per_adult=1000),
                    _dest(cfg, "TPE"), cfg)
    t2 = build_trip(_fare(depart=date(2027, 12, 8), ret=date(2027, 12, 15), price_per_adult=900),
                    _dest(cfg, "TPE"), cfg)
    remember(hist, [t1, t2], {"KUL-TPE-2027-12": 2, "KUL-FUK-2027-04": 0})
    assert hist["checked"]["KUL-FUK-2027-04"]["empty_streak"] == 3
    assert hist["checked"]["KUL-TPE-2027-12"]["empty_streak"] == 0
    best = hist["best_dates"]["KUL-TPE-2027-12"]
    assert [b["depart"] for b in best] == ["2027-12-08", "2027-12-06"]
    t1b = build_trip(_fare(depart=date(2027, 12, 6), ret=date(2027, 12, 14), price_per_adult=500),
                     _dest(cfg, "TPE"), cfg)
    remember(hist, [t1b], {"KUL-TPE-2027-12": 1})               # price dropped on that date
    assert hist["best_dates"]["KUL-TPE-2027-12"][0]["depart"] == "2027-12-06"


def test_scan_follows_the_plan_and_reports_checks(cfg, tmp_path, monkeypatch):
    import flightscan.__main__ as m
    from flightscan.providers import GoogleFlightsProvider
    calls = []

    class G(GoogleFlightsProvider):
        def __init__(self, cfg, **kw):
            super().__init__(cfg, fetch=lambda p: calls.append(p) or ([], "u"),
                             sleep=lambda s: None, slot=1, **kw)
    monkeypatch.setattr(m, "GoogleFlightsProvider", G)
    monkeypatch.setattr(m, "_google_available", lambda: True)
    monkeypatch.delenv("TRAVELPAYOUTS_TOKEN", raising=False)
    out = tmp_path / "f.json"
    assert m.main(["scan", "--source", "google", "--save", str(out), "--no-report",
                   "--history", str(tmp_path / "h.json")]) == 0
    import json
    d = json.loads(out.read_text())
    assert 0 < len(calls) <= cfg["google"]["max_requests_per_run"]
    assert d["checked"] and all(v == 0 for v in d["checked"].values())


# ------------------------------------------------- Google blocking the runner

def test_bot_check_stops_the_run_and_is_reported(cfg):
    from flightscan.providers import GoogleBlocked, GoogleFlightsProvider
    from flightscan.watch import health_messages
    calls = []

    def fetch(p):
        calls.append(p)
        raise GoogleBlocked("Google showed its bot check ('Verifying...') instead of results")
    g = GoogleFlightsProvider(cfg, fetch=fetch, sleep=lambda s: None, slot=1)
    for dest in ("TYO", "OSA", "SEL", "PUS", "CJU", "TPE"):
        g.search("KUL", dest, "2027-10", 0)
    assert len(calls) == 3 and g.gave_up and g.health.broken
    msg = health_messages({"health": {}}, g.health.to_dict())[0]
    assert "not serving" in msg and "TRAVELPAYOUTS_TOKEN" in msg


def test_mostly_no_flights_counts_as_broken():
    from flightscan.providers import Health
    h = Health()
    h.requests, h.ok, h.empty, h.failed = 60, 1, 43, 16      # the real run on GitHub
    assert h.broken
    h.ok, h.empty, h.failed = 30, 28, 2
    assert not h.broken


def test_verifying_page_raises_blocked(monkeypatch):
    pytest.importorskip("fast_flights")
    import primp
    from flightscan.providers import GoogleBlocked, _default_fetch

    class FakeClient:
        def __init__(self, **kw):
            pass

        def get(self, url, params=None):
            class R:
                status_code = 200
                text = "<html><head><title>Verifying...</title></head></html>"
            return R()
    monkeypatch.setattr(primp, "Client", FakeClient)
    with pytest.raises(GoogleBlocked):
        _default_fetch({"origin": "KUL", "airport": "TPE", "depart": "2027-12-06",
                        "ret": "2027-12-14", "adults": 2, "children": 2, "infants": 0,
                        "max_stops": 0, "hours": {}, "timeout": 7})


def test_blocked_run_does_not_mark_routes_empty(cfg, tmp_path, monkeypatch):
    import json
    import flightscan.__main__ as m
    from flightscan.providers import GoogleFlightsProvider

    class G(GoogleFlightsProvider):
        def __init__(self, cfg, **kw):
            def fetch(p):
                raise type("FlightsNotFound", (Exception,), {})("no flights found; received error")
            super().__init__(cfg, fetch=fetch, sleep=lambda s: None, slot=1, **kw)
    monkeypatch.setattr(m, "GoogleFlightsProvider", G)
    monkeypatch.setattr(m, "_google_available", lambda: True)
    monkeypatch.delenv("TRAVELPAYOUTS_TOKEN", raising=False)
    out = tmp_path / "f.json"
    m.main(["scan", "--source", "google", "--save", str(out), "--no-report",
            "--history", str(tmp_path / "h.json")])
    d = json.loads(out.read_text())
    assert d["health"]["broken"] and d["checked"] == {}


# --------------------------------------------------------- cheaper searches

def test_searches_skip_big_busy_periods_and_prefer_midweek(cfg):
    from flightscan.providers import GoogleFlightsProvider
    cfg["google"]["dates_per_route_month"] = 8
    g = GoogleFlightsProvider(cfg, fetch=lambda p: ([], "u"), sleep=lambda s: None, slot=3)
    pairs = g.sample_dates("KUL", "TYO", "2027-10")
    assert pairs and all(dep > date(2027, 10, 7) for dep, _ in pairs)     # not in Golden Week
    jan = g.sample_dates("KUL", "TPE", "2027-01")
    assert all(dep > date(2027, 1, 3) - timedelta(days=6) for dep, _ in jan)
    assert all(not (dep <= date(2027, 1, 3) and dep + timedelta(days=6) >= date(2026, 12, 27))
               for dep, _ in jan)
    assert sum(dep.weekday() in (1, 2) for dep, _ in pairs) >= len(pairs) // 2


def test_family_shares_checked_bags(family_cfg):
    cfg = family_cfg
    t = build_trip(_fare(airline="D7"), _dest(cfg, "TPE"), cfg)
    assert t.extras_part == 4 * (80 + 100) + 2 * 300


# ------------------------------------------------------ leave and weekends

def test_leave_rules(cfg):
    from flightscan import leave
    hol = leave.holidays(cfg)
    # Sat 20 Mar -> Tue 30 Mar 2027: 11 days, both weekends, Good Friday (26th) saves a day
    d = leave.describe(date(2027, 3, 20), date(2027, 3, 30), cfg, hol)
    assert d == {"days": 11, "leave": 6, "weekends": 2, "holidays": ["Good Friday"], "busy": []}
    assert leave.fits(date(2027, 3, 20), date(2027, 3, 30), cfg, hol)
    assert leave.fits(date(2027, 3, 20), date(2027, 3, 31), cfg, hol)        # holiday buys a day
    assert leave.describe(date(2027, 4, 24), date(2027, 5, 4), cfg, hol)["holidays"] == []  # Labour Day is a Sat
    assert not leave.fits(date(2027, 3, 1), date(2027, 3, 5), cfg, hol)      # too short
    assert not leave.fits(date(2027, 4, 5), date(2027, 4, 20), cfg, hol)     # too much leave


def test_trip_pairs_fit_and_include_both_weekend_shapes(cfg):
    from flightscan import leave
    pairs = leave.trip_pairs("2027-04", cfg, today=date(2027, 1, 1))
    assert pairs and all(leave.fits(a, b, cfg) for a, b in pairs)
    assert (date(2027, 4, 3), date(2027, 4, 13)) in pairs         # Sat -> Tue, both weekends
    assert (date(2027, 4, 8), date(2027, 4, 18)) in pairs         # Thu -> Sun, both weekends
    assert all(a.month == 4 for a, _ in pairs)


def test_price_ranking_prefers_weekends_and_holidays_when_close(cfg):
    a = build_trip(_fare(depart=date(2027, 1, 18), ret=date(2027, 1, 26), price_per_adult=600),
                   _dest(cfg, "TPE"), cfg)                     # Mon -> Tue, 1 weekend
    b = build_trip(_fare(depart=date(2027, 1, 16), ret=date(2027, 1, 26), price_per_adult=630),
                   _dest(cfg, "TPE"), cfg)                     # both weekends
    c = build_trip(_fare(depart=date(2027, 1, 9), ret=date(2027, 1, 19), price_per_adult=700),
                   _dest(cfg, "TPE"), cfg)                     # both weekends but RM 100 more
    for t in (a, b, c):
        t.comfort = 90
    cfg["weights"]["prefer_within"] = 50
    ranked = rank([c, a, b], cfg["weights"])
    assert [t.family_total for t in ranked] == [630, 600, 700]
    assert "cheapest" in a.tags and "cheapest" not in b.tags


def test_bad_weather_sinks_even_if_cheapest(cfg):
    a = build_trip(_fare(price_per_adult=400), _dest(cfg, "TPE"), cfg)
    b = build_trip(_fare(price_per_adult=900), _dest(cfg, "TPE"), cfg)
    a.comfort, b.comfort = 60, 90
    assert rank([a, b], cfg["weights"])[0] is b


def test_per_person_alert(cfg):
    from flightscan.watch import Deal
    t = build_trip(_fare(depart=date(2027, 3, 20), ret=date(2027, 3, 30), price_per_adult=630,
                         airline="D7"), _dest(cfg, "TPE"), cfg)
    t.comfort = 90
    assert t.family_total == 630 and t.extras_part == 0        # ticket only, one adult
    b = _base(900, 800, 700, "history")
    v = verdict(t, b, RULES, date(2027, 1, 1))
    text = format_alert(Deal(t, v), cfg["party"], "https://example.test", cfg.get("alerts"))
    assert "S$630 per person, return, direct" in text
    assert "6 days of leave, both weekends, 🎉 Good Friday" in text
    assert "family" not in text.lower()


def test_scan_keeps_only_trips_that_fit_leave(cfg):
    from flightscan.__main__ import to_trips
    ok = _fare(depart=date(2027, 1, 16), ret=date(2027, 1, 26))
    short = _fare(depart=date(2027, 1, 16), ret=date(2027, 1, 20))
    long_ = _fare(depart=date(2027, 1, 4), ret=date(2027, 1, 22))
    trips = to_trips([ok, short, long_], cfg)
    assert [(t.fare.depart, t.fare.ret) for t in trips] == [(ok.depart, ok.ret)]


# --------------------------------------------- patient mode and mistake fares

def _month_of_fares(cfg, low=None):
    from flightscan.__main__ import to_trips
    fares = []
    for i, day in enumerate(range(1, 20)):
        dep = date(2027, 3, day)
        for ret in (dep + timedelta(days=d) for d in range(8, 13)):
            fares.append(_fare(depart=dep, ret=ret, price_per_adult=1000 + 7 * i))
    if low:
        fares.append(_fare(depart=date(2027, 3, 20), ret=date(2027, 3, 30), price_per_adult=low))
    return to_trips(fares, cfg)


def _watch(cfg, trips, hist=None):
    from flightscan.watch import find_deals, judge
    hist = hist or {k: {} for k in ("routes", "alerted", "alerted_routes", "promos", "insights")}
    for t in trips:
        t.comfort = 90
    judge(trips, hist, cfg)
    return find_deals(trips, hist, cfg)


def test_mistake_fare_caught_on_the_first_scan(cfg):
    deals = _watch(cfg, _month_of_fares(cfg, low=450))       # others ~RM 1,000-1,130
    assert len(deals) == 1 and deals[0].error_fare and deals[0].trip.family_total == 450


def test_patient_mode_ignores_merely_cheap_prices(cfg):
    assert cfg["alerts"]["only_best"]
    assert _watch(cfg, _month_of_fares(cfg, low=850)) == []    # cheap, not a mistake
    # same scan against real history where RM 850 is a promotion-level price
    hist = {k: {} for k in ("routes", "alerted", "alerted_routes", "promos", "insights")}
    hist["routes"]["KUL-TPE-2027-03"] = {"samples": [["x", p] for p in
                                                      (1300, 1250, 1350, 1280, 1320, 1290, 1310, 1270)]}
    deals = _watch(cfg, _month_of_fares(cfg, low=850), hist)
    assert deals and deals[0].verdict.action == "BUY NOW" and not deals[0].error_fare


def test_mistake_alert_says_how_to_book_safely(cfg):
    from flightscan.watch import format_alert
    d = _watch(cfg, _month_of_fares(cfg, low=450))[0]
    text = format_alert(d, cfg["party"], "https://example.test", cfg["alerts"])
    assert "act within hours" in text and "credit card" in text


def test_one_bot_check_in_a_mostly_answered_run_is_not_broken():
    from flightscan.providers import Health
    h = Health()
    h.requests, h.ok, h.empty, h.failed, h.blocked = 22, 11, 6, 5, True
    assert not h.broken
    h.ok, h.empty = 2, 15
    assert h.broken


def test_google_trouble_is_quiet_when_the_fare_cache_works():
    from flightscan.watch import health_messages
    hist = {"health": {}}
    bad = {"requests": 22, "ok": 0, "empty": 0, "failed": 22, "last_error": "x", "broken": True}
    assert health_messages(hist, bad, quiet=True) == []
    assert hist["health"]["google"]["broken"]          # still recorded


def test_to_trips_counts_why_fares_were_dropped():
    from datetime import date
    from flightscan.__main__ import load_config, to_trips
    from flightscan.providers import Fare
    from tests.conftest import CFG
    cfg = load_config(CFG)
    mk = lambda d, r, t=0: Fare("KUL", "TPE", d, r, 600, "D7", t, t)
    stats = {}
    trips = to_trips([mk(date(2027, 3, 20), date(2027, 3, 30)),       # fits
                      mk(date(2027, 3, 20), date(2027, 3, 24)),       # too short
                      mk(date(2027, 3, 20), date(2027, 3, 30), 1)],   # one stop
                     cfg, stats)
    assert len(trips) == 1 and stats["leave"] == 1 and stats["stops"] == 1


def test_with_the_fare_cache_google_still_explores(cfg, tmp_path, monkeypatch):
    """A thin fare cache must not shrink the scan: Google re-prices the cache's
    best dates, then spends the rest of its budget exploring."""
    import json
    from datetime import date
    import flightscan.__main__ as m
    from flightscan.providers import Fare, GoogleFlightsProvider

    calls = []

    class TP:
        def __init__(self, **kw): pass
        def search(self, origin, dest, month, max_t):
            if (origin, dest, month) == ("KUL", "TPE", "2027-03"):
                return [Fare("KUL", "TPE", date(2027, 3, 20), date(2027, 3, 30), 700, "D7", 0, 0,
                             source="travelpayouts")]
            return []

    class G(GoogleFlightsProvider):
        def __init__(self, cfg, **kw):
            def fetch(p):
                calls.append((p["airport"], p["depart"]))
                raise type("FlightsNotFound", (Exception,), {})("no flights")   # answered
            super().__init__(cfg, fetch=fetch, sleep=lambda s: None, slot=1, **kw)
    monkeypatch.setattr(m, "TravelpayoutsProvider", TP)
    monkeypatch.setattr(m, "GoogleFlightsProvider", G)
    monkeypatch.setattr(m, "_google_available", lambda: True)
    monkeypatch.setenv("TRAVELPAYOUTS_TOKEN", "x")
    out = tmp_path / "f.json"
    m.main(["scan", "--save", str(out), "--no-report", "--history", str(tmp_path / "h.json")])
    d = json.loads(out.read_text())
    assert d["provider"] == "travelpayouts + google"
    assert calls[0] == ("TPE", "2027-03-20")                  # cache's find re-priced first
    assert len(calls) > 10                                    # then exploration
    assert any(f["source"] == "travelpayouts" for f in d["fares"])   # cache fare kept



def test_malaysian_school_and_public_holidays_are_marked_not_counted(cfg):
    from datetime import date
    from flightscan import leave
    # Term 2 break 28 Aug - 5 Sep 2027, Merdeka Day Tue 31 Aug: busier from KL,
    # but leave is counted with Singapore's holidays (31 Aug is a workday there).
    d = leave.describe(date(2027, 8, 28), date(2027, 9, 7), cfg)
    assert d["busy"] == ["MY school holidays", "Merdeka Day"]
    assert d["leave"] == 7 and d["holidays"] == []
    assert "🏫 MY school holidays" in leave.label(d) and "🇲🇾 Merdeka Day" in leave.label(d)
    assert leave.describe(date(2027, 10, 16), date(2027, 10, 26), cfg)["busy"] == []


def test_singapore_school_holidays_are_not_used(cfg):
    names = [p["name"] for p in cfg["peaks"]]
    assert not any("Singapore" in n and "school" in n for n in names)


def test_close_prices_prefer_dates_clear_of_malaysian_holidays(cfg):
    from datetime import date
    from flightscan.providers import Fare
    from flightscan.scoring import build_trip, rank
    dest = next(d for d in cfg["destinations"] if d["code"] == "SEL")
    busy = build_trip(Fare("KUL", "SEL", date(2027, 8, 28), date(2027, 9, 7), 900, "D7", 0, 0), dest, cfg)
    calm = build_trip(Fare("KUL", "SEL", date(2027, 10, 16), date(2027, 10, 26), 930, "D7", 0, 0), dest, cfg)
    far = build_trip(Fare("KUL", "SEL", date(2027, 10, 16), date(2027, 10, 26), 990, "D7", 0, 0), dest, cfg)
    assert busy.busy and not calm.busy
    calm.comfort = busy.comfort = far.comfort = 90
    cfg["weights"]["prefer_within"] = 50
    assert rank([busy, calm], cfg["weights"])[0] is calm        # RM 30 dearer, but quieter
    assert rank([busy, far], cfg["weights"])[0] is busy         # RM 90 dearer: price wins


def test_prices_are_in_singapore_dollars(cfg, tmp_path):
    import json
    from flightscan import currency
    from flightscan.watch import load_history
    assert currency.CODE == "SGD" and currency.fmt(1234.4) == "S$1,234"
    old = tmp_path / "h.json"        # ringgit history from before the switch
    old.write_text(json.dumps({"routes": {"KUL-TPE-2027-01": {"samples": [["x", 900]]}},
                               "best_dates": {"a": []}, "feeds_seen": {"l": "t"},
                               "checked": {"KUL-TPE-2027-01": 3}}))
    h = load_history(old)
    assert h["routes"] == {} and h["best_dates"] == {} and h["currency"] == "SGD"
    assert h["feeds_seen"] == {"l": "t"} and h["checked"] == {"KUL-TPE-2027-01": 3}
    h["routes"]["x"] = {"samples": []}
    old.write_text(json.dumps(h))
    assert load_history(old)["routes"] == {"x": {"samples": []}}       # kept once in SGD


def test_australia_is_searched_in_its_good_months(cfg):
    from flightscan.climate import comfortable_months
    codes = {d["code"] for d in cfg["destinations"] if d["country"] == "Australia"}
    assert codes == {"SYD", "MEL", "BNE", "PER", "OOL", "ADL"}
    dest = {d["code"]: d for d in cfg["destinations"]}
    perth = comfortable_months(dest["PER"]["climate"], cfg["search"].get("min_weather_score", 70))
    assert 9 in perth and 1 not in perth                  # spring yes, summer heat no
    assert all(c in cfg["baseline_guess"]["per_person"] for c in codes)


def test_steal_price_alerts_from_the_first_scan_one_message_per_city(cfg, tmp_path):
    from datetime import date
    from flightscan.providers import Fare
    from flightscan.scoring import build_trip
    from flightscan.watch import find_deals, format_alert, judge, load_history, update_history
    dest = next(d for d in cfg["destinations"] if d["code"] == "TPE")
    mk = lambda d, r, p: build_trip(Fare("SIN", "TPE", d, r, p, "TR", 0, 0), dest, cfg)
    trips = [mk(date(2027, 1, 13), date(2027, 1, 21), 160),     # steal (Taiwan cap S$170)
             mk(date(2027, 2, 24), date(2027, 3, 4), 165),      # another month, same city
             mk(date(2027, 11, 3), date(2027, 11, 11), 330)]    # ordinary
    for t in trips:
        t.comfort = 90
    hist = load_history(tmp_path / "h.json")
    judge(trips, hist, cfg)
    deals = find_deals(trips, hist, cfg)
    assert len(deals) == 1 and deals[0].steal and len(deals[0].also) == 1
    text = format_alert(deals[0], cfg["party"], "https://g.test", cfg["alerts"])
    assert "Steal price" in text and "➕ Also SIN" in text and "skyscanner.com.sg" in text
    update_history(trips, hist, deals)
    assert find_deals(trips, hist, cfg) == []                  # both months remembered


def test_shards_split_one_plan_and_merge_back(cfg, tmp_path, monkeypatch):
    """Parallel jobs (own IPs) each take every N-th search of the same plan;
    together they cover N times one job's budget, with no search done twice."""
    import json
    import flightscan.__main__ as m
    from flightscan.providers import GoogleFlightsProvider

    def run(shard, budget):
        calls = []

        class G(GoogleFlightsProvider):
            def __init__(self, cfg, **kw):
                cfg["google"]["max_requests_per_run"] = budget
                def fetch(p):
                    calls.append((p["origin"], p["airport"], p["depart"], p["ret"]))
                    raise type("FlightsNotFound", (Exception,), {})("none")
                super().__init__(cfg, fetch=fetch, sleep=lambda s: None, slot=7, **kw)
        monkeypatch.setattr(m, "GoogleFlightsProvider", G)
        monkeypatch.setattr(m, "_google_available", lambda: True)
        monkeypatch.delenv("TRAVELPAYOUTS_TOKEN", raising=False)
        out = tmp_path / f"f{shard.replace('/', '_')}.json"
        monkeypatch.setattr(m, "load_config", lambda p: dict(cfg, google=dict(cfg["google"],
                                                                         max_requests_per_run=budget)))
        m.main(["scan", "--source", "google", "--shard", shard, "--save", str(out), "--no-report",
                "--history", str(tmp_path / "h.json")])
        return calls, out

    a, fa = run("0/2", 10)
    b, fb = run("1/2", 10)
    whole, _ = run("0/1", 20)
    assert len(a) == len(b) == 10 and not set(a) & set(b)
    assert set(a) | set(b) == set(whole)
    merged = m.merge_scans([m.load_scan(fa), m.load_scan(fb)])
    assert merged["health"]["requests"] == 20 and merged["health"]["empty"] == 20
    assert merged["health"]["broken"] and merged["checked"] == {}   # all empty looks like a block


def test_coverage_counts_recent_checks_and_prices(cfg):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from flightscan.__main__ import coverage
    dest = {d["code"]: d for d in cfg["destinations"]}
    jobs = [("KUL", dest["TPE"], "2027-01"), ("SIN", dest["PER"], "2027-09"), ("KUL", dest["SEL"], "2027-04")]
    now = datetime.now(timezone.utc)
    hist = {"checked": {"KUL-TPE-2027-01": {"at": now.isoformat(timespec="minutes")},
                        "KUL-SEL-2027-04": {"at": (now - timedelta(days=3)).isoformat(timespec="minutes")}}}
    trips = [SimpleNamespace(route_key="SIN-PER-2027-09")]
    text = coverage(hist, jobs, trips)
    assert text.startswith("Coverage: 2 of 3 city-months") and "KUL-SEL-2027-04" in text


def _google_page(payload) -> str:
    import json
    return ("<html><body><script class=\"ds:1\" nonce=\"x\">AF_initDataCallback({key: 'ds:1', "
            f"hash: '1', data:{json.dumps(payload)}, sideChannel: {{}}}});</script></body></html>")


def _seg(frm, to, hour, minutes):
    sf = [None] * 23
    sf[3], sf[6], sf[8], sf[11] = frm, to, [hour], minutes
    return sf


def test_google_parser_reads_best_flights_and_skips_broken_entries():
    pytest.importorskip("selectolax")
    from flightscan.providers import parse_google
    best = [
        [["TR", ["Scoot"], [_seg("SIN", "TPE", 7, 290)]], [[None, 458]]],
        [["AK", ["AirAsia"], [_seg("SIN", "TPE", 9, 300)]], None],      # no fare shown
        [["CI"], [[None, 600]]],                                         # broken entry
    ]
    payload = [None, None, [best], None, None, None, None, None]         # payload[3] empty
    out = parse_google(_google_page(payload))
    assert [(r.type, r.price) for r in out] == [("TR", 458)]
    assert out[0].flights[0].departure.time == (7, 0)
    assert out[0].flights[0].duration == 290

    other = [[["CI", ["China Airlines"], [_seg("SIN", "TPE", 13, 280)]], [[None, 610]]]]
    both = [None, None, [best], [other], None, None, None, None]
    assert sorted(r.price for r in parse_google(_google_page(both))) == [458, 610]


def test_google_parser_no_flights_and_bad_page():
    pytest.importorskip("selectolax")
    from flightscan.providers import NoFlightsFound, parse_google
    empty = [None, None, None, None, None, None, None, None]
    assert parse_google(_google_page(empty)) == []
    with pytest.raises(ValueError):
        parse_google("<html>Verifying you are human</html>")
    page = ("<script class=\"ds:1\">AF_initDataCallback({key: 'ds:1', hash: '1', "
            "data:[1], errorHasStatus: true, sideChannel: {}});</script>")
    with pytest.raises(NoFlightsFound):
        parse_google(page)


def test_google_home_page_is_a_failure_not_an_empty_answer():
    # 16 Dec 2026: Google answered fast-flights' old links with its home page,
    # whose ds:1 is short ([[None, None, 0, "id"], [[8, ...]]]); it was counted
    # as "ok" with no fares, so the scan saw nothing for a day without alarm.
    pytest.importorskip("selectolax")
    from flightscan.providers import parse_google
    home = [[None, None, 0, "vdIja5zgFvWn5LcPw_6O0QY"], [[8, None, None, None, None, None, None, None,
                                                         [None, None, None, None, None, None, None, [5]]]]]
    with pytest.raises(ValueError, match="without search results"):
        parse_google(_google_page(home))


def test_google_link_uses_the_current_layout():
    import base64
    from flightscan.providers import google_tfs, google_url

    def raw(t):
        return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))
    t = raw(google_tfs([("2027-01-31", "KUL", "NRT"), ("2027-02-07", "NRT", "KUL")],
                       adults=2, children=1, max_stops=0, hours=(7, 22)))
    assert t.startswith(b"\x08\x1c\x10\x02")                  # 1=28, 2=2: what Google now expects
    assert b"\x12\n2027-01-31(\x00@\x07H\x16" in t            # date, direct only, 07-22 departures
    assert b"j\x07\x08\x01\x12\x03KUL" in t and b"r\x07\x08\x01\x12\x03NRT" in t   # airports typed
    assert b"@\x01@\x01@\x02" in t                            # two adults and a child
    assert t.endswith(b"H\x01p\x01\x88\x01\x01\x98\x01\x01")  # economy, 14=1, no self-transfer, return
    one = raw(google_tfs([("2027-01-31", "KUL", "TPE")], one_way=True, hide_self_transfer=False))
    assert one.endswith(b"\x98\x01\x02") and b"\x88\x01" not in one
    assert google_url("abc").startswith("https://www.google.com/travel/flights?tfs=abc&hl=en&curr=")


def test_browser_reads_the_results_google_fetches():
    import json
    from flightscan.browser import batch_payloads
    from flightscan.providers import google_rows
    inner = [None, None, [[[["MH", ["Malaysia Airlines"], [_seg("KUL", "NRT", 23, 405)]], [[None, 1688]]]]],
             None]
    body = ")]}'\n\n1234\n" + json.dumps([["wrb.fr", None, json.dumps(inner)], ["di", 52]]) + "\n25\n[[\"e\",4]]\n"
    payloads = batch_payloads(body)
    assert len(payloads) == 1
    out = google_rows(payloads[0])
    assert [(r.type, r.price, r.flights[0].departure.time) for r in out] == [("MH", 1688, (23, 0))]
    assert batch_payloads("<html>nope</html>") == []
