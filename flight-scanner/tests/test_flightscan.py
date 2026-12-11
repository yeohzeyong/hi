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


def test_budget_airline_pays_extras_and_full_child_fare(cfg):
    full = build_trip(_fare(airline="MH"), TOKYO, cfg)
    budget = build_trip(_fare(airline="D7"), TOKYO, cfg)
    # 2 adults + 2 children at 75%
    assert full.fare_part == 3500 and full.extras_part == 0
    # kids pay full fare on budget airlines, plus bags/meals/seats for 4
    assert budget.fare_part == 4000
    assert budget.extras_part == 4 * 480
    assert budget.family_total > full.family_total


def test_singapore_adds_getting_there(cfg):
    kul = build_trip(_fare(), TOKYO, cfg)
    sin = build_trip(_fare(origin="SIN"), TOKYO, cfg)
    assert sin.family_total - kul.family_total == 4 * 150


def test_peak_overlap_costs_comfort(cfg):
    calm = build_trip(_fare(depart=date(2027, 5, 10), ret=date(2027, 5, 17)), TOKYO, cfg)
    gw = build_trip(_fare(depart=date(2027, 4, 28), ret=date(2027, 5, 5)), TOKYO, cfg)
    assert "Japan Golden Week" in gw.peaks and not calm.peaks
    assert gw.comfort < calm.comfort


def test_rank_tags_and_orders(cfg):
    trips = [build_trip(_fare(price_per_adult=p, depart=date(2027, m, 5), ret=date(2027, m, 12)),
                        TOKYO, cfg) for p, m in [(900, 7), (1000, 11), (2500, 11)]]
    ranked = rank(trips, cfg["weights"])
    assert ranked[0].fare.price_per_adult == 1000          # comfortable beats cheap+sweltering
    assert "cheapest" in next(t for t in ranked if t.fare.price_per_adult == 900).tags


def test_plan_only_comfortable_months(cfg):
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

    class Session:
        def get(self, url, params, headers, timeout):
            assert params["origin"] == "KUL" and headers["X-Access-Token"] == "t"
            return Resp()

    fares = TravelpayoutsProvider("t", Session()).search("KUL", "TYO", "2027-10", 1)
    assert len(fares) == 1 and fares[0].nights == 8 and fares[0].price_per_adult == 1234
    assert fares[0].link.startswith("https://www.aviasales.com/")


def test_demo_scan_writes_report(tmp_path):
    out = tmp_path / "r.html"
    assert main(["scan", "--demo", "--months", "2027-04", "2027-10", "--out", str(out)]) == 0
    text = out.read_text()
    assert "DEMO DATA" in text and "Top trips by value" in text


def test_demo_is_deterministic():
    a = DemoProvider().search("KUL", "SEL", "2027-10", 1)
    b = DemoProvider().search("KUL", "SEL", "2027-10", 1)
    assert [f.price_per_adult for f in a] == [f.price_per_adult for f in b]


# ------------------------------------------------------------------ watcher
from flightscan.watch import find_deals, format_alert, send, update_history  # noqa: E402

RULES = {"budget_family_total": 4000, "below_typical": 0.15, "new_low": 0.05,
         "min_samples": 3, "min_comfort": 75, "realert_drop": 0.05}


def _trips(cfg, *prices, month=10):
    return [build_trip(_fare(price_per_adult=p, depart=date(2027, month, 10),
                             ret=date(2027, month, 18)), TOKYO, cfg) for p in prices]


def test_watch_alerts_on_drop_after_history_builds(cfg):
    hist = {"routes": {}, "alerted": {}}
    for _ in range(3):                       # usual price: 1600/adult = RM 5,600
        t = _trips(cfg, 1600)
        assert find_deals(t, hist, RULES) == []
        update_history(t, hist, [])
    cheap = _trips(cfg, 1300)                # RM 4,550: 19% below usual
    deals = find_deals(cheap, hist, RULES)
    assert len(deals) == 1
    assert any("below the usual" in r for r in deals[0].reasons)
    assert any("new lowest" in r for r in deals[0].reasons)
    update_history(cheap, hist, deals)
    assert find_deals(_trips(cfg, 1300), hist, RULES) == []          # no repeat
    assert len(find_deals(_trips(cfg, 1150), hist, RULES)) == 1      # dropped again


def test_watch_budget_rule_and_comfort_guard(cfg):
    hist = {"routes": {}, "alerted": {}}
    assert len(find_deals(_trips(cfg, 1000), hist, RULES)) == 1      # RM 3,500 <= 4,000
    # a cheap August trip is never a deal: too hot
    assert find_deals(_trips(cfg, 500, month=8), hist, RULES) == []


def test_alert_text_and_print_fallback(cfg, monkeypatch, capsys):
    d = find_deals(_trips(cfg, 1000), {"routes": {}, "alerted": {}}, RULES)[0]
    msg = format_alert(d, cfg["party"], "https://example.test")
    assert "Tokyo" in msg and "RM 3,500" in msg and "under your budget" in msg
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert send([msg]).startswith("printed")
    assert "Cheap flight" in capsys.readouterr().out


def test_send_to_telegram(monkeypatch):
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


def test_watch_demo_end_to_end(tmp_path):
    hist = tmp_path / "h.json"
    args = ["watch", "--demo", "--months", "2027-10", "--history", str(hist),
            "--out", str(tmp_path / "r.html")]
    assert main(args) == 0 and hist.exists()
