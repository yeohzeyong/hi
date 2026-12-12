"""Watch deal sites for mistake fares and flash sales.

Sites such as Secret Flying post mistake fares within minutes of finding them,
often before any price cache sees them. They publish RSS feeds. Each run reads
those feeds and alerts on posts that:

* leave from one of your origins (Kuala Lumpur or Singapore),
* go to one of your countries or cities (Japan, Korea, Taiwan, Australia, Tokyo, ...),
* are recent (posted within `max_age_days`), and
* were not alerted before (remembered in the price history for 30 days).

A post that says "error fare" or "mistake fare" is marked as one. Feed posts
are not filtered by weather or leave: check the dates yourself.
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
MISTAKE_WORDS = re.compile(r"\b(error|mistake|glitch)\s+fares?\b|\bprice\s+glitch\b", re.I)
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


def parse(xml: str, feed: str) -> list[Post]:
    """RSS 2.0 or Atom to posts. Bad XML gives no posts."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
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


def matches(post: Post, cfg: dict) -> bool:
    """From one of my origins to one of my destinations.

    Deal titles read "Kuala Lumpur, Malaysia to Tokyo, Japan for only $199
    roundtrip" or "Non-stop from Singapore to Taipei, Taiwan ...". The origin
    must come before " to " and the destination after it, so "Tokyo to
    Singapore" (the wrong way round) does not count."""
    origins, dests = _words(cfg)
    if re.search(r"one[- ]way", post.title, re.I) and not re.search(r"round[- ]?trip|return", post.title, re.I):
        return False                                # you want a return ticket
    title = re.sub(r"Singapore Airlines|Malaysia Airlines", "", post.title, flags=re.I)
    parts = re.split(r"\s+(?:to|–|-|→)\s+", title, maxsplit=1)
    if len(parts) != 2:
        return False
    left, right = parts
    right = re.split(r"\s+for\s+", right, maxsplit=1)[0]       # drop "for only $199 ..."
    return _has(left, origins) and _has(right, dests)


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
            body = fetch(f["url"])
            posts = parse(body, f["name"]) or parse_html(body, f["name"], f["url"])
        except Exception as e:  # noqa: BLE001 - a dead feed must not stop the run
            print(f"  deal feed {f['name']}: {type(e).__name__}: {str(e)[:80]}")
            continue
        print(f"  deal feed {f['name']}: {len(posts)} posts")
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
            if not matches(p, cfg):
                continue
            p.mistake = bool(MISTAKE_WORDS.search(p.title))
            seen[p.link] = now.isoformat(timespec="minutes")
            new.append(p)
    return new


def format_post(p: Post) -> str:
    head = "🚨 Mistake fare spotted" if p.mistake else "📣 Deal site"
    lines = [f"{head} ({p.feed})" + (" — act within hours" if p.mistake else ""),
             f"✈️ {p.title}"]
    if p.published:
        lines.append(f"🕒 Posted {p.published.astimezone(timezone(timedelta(hours=8))):%a %d %b %H:%M} "
                     "(SG/MY time)")
    if p.summary:
        lines.append(p.summary[:200] + ("…" if len(p.summary) > 200 else ""))
    lines.append("Not checked by the scanner: see if the dates give you 7+ weekdays and good weather.")
    if p.mistake:
        lines.append("Book on the airline's own site if it shows the same price, pay by credit card, "
                     "and don't book hotels or other non-refundable things until the ticket is issued: "
                     "airlines sometimes cancel mistake fares.")
    lines.append(p.link)
    return "\n".join(lines)
