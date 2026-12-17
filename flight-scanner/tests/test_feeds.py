"""Deal-site feeds: matching, freshness, dedupe, formatting."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from flightscan import feeds

CFG = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.yaml").read_text())
NOW = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)


def rss(*items):
    body = "".join(f"<item><title>{t}</title><link>https://deals.example/{i}</link>"
                   f"<pubDate>{d}</pubDate><description>&lt;p&gt;Dates: Mar 2027&lt;/p&gt;</description></item>"
                   for i, (t, d) in enumerate(items))
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{body}</channel></rss>'


FRESH = "Sat, 12 Dec 2026 01:00:00 +0000"
OLD = "Mon, 01 Dec 2026 01:00:00 +0000"


def post(title):
    return feeds.Post("t", title, "https://x", NOW)


def test_matches_my_routes_only():
    yes = ["Kuala Lumpur, Malaysia to Tokyo, Japan for only $199 USD roundtrip",
           "Non-stop from Singapore to Taipei, Taiwan for only $180 USD roundtrip",
           "ERROR FARE: Singapore to Seoul, South Korea for only $99 roundtrip",
           "KUL - OSA from $150 roundtrip",
           "Singapore to Japan (Tokyo, Osaka) for $250",
           "Singapore to Osaka, Japan for only $90 one-way (or $170 roundtrip)"]
    no = ["Tokyo, Japan to Singapore for only $199 USD roundtrip",       # wrong way round
          "Penang, Malaysia to Tokyo, Japan for $199",                     # not my origin
          "Singapore to Bali, Indonesia for only $90 roundtrip",          # not my destination
          "Singapore Airlines: Seoul to Bali for $300",                    # airline name, not origin
          "Cheap flights to Japan",
          "Singapore to Tokyo, Japan for only $99 one-way"]                # not a return ticket
    for t in yes:
        assert feeds.matches(post(t), CFG), t
    for t in no:
        assert not feeds.matches(post(t), CFG), t


def test_check_sends_fresh_matching_posts_once():
    xml = rss(("ERROR FARE: Kuala Lumpur to Osaka, Japan for only $120 roundtrip", FRESH),
              ("Kuala Lumpur to Tokyo, Japan for only $199 roundtrip", OLD),
              ("London to Tokyo for $400", FRESH))
    hist = {}
    got = feeds.check(hist, CFG, now=NOW, fetch=lambda url: xml)
    assert len(got) == 1        # fresh and mine; the same link in the second feed is not sent twice
    assert got[0].mistake
    assert feeds.check(hist, CFG, now=NOW, fetch=lambda url: xml) == []   # remembered
    msg = feeds.format_post(got[0])
    assert "Mistake fare" in msg and "act within hours" in msg and "credit card" in msg
    assert "https://deals.example/0" in msg and "Dates: Mar 2027" in msg


def test_dead_feed_and_bad_xml_do_not_break_the_run():
    def boom(url):
        raise OSError("blocked")
    assert feeds.check({}, CFG, now=NOW, fetch=boom) == []
    assert feeds.check({}, CFG, now=NOW, fetch=lambda url: "<html>not a feed") == []


def test_old_seen_links_are_forgotten_and_can_be_disabled():
    hist = {"feeds_seen": {"a": (NOW - timedelta(days=40)).isoformat(), "b": NOW.isoformat()}}
    feeds.check(hist, CFG, now=NOW, fetch=lambda url: rss())
    assert list(hist["feeds_seen"]) == ["b"]
    off = dict(CFG, deal_feeds={"enabled": False})
    assert feeds.check({}, off, now=NOW, fetch=lambda url: 1 / 0) == []


def test_atom_feed():
    xml = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Singapore to Kaohsiung, '
           'Taiwan for $150</title><link href="https://a/1"/><updated>2026-12-12T01:00:00Z</updated>'
           '</entry></feed>')
    ps = feeds.parse(xml, "atom")
    assert ps[0].link == "https://a/1" and ps[0].published.year == 2026
    assert feeds.matches(ps[0], CFG)


def test_web_page_fallback_records_first_then_alerts_new():
    page = ('<html><a href="/posts/kl-tokyo-199/">Kuala Lumpur, Malaysia to Tokyo, Japan for only $199 '
            'USD roundtrip</a><a href="/about/">About us</a>'
            '<a href="/posts/sin-bali/">Singapore to Bali, Indonesia for only $90</a></html>')
    ps = feeds.parse_html(page, "SF", "https://www.secretflying.com/feed/")
    assert [p.link for p in ps] == ["https://www.secretflying.com/posts/kl-tokyo-199/",
                                    "https://www.secretflying.com/posts/sin-bali/"]
    cfg = dict(CFG, deal_feeds={"feeds": [{"name": "SF", "url": "https://www.secretflying.com/feed/"}]})
    hist = {}
    assert feeds.check(hist, cfg, now=NOW, fetch=lambda u: page) == []      # first read: old news
    page2 = page.replace("<html>", '<html><a href="/posts/sin-osaka/">ERROR FARE: Singapore to '
                                   'Osaka, Japan for only $120 roundtrip</a>')
    got = feeds.check(hist, cfg, now=NOW, fetch=lambda u: page2)
    assert [p.title[:10] for p in got] == ["ERROR FARE"] and got[0].mistake


def kind(title, summary="", currency=""):
    p = feeds.Post("t", title, "https://x", NOW, summary)
    p.currency = currency
    return feeds.classify(p, CFG), p


def test_business_class_bugs_from_anywhere_in_asia_pacific():
    yes = [
        # the Expedia Japan bug from 飞常好玩 Play n Fly (Tokyo start, one-way, yen)
        "【Bugs商务舱】Qantas business class Tokyo to London via Melbourne for ¥29,810 one-way",
        "⚠️ ERROR FARE ⚠️ Business Class from South-East Asia to European cities from only $507 USD one-way (lie-flat seats)",
        "Malaysia Airlines business class Kuala Lumpur to Sydney for RM2,900 roundtrip",
        "Bangkok to Toronto business class for $770 USD roundtrip",
        "Singapore to Tokyo in business class from S$1,280 return",
    ]
    for t in yes:
        k, p = kind(t)
        assert k == "premium", t
        assert p.premium
    k, p = kind(yes[0])
    assert p.mistake and 200 < p.price_sgd < 300         # ¥29,810 ≈ S$268
    no = [
        "Los Angeles to Tokyo business class for $1,850 USD roundtrip",     # starts in the US
        "Singapore to London business class from S$4,200 return",          # not cheap, not a bug
        "Qantas won't honour first class mistake fares",                   # news, not a deal
        "How to find business class error fares?",
        "Review: Singapore Airlines A350 business class",
        # seen live on OzBargain: an award seat (points + taxes), not a cash fare
        "Qantas Points Planes: eg SYD One-Way to Tokyo Business Class fr 82100 Points + $378",
    ]
    for t in no:
        assert kind(t)[0] is None, t


def test_economy_bug_fares_leaving_near_home_to_anywhere():
    assert kind("⚠️ ERROR FARE ⚠️ Kuala Lumpur to Paris, France for only $180 USD roundtrip")[0] == "bug"
    assert kind("Penang to Melbourne for $95 one-way: pricing error on Jetstar")[0] == "bug"
    assert kind("Singapore to Zurich for $210", "Looks like a mistake fare, book fast")[0] == "bug"
    assert kind("Kuala Lumpur to Paris, France for only $480 USD roundtrip")[0] is None   # just a fare
    assert kind("ERROR FARE: Chicago to Rome for $199")[0] is None                       # far from home
    # your own routes are still plain deals (and marked as mistakes when they say so)
    k, p = kind("ERROR FARE: Singapore to Seoul, South Korea for only $99 roundtrip")
    assert k == "deal" and p.mistake


def test_prices_in_many_currencies():
    assert round(feeds.price_sgd("from only $507 USD one-way")) == round(507 * 1.35)
    assert round(feeds.price_sgd("for RM770")) == round(770 * 0.30)
    assert round(feeds.price_sgd("A$999 return")) == round(999 * 0.88)
    assert round(feeds.price_sgd("from €1,199 return")) == round(1199 * 1.45)
    assert round(feeds.price_sgd("Business for $1,299", "SGD")) == 1299         # feed's own "$"
    assert feeds.price_sgd("Business class with 2 bags") is None
    assert round(feeds.price_sgd("from $1,299 or $899 one-way")) == round(899 * 1.35)   # lowest


def test_bug_alert_message_and_switch():
    xml = rss(("⚠️ ERROR FARE ⚠️ Business Class from Kuala Lumpur to Europe from only $507 USD one-way", FRESH))
    got = feeds.check({}, CFG, now=NOW, fetch=lambda url: xml)
    assert got and got[0].kind == "premium"
    msg = feeds.format_post(got[0])
    assert "Business-class BUG fare" in msg and "S$684" in msg and "ticket number" in msg
    off = dict(CFG, bug_alerts={"enabled": False})
    assert feeds.check({}, off, now=NOW, fetch=lambda url: xml) == []


def test_titles_with_a_prefix_or_an_airline_name():
    assert feeds.matches(post("Flash sale - Kuala Lumpur to Tokyo, Japan from RM599 return"), CFG)
    assert feeds.matches(post("KUL - OSA from $150 roundtrip"), CFG)
    assert kind("Singapore Airlines business class from London to Sydney for £999 roundtrip")[0] is None
    assert kind("Business class deals - Tokyo to London from $500 one-way")[0] == "premium"
    assert kind("Malaysia Airlines: Kuala Lumpur to Tokyo business class for RM2,900 return")[0] == "premium"


def test_summary_alone_does_not_make_a_blog_post_a_bug():
    blog = "Thoughts on Singapore lounges"
    assert kind(blog, "Remember the mistake fare from Singapore last year?")[0] is None
    assert kind("Singapore to Zurich for $210", "Looks like a mistake fare")[0] == "bug"


def test_posts_over_the_cap_wait_for_the_next_run():
    titles = [(f"ERROR FARE: Singapore to City{i}, Italy for ${100 + i} roundtrip", FRESH) for i in range(9)]
    xml = rss(*titles)
    hist = {}
    cfg = dict(CFG, deal_feeds=dict(CFG["deal_feeds"], feeds=[{"name": "SF", "url": "u"}], max_per_run=6))
    first = feeds.check(hist, cfg, now=NOW, fetch=lambda u: xml)
    second = feeds.check(hist, cfg, now=NOW, fetch=lambda u: xml)
    assert len(first) == 6 and len(second) == 3
    assert {p.link for p in first}.isdisjoint(p.link for p in second)
    assert feeds.check(hist, cfg, now=NOW, fetch=lambda u: xml) == []
    feeds.forget(hist, second)                       # Telegram failed: sent again
    assert len(feeds.check(hist, cfg, now=NOW, fetch=lambda u: xml)) == 3


def test_bugs_command_keeps_its_own_file_and_retries_failed_sends(tmp_path, monkeypatch):
    from flightscan import __main__ as m
    from flightscan import watch
    xml = rss(("ERROR FARE: Singapore to Rome, Italy for $199 roundtrip", FRESH))
    monkeypatch.setattr(feeds, "_fetch", lambda url, timeout=15: xml)
    cfg = dict(CFG, deal_feeds=dict(CFG["deal_feeds"], feeds=[{"name": "SF", "url": "u"}],
                                    max_age_days=3650))
    monkeypatch.setattr(m, "load_config", lambda p: cfg)
    state = tmp_path / "deal_feeds.json"

    def boom(msgs, session=None):
        raise RuntimeError("Telegram down")
    monkeypatch.setattr(watch, "send", boom)
    with pytest.raises(RuntimeError):
        m.main(["bugs", "--state", str(state)])
    sent = []
    monkeypatch.setattr(watch, "send", lambda msgs, session=None: sent.extend(msgs) or "sent")
    assert m.main(["bugs", "--state", str(state)]) == 0
    assert len(sent) == 1 and "Mistake fare" in sent[0].text      # retried, not lost
    assert m.main(["bugs", "--state", str(state)]) == 0
    assert len(sent) == 1                                          # and only once
    assert "feeds_seen" in json.loads(state.read_text())
    sent.clear()
    assert m.main(["bugs", "--state", str(state), "--test"]) == 0          # test alert goes out
    assert len(sent) == 1 and sent[0].text.startswith("[TEST]")


def test_broken_xml_feed_is_still_read():
    xml = ('<?xml version="1.0"?><rss version="2.0"><channel><title>Travel-Dealz</title>'
           '<item><title><![CDATA[Business Class from Bangkok to Europe for €899 return&nbsp;]]></title>'
           '<link>https://travel-dealz.com/deal/x</link><pubDate>Sat, 12 Dec 2026 01:00:00 +0000</pubDate>'
           '<description><![CDATA[<p>Lie-flat\x0b seats</p>]]></description></item></channel></rss>')
    ps = feeds.parse(xml, "TD")
    assert len(ps) == 1 and ps[0].title.startswith("Business Class from Bangkok")
    assert ps[0].published == NOW - timedelta(hours=2)
    p = ps[0]
    p.currency = "EUR"
    assert feeds.classify(p, CFG) == "premium"            # €899 ≈ S$1,304, under S$1,500


TG = """<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message text_not_supported_wrap js-widget_message" data-post="SGTravelPromos/1900" data-view="x">
<div class="tgme_widget_message_bubble"><div class="tgme_widget_message_text js-message_text" dir="auto">🔥 <b>SCOOT FLASH SALE</b> 🔥<br/>Singapore → Tokyo from S$198 return<br/>Book by 20 Dec: <a href="https://www.flyscoot.com">flyscoot.com</a></div>
<div class="tgme_widget_message_footer"><a class="tgme_widget_message_date" href="https://t.me/SGTravelPromos/1900"><time datetime="2026-12-12T01:00:00+00:00" class="time">09:00</time></a></div></div></div></div>
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="SGTravelPromos/1901">
<div class="tgme_widget_message_text js-message_text" dir="auto">Singapore to Seoul from S$520 return on SQ</div>
<time datetime="2026-12-12T02:00:00+00:00" class="time">10:00</time></div></div>
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message" data-post="SGTravelPromos/1902"><div class="tgme_widget_message_photo"></div></div></div>"""


def test_telegram_channel_web_preview():
    ps = feeds.parse_telegram(TG, "SGTP")
    assert [p.link for p in ps] == ["https://t.me/SGTravelPromos/1900", "https://t.me/SGTravelPromos/1901"]
    assert ps[0].title.startswith("🔥 SCOOT FLASH SALE 🔥 · Singapore → Tokyo from S$198 return")
    assert ps[0].published == NOW - timedelta(hours=2)
    assert "SCOOT FLASH SALE" in ps[0].summary
    for p in ps:
        p.currency = "SGD"
    assert feeds.classify(ps[0], CFG) == "deal"          # S$198 vs usual S$530 for Tokyo
    assert feeds.classify(ps[1], CFG) is None            # S$520 to Seoul is a normal price
    cfg = dict(CFG, deal_feeds=dict(CFG["deal_feeds"], feeds=[{"name": "SGTP", "telegram": "SGTravelPromos",
                                                                "currency": "SGD"}]))
    urls = []
    got = feeds.check({}, cfg, now=NOW, fetch=lambda u: urls.append(u) or TG)
    assert urls == ["https://t.me/s/SGTravelPromos"] and [p.link for p in got] == [ps[0].link]


def test_deal_posts_need_a_promotion_level_price():
    assert kind("Kuala Lumpur to Tokyo, Japan for only $199 USD roundtrip")[0] == "deal"      # S$269
    assert kind("Kuala Lumpur to Tokyo, Japan for only $450 USD roundtrip")[0] is None        # S$608
    assert kind("ERROR FARE: Kuala Lumpur to Tokyo for $450 USD roundtrip")[0] == "deal"      # a bug: always
    assert kind("Singapore to Taipei, Taiwan: sale fares this week roundtrip")[0] is None     # no price: an advert


def test_channel_that_never_names_its_start_city():
    p = feeds.Post("SGAP", "🇯🇵 Tokyo → from SGD 287 return · Scoot · Mar–May 2027", "https://t.me/x/1", NOW)
    p.currency = "SGD"
    assert feeds.classify(p, CFG) is None                   # no start city: not "your route"
    p.origin = "Singapore"
    assert feeds.classify(p, CFG) == "deal"                 # Singapore → Tokyo S$287 (usual S$530)
    oneway = feeds.Post("SGAP", "🇯🇵 Tokyo → from SGD 287 · Scoot", "https://t.me/x/3", NOW, currency="SGD", origin="Singapore")
    assert feeds.classify(oneway, CFG) is None              # Scoot quotes one way: about S$574 return
    far = feeds.Post("SGAP", "🇦🇺 Melbourne → from SGD 856", "https://t.me/x/2", NOW, origin="Singapore")
    far.currency = "SGD"
    assert feeds.classify(far, CFG) is None                 # S$856 is not a promotion


def test_business_class_price_below_the_title():
    k, p = kind("Bangkok → Melbourne Business Class Flight Deal", "Return flights from €899 with Thai", "EUR")
    assert k == "premium" and round(p.price_sgd) == round(899 * 1.45)
    assert kind("Chicago → Madrid Business Class Flight Deal", "from €899")[0] is None    # far from home
    # Beijing is one of your cities: business class onwards from there counts
    assert kind("Beijing → Madrid Business Class Flight Deal", "from €899", "EUR")[0] == "premium"


def test_telegram_adverts_and_multi_city_sales():
    def tg(title):
        p = feeds.Post("SGAP", title, "https://t.me/x/1", NOW, currency="SGD", origin="Singapore")
        return feeds.classify(p, CFG), p
    # seen live: adverts without a fare
    assert tg("Visit Japan Rail Cafe’s 10th Anniversary Celebration 🗻 · ✔️ Explore Japanese-inspired merchandise")[0] is None
    assert tg("Trinity Airways: Korea Fares up to 12% off 🇰🇷 · ✔️ Plan your next holiday with up to 12% off")[0] is None
    # the S$188 is for South-East Asia, not Tokyo
    sq = ("🛫💙 SINGAPORE AIRLINES: 36 CITIES ON SALE FROM SGD 188! · 🌴 SE Asia: Bangkok, Bali from SGD 188 · "
          "🏮 North Asia: Tokyo, Osaka, Seoul from SGD 498")
    assert tg(sq)[0] is None
    # super good deals only: 70% of the cheapest city on the line (Seoul S$470 -> S$329)
    assert tg(sq.replace("SGD 498", "SGD 348"))[0] is None
    k, p = tg(sq.replace("SGD 498", "SGD 298"))
    assert k == "deal" and p.price_sgd == 298
    k, p = tg("🔥 Scoot sale · 🇯🇵 Tokyo · 💰 From SGD 287 return")   # city and price on separate lines
    assert k == "deal" and p.price_sgd == 287
    # seen live: three posts that are not a promotion on your route
    assert tg("Singapore Airlines: Fares from S$188 🛩 · ✔️ Sale Period: Now till 24 Dec · "
              "🇲🇾 Kuala Lumpur: From S$188 · 🇨🇳 Chongqing: From S$365 · 🇰🇷 Seoul: From S$583 · "
              "🇲🇻 Maldives: From S$781")[0] is None          # S$365 is Chongqing's, not Seoul's
    assert tg("🧡 JETSTAR JUST MADE AN AUSSIE ESCAPE LOOK WAY TOO EASY. · 🏙 MELBOURNE · From SGD 286 · "
              "☀️ SUNSHINE COAST · From SGD 298")[0] is None   # one way: about S$572 return
    assert tg("🛫💙 SINGAPORE AIRLINES: 36 CITIES ON SALE FROM SGD 188! · 🌴 SE Asia: Bangkok, Bali, Phuket & more · "
              "🦘 Australia & NZ: Sydney, Perth, Auckland & more · 💰 Economy from SGD 188 return, all-in")[0] is None
    k, p = tg("🧡 JETSTAR SALE · 🏙 MELBOURNE · From SGD 129")      # S$258 return: a real promotion
    assert k == "deal" and p.price_sgd == 258 and "one way" in p.line
    assert "🏷" in feeds.format_post(p)
