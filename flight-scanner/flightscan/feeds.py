"""Watch deal sites for mistake ("bug") fares and flash sales.

People, not price APIs, find most bug fares: an airline files a wrong fare, or
an online travel agency (Expedia Japan in yen, say) prices a fare wrongly.
Deal sites and blogs post them within minutes, long before any price cache
sees them, and an agency-only bug never shows on Google Flights at all. So
each run reads their feeds and alerts on three kinds of post:

* **deal**: a fare from one of your origins (Kuala Lumpur or Singapore) to one
  of your countries or cities, return (the original rule);
* **bug**: a post that calls itself an error, mistake, glitch or bug fare and
  leaves from your origins or a nearby city (Bangkok, Jakarta, Penang ...),
  to anywhere, one-way included;
* **premium**: business, first or premium economy that is a bug, or priced
  under `bug_alerts.premium_max_sgd`, starting anywhere in Asia-Pacific
  (Tokyo, Sydney, "South-East Asia" ...): worth a positioning flight.

Posts are recent (`max_age_days`), not alerted before (remembered 30 days),
and not news about old bugs ("Qantas won't honour ..."). They are not filtered
by weather or leave: check the dates yourself.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

DEFAULT_FEEDS = [
    {"name": "Secret Flying", "url": "https://www.secretflying.com/feed/"},
    {"name": "Fly4free", "url": "https://www.fly4free.com/feed/"},
]
MISTAKE_WORDS = re.compile(
    r"\b(?:error|mistake|glitch|bug|bugged)\s+(?:fares?|tickets?|prices?|pricing)\b"
    r"|\b(?:price|pricing|fare)\s+(?:glitch|error|bug|mistake)\b|\bbugs?\b(?=.*\b(?:class|fare|flight|cabin)s?\b)"
    r"|bugs?\s*(?:商务舱|商務艙|头等舱|頭等艙|经济舱|機票|机票)"
    r"|bug票|错价|錯價|错误票价|错误价格|ミス運賃|エラー運賃", re.I)
PREMIUM_WORDS = re.compile(
    r"\b(?:business|first)[- ]class\b|\bbusiness\s+(?:fares?|seats?|cabin|flex|saver)\b"
    r"|\blie[- ]?flat\b|\bpremium\s+economy\b|\bsuites\s+class\b"
    r"|商务舱|頭等艙|头等舱|商務艙|豪华经济舱|ビジネスクラス|ファーストクラス", re.I)
# News about a bug, not a bug you can still buy.
NOT_A_DEAL = re.compile(
    r"\b(?:honou?r(?:s|ed|ing)?|won'?t|refus\w*|cancel(?:s|led|ling|lation)?|lawsuit|sued|"
    r"guide|review|explained|history)\b|^(?:how|why|what|when|should)\b|\?\s*$", re.I)
ASIA_PACIFIC = ["Asia", "South-East Asia", "Southeast Asia", "SE Asia", "ASEAN", "Asia-Pacific",
                "Malaysia", "Singapore", "Australia", "Japan", "Korea", "Taiwan", "Hong Kong",
                "Thailand", "Indonesia", "Vietnam", "Philippines", "Bangkok", "Jakarta", "Bali",
                "Phuket", "Manila", "Hanoi", "Ho Chi Minh", "Penang"]
NEARBY = ["Penang", "Johor", "Langkawi", "Kota Kinabalu", "Kuching", "Bangkok", "Phuket",
          "Jakarta", "Bali", "Denpasar", "Batam", "Ho Chi Minh", "Hanoi", "Manila",
          "South-East Asia", "Southeast Asia", "SE Asia", "Malaysia", "Singapore"]
# Rough value of one unit in S$, to compare prices from different sites.
SGD_PER = {"SGD": 1.0, "USD": 1.35, "EUR": 1.45, "GBP": 1.7, "AUD": 0.88, "MYR": 0.30,
           "JPY": 0.0090, "NZD": 0.80, "CAD": 0.97, "HKD": 0.17, "TWD": 0.042, "KRW": 0.00098,
           "THB": 0.038, "CNY": 0.19, "PLN": 0.34}
_SYM = [("S$", "SGD"), ("SG$", "SGD"), ("US$", "USD"), ("A$", "AUD"), ("AU$", "AUD"),
        ("NZ$", "NZD"), ("C$", "CAD"), ("CA$", "CAD"), ("HK$", "HKD"), ("NT$", "TWD"),
        ("RM", "MYR"), ("€", "EUR"), ("£", "GBP"), ("¥", "JPY"), ("₩", "KRW"), ("฿", "THB"),
        ("$", "")]
_CODES = "|".join(SGD_PER)
KEEP_DAYS = 30
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"


@dataclass
class Post:
    feed: str
    title: str
    link: str
    published: datetime | None
    summary: str = ""
    mistake: bool = False
    kind: str = "deal"            # deal | bug | premium
    premium: bool = False
    price_sgd: float | None = None
    currency: str = ""            # the feed's own currency for a bare "$"
    origin: str = ""              # where the source's fares start when a post doesn't say
    line: str = ""                # the part of a sale post that names your city and its price


def _text(el, *names) -> str:
    for n in names:
        found = el.find(n)
        if found is not None:
            return (found.text or found.get("href") or "").strip()
    return ""


def _date(s: str) -> datetime | None:
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)            # RSS: "Sat, 12 Dec 2026 01:02:03 +0000"
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))   # Atom
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _loose(xml: str, feed: str) -> list[Post]:
    """RSS whose XML is broken (one bad character or "&nbsp;" makes the strict
    parser reject the whole feed): read the <item> blocks one by one."""
    from html import unescape

    def tag(block, name):
        m = re.search(rf"<{name}\b[^>]*>(.*?)</{name}>", block, re.S | re.I)
        if not m:
            return ""
        v = re.sub(r"^\s*<!\[CDATA\[(.*)\]\]>\s*$", r"\1", m.group(1), flags=re.S)
        return unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", v))).strip()

    posts = []
    for block in re.findall(r"<item\b.*?</item>", xml, re.S | re.I):
        title, link = tag(block, "title"), tag(block, "link")
        if title and link.startswith("http"):
            posts.append(Post(feed, title, link, _date(tag(block, "pubDate")),
                              tag(block, "description")[:300]))
    return posts


def parse(xml: str, feed: str) -> list[Post]:
    """RSS 2.0 or Atom to posts. Broken XML is read loosely; not a feed: no posts."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return _loose(xml, feed)
    atom = "{http://www.w3.org/2005/Atom}"
    items = root.findall("./channel/item") or root.findall(f"{atom}entry")
    posts = []
    for it in items:
        title = re.sub(r"\s+", " ", _text(it, "title", f"{atom}title"))
        link = _text(it, "link", f"{atom}link")
        if not title or not link:
            continue
        summary = re.sub(r"<[^>]+>", " ", _text(it, "description", f"{atom}summary"))
        summary = re.sub(r"\s+", " ", summary).strip()
        posts.append(Post(feed, title, link,
                          _date(_text(it, "pubDate", f"{atom}published", f"{atom}updated")),
                          summary[:300]))
    return posts


def parse_html(html: str, feed: str, base: str = "") -> list[Post]:
    """A deal site's web page, when its feed is switched off (Secret Flying
    serves its home page at /feed/). Takes links whose text reads like a deal
    title ("X to Y for ..."). No dates on these, so see check()."""
    from html import unescape
    from urllib.parse import urljoin
    posts, seen = [], set()
    for href, inner in re.findall(r'<a\s[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
        title = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", inner))).strip()
        if not (15 <= len(title) <= 200) or not re.search(r"\sto\s", title):
            continue
        if not re.search(r"\d", title):          # deal titles carry a price
            continue
        link = urljoin(base, unescape(href))
        if link not in seen:
            seen.add(link)
            posts.append(Post(feed, title, link, None))
    return posts


def parse_telegram(html: str, feed: str) -> list[Post]:
    """A public Telegram channel's web preview (t.me/s/<channel>), readable
    without logging in. Each message becomes a post: its lines joined are
    the title, and its link is the message itself."""
    from html import unescape
    posts = []
    marks = list(re.finditer(r'data-post="([^"/]+/\d+)"', html))
    for i, m in enumerate(marks):
        chunk = html[m.start(): marks[i + 1].start() if i + 1 < len(marks) else len(html)]
        body = re.search(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        if not body:
            continue
        text = re.sub(r"<br\s*/?>", "\n", body.group(1))
        text = unescape(re.sub(r"<[^>]+>", "", text))
        lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
        lines = [ln for ln in lines if ln]
        if not lines:
            continue
        title = " · ".join(lines)[:600]    # a post often spreads one deal over several lines
        t = re.search(r'<time[^>]*datetime="([^"]+)"', chunk)
        posts.append(Post(feed, title, f"https://t.me/{m.group(1)}",
                          _date(t.group(1)) if t else None, " ".join(lines)[:300]))
    return posts


def _words(cfg: dict) -> tuple[list[str], list[str]]:
    """What counts as 'from me' and 'to where I want to go'."""
    origins = []
    for code, o in cfg.get("origins", {}).items():
        origins += [o.get("name", ""), code]
    dests = []
    for d in cfg.get("destinations", []):
        dests += [d.get("name", ""), d.get("country", ""), d.get("code", ""), *d.get("airports", [])]
        if d.get("country") == "Korea":
            dests.append("South Korea")
    return [w for w in origins if w], sorted({w for w in dests if w}, key=len, reverse=True)


def _has(text: str, words: list[str]) -> bool:
    for w in words:
        # Airport codes must be in capitals ("SIN", not "sin"); names any case.
        flags = 0 if (len(w) == 3 and w.isupper()) else re.I
        if re.search(rf"\b{re.escape(w)}\b", text, flags):
            return True
    return False


# An airline's name says nothing about where a trip starts ("Singapore
# Airlines business class from London ..." starts in London).
AIRLINE_NAMES = re.compile(
    r"\b(?:Singapore|Malaysia|Japan|Thai|Philippine|Vietnam|Hong Kong|China|Bangkok|Korean|"
    r"Asiana|Cathay|Qantas|Garuda)\s*(?:Airlines|Airways|Air(?:\s+Lines)?|Pacific)\b"
    r"|\bAir\s?Asia(?:\s?X)?\b|\bJapan\s+Airlines\b", re.I)


def _split(title: str) -> tuple[str, str]:
    """'From' part and 'to' part of a deal title, without the price.

    " to " and arrows come first: in "Flash sale - Kuala Lumpur to Tokyo"
    the trip is "Kuala Lumpur" -> "Tokyo", not "Flash sale" -> the rest.
    A dash only splits when there is no " to " ("KUL - OSA from $150")."""
    parts = re.split(r"\s+(?:to|→|->)\s+", title, maxsplit=1)
    if len(parts) == 2:
        left = re.split(r"\s+[–\-·|]\s+|:\s+", parts[0])[-1]      # drop "Flash sale - "
    else:
        parts = re.split(r"\s+[–-]\s+", title, maxsplit=1)
        if len(parts) != 2:
            return title, ""
        left = parts[0]
    right = re.split(r"\s+(?:for|from)\s+(?=\D{0,12}\d)", parts[1], maxsplit=1)[0]
    return left, right


def _route(post: Post, cfg: dict) -> str:
    """The title, with the source's own start city put in front when the post
    names none ("🇦🇺 Melbourne → from SGD 856" on a Singapore channel)."""
    if post.origin and not _has(AIRLINE_NAMES.sub("", post.title), _words(cfg)[0]):
        return f"{post.origin} to {post.title}"
    return post.title


def matches(post: Post, cfg: dict) -> bool:
    """From one of my origins to one of my destinations.

    Deal titles read "Kuala Lumpur, Malaysia to Tokyo, Japan for only $199
    roundtrip" or "Non-stop from Singapore to Taipei, Taiwan ...". The origin
    must come before " to " and the destination after it, so "Tokyo to
    Singapore" (the wrong way round) does not count."""
    origins, dests = _words(cfg)
    if re.search(r"one[- ]way", post.title, re.I) and not re.search(r"round[- ]?trip|return", post.title, re.I):
        return False                                # you want a return ticket
    left, right = _split(AIRLINE_NAMES.sub("", _route(post, cfg)))
    return bool(right) and _has(left, origins) and _has(right, dests)


def price_sgd(text: str, default: str = "USD") -> float | None:
    """Lowest price named in a deal title, in S$ (rough rates). "$" alone is
    the feed's own currency (`currency:` in its config), else US$."""
    found = []
    num = r"(\d{1,3}(?:[,.]\d{3})+|\d+)(?:\.\d{1,2})?"
    for m in re.finditer(rf"(?<![A-Za-z])({_CODES})\s?{num}|{num}\s?({_CODES})\b", text):
        code, n = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        found.append((code.upper(), n))
    for sym, code in _SYM:
        for m in re.finditer(rf"(?<![A-Za-z$]){re.escape(sym)}\s?{num}(?:\s?({_CODES})\b)?", text):
            found.append(((m.group(2) or code or default).upper(), m.group(1)))
    best = None
    for code, n in found:
        if code not in SGD_PER:
            continue
        value = float(re.sub(r"[,.]", "", n)) * SGD_PER[code]
        if value >= 20 and (best is None or value < best):      # skip "2 bags", "$5 off"
            best = value
    return best


def _deal_line(post: Post, cfg: dict) -> float | None:
    """The price of a sale on your own route at promotion level, or None.

    A Telegram post lists several cities, one per line ("🏮 North Asia: Tokyo,
    Seoul from SGD 3xx"), so each line (and each pair of lines, for "🇯🇵 Tokyo"
    then "💰 From SGD 287") is read on its own: the price must sit with the
    city. A post without any price is an advert, not a fare."""
    parts = post.title.split(" · ")
    cur = post.currency or "USD"
    # A pair only when the first line is one city with no price of its own:
    # "🇨🇳 Chongqing: From S$365" then "🇰🇷 Seoul: From S$583" is two fares, and
    # "Australia & NZ: Sydney, Perth & more" then "Economy from SGD 188" is the
    # lowest fare of the whole sale.
    pairs = [f"{a} {b}" for a, b in zip(parts, parts[1:])
             if price_sgd(a, cur) is None and not re.search(r",|&|\band\b|\bmore\b", a, re.I)]
    # Low-cost carriers quote one way: double it to compare with a return fare.
    one_way = bool(ONE_WAY.search(post.title)) and not RETURN.search(post.title)
    for text in parts + pairs:
        sub = Post(post.feed, text, post.link, post.published, currency=post.currency, origin=post.origin)
        sub.price_sgd = price_sgd(text, cur)
        if sub.price_sgd is not None and one_way:
            sub.price_sgd *= 2
        if sub.price_sgd is not None and matches(sub, cfg) and _promo_price(sub, cfg):
            post.line = text + (" (one way, so about S$%.0f return)" % sub.price_sgd if one_way else "")
            return sub.price_sgd
    return None


ONE_WAY = re.compile(r"one[- ]way|单程|\b(?:Jetstar|Scoot|Air\s?Asia|VietJet|Cebu Pacific|Jeju Air|"
                     r"T'?way|Peach|Zipair|Batik|Firefly|Tigerair|Air Busan|Jin Air)\b", re.I)
RETURN = re.compile(r"\breturn\b|round[- ]?trip|\ball[- ]in\b|来回|往返", re.I)


def _promo_price(post: Post, cfg: dict) -> bool:
    """A sale post on your own route: worth a message only at promotion level,
    at least `bug_alerts.deal_max_ratio` (0.8) of the usual price for that
    city (`baseline_guess.per_person`)."""
    if post.price_sgd is None:
        return False
    guess = (cfg.get("baseline_guess") or {}).get("per_person") or {}
    _, right = _split(AIRLINE_NAMES.sub("", _route(post, cfg)))
    usual = [guess[d["code"]] for d in cfg.get("destinations", []) if d.get("code") in guess
             and _has(right, [d.get("name", ""), d.get("code", ""), *d.get("airports", [])])]
    if not usual:   # only a country named ("Singapore to Japan"): its cheapest city
        usual = [guess[d["code"]] for d in cfg.get("destinations", []) if d.get("code") in guess
                 and _has(right, [d.get("country", "")] + (["South Korea"] if d.get("country") == "Korea" else []))]
    if not usual:
        return False
    ratio = (cfg.get("bug_alerts") or {}).get("deal_max_ratio", 0.8)
    return post.price_sgd <= ratio * min(usual)


def classify(post: Post, cfg: dict) -> str | None:
    """deal, bug, premium or None (not for you). Sets post.mistake/premium/price_sgd."""
    opts = cfg.get("bug_alerts") or {}
    title = post.title
    text = f"{title} {post.summary[:300]}"
    post.premium = bool(PREMIUM_WORDS.search(title))
    # "82,100 Points + $378" is an award seat paid in points, not a S$378 fare.
    award = re.search(r"\d[\d,]*\s*k?\s*(?:points|pts|miles|avios)\b|\b(?:points|miles|avios)\s*\+"
                      r"|\baward\b|\bredemption\b|Spontaneous Escapes", title, re.I)
    post.price_sgd = None if award else price_sgd(title, post.currency or "USD")
    if post.price_sgd is None and not award and _split(title)[1]:
        # "Bangkok → Melbourne Business Class Flight Deal": the price is below it
        post.price_sgd = price_sgd(post.summary[:200], post.currency or "USD")
    # The summary only counts for a priced deal post: blog articles mention
    # "mistake fares" in passing all the time.
    post.mistake = bool(MISTAKE_WORDS.search(title)
                        or (post.price_sgd and MISTAKE_WORDS.search(post.summary[:300])))
    if not post.premium:
        price = _deal_line(post, cfg)
        if price is not None:
            post.price_sgd = price
            return "deal"
        if post.mistake and matches(post, cfg):
            return "deal"
        if matches(post, cfg):
            return None             # your route, but not at a promotion-level price
    if opts.get("enabled", True) is False or NOT_A_DEAL.search(title):
        return None
    origins, dests = _words(cfg)
    left, right = _split(AIRLINE_NAMES.sub("", _route(post, cfg)))
    text = AIRLINE_NAMES.sub("", text)
    one_way = bool(re.search(r"one[- ]way|单程", title, re.I))
    if post.premium:
        cap = opts.get("premium_max_sgd_oneway" if one_way else "premium_max_sgd",
                       900 if one_way else 1500)
        cheap = post.price_sgd is not None and post.price_sgd <= cap
        where = left if right else text
        if (post.mistake or cheap) and _has(where, origins + dests + ASIA_PACIFIC
                                            + list(opts.get("nearby", []))):
            return "premium"
        return None
    if post.mistake:
        where = left if right else text
        if _has(where, origins + list(opts.get("nearby", NEARBY))):
            return "bug"
    return None


def _fetch(url: str, timeout: float = 15) -> str:
    import requests
    r = requests.get(url, timeout=timeout, headers={"User-Agent": UA,
                                                     "Accept": "application/rss+xml, application/xml"})
    r.raise_for_status()
    return r.text


def check(hist: dict, cfg: dict, now: datetime | None = None, fetch=None) -> list[Post]:
    """New matching posts since last run. Remembers them in hist['feeds_seen']."""
    opts = cfg.get("deal_feeds") or {}
    if opts.get("enabled", True) is False:
        return []
    now = now or datetime.now(timezone.utc)
    fetch = fetch or _fetch
    seen = hist.setdefault("feeds_seen", {})
    for link, at in list(seen.items()):        # forget old ones
        try:
            if datetime.fromisoformat(at) < now - timedelta(days=KEEP_DAYS):
                del seen[link]
        except ValueError:
            del seen[link]
    max_age = timedelta(days=opts.get("max_age_days", 3))
    new = []
    for f in opts.get("feeds") or DEFAULT_FEEDS:
        try:
            if f.get("telegram"):
                body = fetch(f"https://t.me/s/{f['telegram']}")
                posts = parse_telegram(body, f["name"])
            else:
                body = fetch(f["url"])
                posts = parse(body, f["name"]) or parse_html(body, f["name"], f["url"])
        except Exception as e:  # noqa: BLE001 - a dead feed must not stop the run
            print(f"  deal feed {f['name']}: {type(e).__name__}: {str(e)[:80]}")
            continue
        print(f"  deal feed {f['name']}: {len(posts)} posts")
        if not posts:     # blocked, or the site changed: say what came back
            print(f"    nothing readable ({len(str(body)):,} characters, "
                  f"{str(body).count('<item')} <item>, {str(body).count('<entry')} <entry>); it starts: "
                  + re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(body)[:3000]))[:160])
        known = hist.setdefault("feeds_known", [])
        first = f["name"] not in known       # undated posts on a first read are old news
        if posts and first:
            known.append(f["name"])
        for p in posts:
            if p.link in seen or (p.published and p.published < now - max_age):
                continue
            if p.published is None and first:
                seen[p.link] = now.isoformat(timespec="minutes")
                continue
            p.currency = f.get("currency", "")
            p.origin = f.get("from", "")
            kind = classify(p, cfg)
            if kind is None or any(q.link == p.link for q in new):
                continue
            p.kind = kind
            new.append(p)
    # A burst (a new feed, a sale week) must not flood Telegram: bugs first.
    # Only what is sent is remembered; the rest goes out on the next runs.
    new.sort(key=lambda p: (not p.mistake, p.kind == "deal"))
    cap = int(opts.get("max_per_run", 6))
    if len(new) > cap:
        print(f"  deal feeds: {len(new)} posts for you, sending {cap} now, the rest next time")
    for p in new[:cap]:
        seen[p.link] = now.isoformat(timespec="minutes")
    return new[:cap]


def forget(hist: dict, posts: list[Post]) -> None:
    """Telegram failed: send these again next run."""
    for p in posts:
        hist.get("feeds_seen", {}).pop(p.link, None)


def format_post(p: Post) -> str:
    from . import currency as cur
    if p.kind == "premium":
        head = ("🐞💺 Business-class BUG fare" if p.mistake else "💺 Cheap business class")
    elif p.mistake:
        head = "🚨 Mistake fare spotted"
    else:
        head = "📣 Deal site"
    lines = [f"{head} ({p.feed})" + (" — act within hours" if p.mistake else ""),
             f"✈️ {p.title}"]
    if p.line and p.line != p.title:
        lines.append(f"🏷 {p.line}")
    if p.price_sgd and p.kind != "deal":
        shown = cur.from_myr(p.price_sgd * cur.MYR_PER_UNIT["SGD"])     # S$ -> your currency
        lines.append(f"💰 about {cur.fmt(shown)} as posted (rough conversion)")
    if p.published:
        lines.append(f"🕒 Posted {p.published.astimezone(timezone(timedelta(hours=8))):%a %d %b %H:%M} "
                     "(SG/MY time)")
    if p.summary:
        lines.append(p.summary[:200] + ("…" if len(p.summary) > 200 else ""))
    if p.kind == "deal":
        lines.append("Not checked by the scanner: see if the dates give you 7+ weekdays and good weather.")
    else:
        lines.append("Not checked by the scanner. It may be one-way or start in another city: "
                     "add the cost of getting there, and check the dates fit your leave.")
    if p.mistake or p.kind == "premium":
        lines.append("Bug fares: book exactly as the post says (some only work on one country's "
                     "site, in its currency), pay by credit card, and choose a refundable fare if "
                     "offered. Buy nothing non-refundable (flights to get there, hotels) until the "
                     "ticket number is issued and a few weeks have passed: airlines and agencies "
                     "often cancel bug fares.")
    lines.append(p.link)
    return "\n".join(lines)
