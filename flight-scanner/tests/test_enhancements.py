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
    assert {m for _, _, m in jobs} <= {"2027-03", "2027-05", "2027-06", "2027-12"}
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
    t = build_trip(_fare(), _dest(cfg, "TPE"), cfg)
    assert t.hotel_part > 0 and t.daily_part > 0
    assert t.trip_total == t.family_total + t.hotel_part + t.daily_part
    assert t.per_day == pytest.approx(t.trip_total / 9)
    tokyo = build_trip(_fare(destination="TYO"), _dest(cfg, "TYO"), cfg)
    assert tokyo.hotel_part > t.hotel_part     # Tokyo costs more on the ground


def test_cheap_flight_to_dear_city_loses_to_cheap_city(cfg):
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


def test_lookup_asks_for_the_exact_family_search(cfg):
    t = build_trip(_fare(destination="TYO"), _dest(cfg, "TYO"), cfg)
    s = FakeSession(INSIGHT)
    ins = insights.lookup(t, cfg, "k", s)
    p = s.calls[0]
    assert p["engine"] == "google_flights" and p["arrival_id"] == "NRT,HND"
    assert p["stops"] == 1 and p["adults"] == 2 and p["children"] == 2 and p["currency"] == "MYR"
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
