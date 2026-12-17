"""Google Flights through a real (headless) Chrome.

Since 16 Dec 2026 Google serves no results to plain HTTP clients: the search
page comes back as its home page, a bot check, or a shell that loads the
flights afterwards with JavaScript (GetShoppingResults, signed by the page's
own script). A browser runs that script, so the results arrive as they do
for a person. Three ways to read them, most robust first:

1. the GetShoppingResults answer the page fetches (same rows as ds:1);
2. a ds:1 block in the rendered page, if Google still inlines one;
3. the flight list on screen (aria-labels with the price).

Needs `pip install playwright` and `python -m playwright install chromium`.
"""

from __future__ import annotations

import json
import re
import time


def batch_payloads(text: str) -> list:
    """The inner JSON of each `wrb.fr` row in a batchexecute answer
    (`)]}'` then length-prefixed JSON chunks)."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("["):
            continue
        try:
            chunk = json.loads(line)
        except ValueError:
            continue
        for row in chunk if isinstance(chunk, list) else []:
            if isinstance(row, list) and len(row) > 2 and row[0] == "wrb.fr" and isinstance(row[2], str):
                try:
                    out.append(json.loads(row[2]))
                except ValueError:
                    pass
    return out


PRICE_LABEL = re.compile(r"From ([\d,]+) Malaysian ringgit", re.I)


class Browser:
    """One Chrome for a whole run; each search opens a fresh page."""

    def __init__(self, headless: bool = True, timeout: float = 30):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=headless, args=["--disable-blink-features=AutomationControlled"])
        self._ctx = self._browser.new_context(
            locale="en-US", timezone_id="Asia/Kuala_Lumpur",
            viewport={"width": 1366, "height": 900},
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"))
        self.timeout = timeout

    def close(self):
        for f in (self._ctx.close, self._browser.close, self._pw.stop):
            try:
                f()
            except Exception:  # noqa: BLE001
                pass

    def search(self, url: str) -> dict:
        """Open a search link; return what could be read from it."""
        from .providers import google_rows, parse_google

        page = self._ctx.new_page()
        rpc, calls = [], []

        def on_response(res):
            if "FlightsFrontendService" in res.url:
                name = res.url.split("FlightsFrontendService/")[-1].split("?")[0]
                try:
                    body = res.text()
                except Exception:  # noqa: BLE001
                    body = ""
                calls.append(f"{name} {res.status} {len(body):,}")
                if name.startswith("GetShoppingResults"):
                    rpc.extend(batch_payloads(body))
        page.on("response", on_response)
        t0 = time.time()
        info = {"url": url}
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=self.timeout * 1000)
            try:   # the flight list, or give up after the timeout
                page.wait_for_selector("li [aria-label*='Malaysian ringgit'], [role=main] li",
                                       timeout=self.timeout * 1000)
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(1500)
            html = page.content()
            info["title"] = page.title()
            info["final_url"] = page.url
            info["calls"] = calls
            flights = []
            for payload in rpc:
                flights += google_rows(payload)
            info["rpc_flights"] = flights
            try:
                info["page_flights"] = parse_google(html)
            except Exception as e:  # noqa: BLE001
                info["page_flights"] = f"{type(e).__name__}: {e}"[:80]
            labels = page.eval_on_selector_all(
                "[aria-label*='Malaysian ringgit']", "els => els.map(e => e.getAttribute('aria-label'))")
            info["labels"] = [x for x in labels if x]
            info["screen_prices"] = sorted({int(m.group(1).replace(",", ""))
                                            for x in info["labels"] for m in [PRICE_LABEL.search(x)] if m})
        finally:
            info["seconds"] = round(time.time() - t0, 1)
            page.close()
        return info


def probe(days_ahead: int = 45) -> int:
    """python -m flightscan probe --browser: can a real Chrome read Google here?"""
    from datetime import date, timedelta

    from .providers import google_tfs, google_url

    dep = date.today() + timedelta(days=days_ahead)
    ret = dep + timedelta(days=7)
    print(f"Browser probe: {dep} → {ret}")
    b = Browser()
    try:
        for dest, kw in (("NRT", {}), ("TPE", {"adults": 2, "children": 2, "max_stops": 0}),
                         ("ICN", {"max_stops": 0})):
            url = google_url(google_tfs([(dep.isoformat(), "KUL", dest), (ret.isoformat(), dest, "KUL")], **kw))
            try:
                r = b.search(url)
            except Exception as e:  # noqa: BLE001
                print(f"- KUL-{dest}: {type(e).__name__}: {str(e)[:150]}")
                continue
            rpc = r["rpc_flights"]
            pagef = r["page_flights"]
            print(f"- KUL-{dest} {kw or ''}: {r['seconds']}s · title {r.get('title', '')[:50]!r}")
            print(f"    final url {r.get('final_url', '')[:110]}")
            print(f"    calls: {', '.join(r.get('calls', [])) or 'none'}")
            print(f"    from GetShoppingResults: {len(rpc)} flights"
                  + (f", cheapest {min(f.price for f in rpc)}, direct {sum(len(f.flights) == 1 for f in rpc)}"
                     if rpc else ""))
            print(f"    from the page's ds:1: "
                  + (f"{len(pagef)} flights" if isinstance(pagef, list) else pagef))
            print(f"    on screen: {len(r['labels'])} price labels, prices {r['screen_prices'][:8]}")
            for x in r["labels"][:2]:
                print(f"      e.g. {x[:220]}")
    finally:
        b.close()
    return 0
