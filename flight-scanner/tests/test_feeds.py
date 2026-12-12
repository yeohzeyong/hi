"""Deal-site feeds: matching, freshness, dedupe, formatting."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
