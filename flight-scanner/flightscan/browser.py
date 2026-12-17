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
        rpc, calls, all_calls = [], [], []
        page.on("request", lambda req: all_calls.append(req.url))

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
            try:
                info["text"] = " ".join(page.inner_text("body").split())[:500]
            except Exception:  # noqa: BLE001
                info["text"] = ""
            info["all_calls"] = len(all_calls)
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


def _fields(tfs: str) -> str:
    """A protobuf, printed as {field: value} for the probe log."""
    import base64
    b = base64.urlsafe_b64decode(tfs + "=" * (-len(tfs) % 4))

    def varint(i):
        v = sh = 0
        while True:
            c = b[i]
            i += 1
            v |= (c & 0x7F) << sh
            sh += 7
            if not c & 0x80:
                return v, i

    def walk(i, end):
        parts = []
        while i < end:
            key, i = varint(i)
            f, w = key >> 3, key & 7
            if w == 0:
                v, i = varint(i)
                parts.append(f"{f}:{v}")
            elif w == 2:
                n, i = varint(i)
                sub = b[i:i + n]
                text = sub.decode("utf-8", "replace")
                parts.append(f"{f}:{text!r}" if text.isprintable() and n < 20
                             else f"{f}:{{{walk(i, i + n)}}}")
                i += n
            else:
                parts.append(f"{f}:wire{w}")
                break
        return " ".join(parts)
    try:
        return walk(0, len(b))
    except Exception as e:  # noqa: BLE001
        return f"(unreadable: {e})"


def probe(days_ahead: int = 45) -> int:
    """python -m flightscan probe --browser: can a real Chrome read Google here?"""
    from datetime import date, timedelta

    from .providers import google_tfs, google_url

    dep = date.today() + timedelta(days=days_ahead)
    ret = dep + timedelta(days=7)
    print(f"Browser probe: {dep} → {ret}")
    b = Browser()
    try:
        from urllib.parse import quote
        tries = [(f"q= KUL-NRT", "https://www.google.com/travel/flights?hl=en&curr=MYR&q="
                  + quote(f"Flights to NRT from KUL on {dep} through {ret}")),
                 (f"q= KUL-TPE nonstop", "https://www.google.com/travel/flights?hl=en&curr=MYR&q="
                  + quote(f"Nonstop flights to TPE from KUL on {dep} through {ret}")),
                 ("q= KUL-NRT on google.com.my", "https://www.google.com.my/travel/flights?hl=en&gl=MY&q="
                  + quote(f"Flights to NRT from KUL on {dep} through {ret}")),
                 ("tfs KUL-NRT", google_url(google_tfs([(dep.isoformat(), "KUL", "NRT"),
                                                        (ret.isoformat(), "NRT", "KUL")])))]
        for dest, url in tries:
            kw = ""
            try:
                r = b.search(url)
            except Exception as e:  # noqa: BLE001
                print(f"- {dest}: {type(e).__name__}: {str(e)[:150]}")
                continue
            rpc = r["rpc_flights"]
            pagef = r["page_flights"]
            print(f"- {dest}: {r['seconds']}s · title {r.get('title', '')[:50]!r}")
            print(f"    final url {r.get('final_url', '')[:400]}")
            m = re.search(r"tfs=([A-Za-z0-9_-]+)", r.get("final_url", ""))
            if m:
                print("    Google's own tfs fields: " + _fields(m.group(1)))
            print(f"    calls: {', '.join(r.get('calls', [])) or 'none'} ({r.get('all_calls')} requests in all)")
            print(f"    on screen: {r.get('text', '')[:500]}")
            print(f"    from GetShoppingResults: {len(rpc)} flights"
                  + (f", cheapest {min(f.price for f in rpc)}, direct {sum(len(f.flights) == 1 for f in rpc)}"
                     if rpc else ""))
            print(f"    from the page's ds:1: "
                  + (f"{len(pagef)} flights" if isinstance(pagef, list) else pagef))
            print(f"    on screen: {len(r['labels'])} price labels, prices {r['screen_prices'][:8]}")
            for x in r["labels"][:2]:
                print(f"      e.g. {x[:220]}")
        r = form_search(b, "KUL", "NRT", dep, ret)
        print(f"- form KUL-NRT: {r['seconds']}s · {' · '.join(r['steps'])}")
        print(f"    calls: {', '.join(r['calls']) or 'none'}")
        print(f"    flights from GetShoppingResults: {len(r['flights'])}"
              + (f", cheapest {min(f.price for f in r['flights'])}" if r["flights"] else ""))
        print(f"    on screen: {len(r['labels'])} price labels; {r['text']}")
        for x in r["labels"][:2]:
            print(f"      e.g. {x[:220]}")
    finally:
        b.close()
    return 0


def form_search(b: "Browser", frm: str, to: str, dep, ret) -> dict:
    """Search through Google's own form, as a person would."""
    from .providers import google_rows
    page = b._ctx.new_page()
    rpc, calls, steps = [], [], []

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
                steps.append("shopping answer: " + body[:300].replace("\n", " "))
    page.on("response", on_response)
    t0 = time.time()
    try:
        page.goto("https://www.google.com/travel/flights?hl=en&curr=MYR", wait_until="domcontentloaded")
        page.wait_for_timeout(2000)
        for label, code in (("Where from?", frm), ("Where to?", to)):
            box = page.get_by_role("combobox", name=re.compile(label.replace("?", r"\?"))).first
            box.click()
            page.keyboard.press("Control+A")
            page.keyboard.type(code, delay=80)
            page.wait_for_timeout(1500)
            option = page.locator(f"li[role=option]:visible:has-text('{code}')").first
            steps.append(f"{label} options {page.locator('li[role=option]:visible').count()}")
            try:
                option.click(timeout=5000)
            except Exception:  # noqa: BLE001
                page.keyboard.press("Enter")
                steps.append("(Enter)")
            page.wait_for_timeout(800)
        page.get_by_role("textbox", name=re.compile("Departure")).first.click()
        page.wait_for_timeout(1000)
        for name, day in (("Departure", dep), ("Return", ret)):
            field = page.get_by_role("textbox", name=re.compile(name)).last
            field.click()
            page.keyboard.press("Control+A")
            page.keyboard.type(day.strftime("%a, %b %-d, %Y"), delay=40)
            page.keyboard.press("Enter")
            page.wait_for_timeout(600)
        done = page.get_by_role("button", name=re.compile("^Done")).last
        if done.count():
            done.click()
            steps.append("dates done")
        page.wait_for_timeout(800)
        page.get_by_role("button", name=re.compile("^Search")).first.click()
        steps.append("search clicked")
        page.wait_for_timeout(9000)
        steps.append("url " + page.url[:200])
        labels = page.eval_on_selector_all(
            "[aria-label*='Malaysian ringgit']", "els => els.map(e => e.getAttribute('aria-label'))")
        text = " ".join(page.inner_text("body").split())[:400]
    except Exception as e:  # noqa: BLE001
        steps.append(f"stopped: {type(e).__name__}: {str(e)[:160]}")
        labels, text = [], ""
        try:
            text = " ".join(page.inner_text("body").split())[:400]
        except Exception:  # noqa: BLE001
            pass
    finally:
        secs = round(time.time() - t0, 1)
    flights = [f for p in rpc for f in google_rows(p)]
    page.close()
    return {"steps": steps, "calls": calls, "flights": flights, "labels": [x for x in labels if x],
            "text": text, "seconds": secs}
