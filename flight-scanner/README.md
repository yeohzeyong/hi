# Family flight scanner: Japan & Korea from KL or Singapore

A personal flight-deal watcher for a family trip. It:

1. looks only at months when the weather is **comfortable, neither too cold
   nor too hot**;
2. looks only at **direct flights** from Kuala Lumpur (KUL) or Singapore (SIN);
3. works out what the **whole family really pays**: fares, budget-airline bags,
   meals and seats, and getting to Singapore;
4. builds a **price baseline** for every route and month: normal, cheap and
   promotion level;
5. messages you on Telegram **only when a trip is cheap AND worth it**, when an
   **airline promotion** starts, or when a possible **mistake fare** appears.

Destinations: Tokyo (NRT/HND), Osaka (KIX), Sapporo (CTS), Fukuoka, Seoul (ICN),
Busan and Jeju.

## When to go: the weather filter

Ideal daytime highs are about 17-23 °C. Months that are too cold, chilly, too
hot or in rainy season are **never scanned**, so their fares can never show up
as deals.

| | Jan | Feb | Mar | Apr | May | Jun | Jul | Aug | Sep | Oct | Nov | Dec |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Tokyo | cold | cold | chilly | ✅ | ✅ | rainy, warm | hot | hot | warm | ✅ | ✅ | chilly |
| Osaka / Kyoto | cold | cold | chilly | ✅ | ✅ (warm end) | hot | hot | hot | hot | ✅ | ✅ | chilly |
| Fukuoka | cold | cold | chilly | ✅ | ✅ | warm | hot | hot | hot | ✅ | ✅ | chilly |
| Sapporo | snow | snow | cold | cold | ✅ | ✅ | ✅ | warm | ✅ | ✅ cool | cold | snow |
| Seoul | freezing | freezing | cold | ✅ | ✅ | hot | monsoon | hot | borderline | ✅ | chilly | freezing |
| Busan / Jeju | cold | cold | chilly | ✅ | ✅ | humid | hot | hot | warm | ✅ | ✅ | cold |

* **Mid-April to May** and **October to mid-November** are good for every city.
  Late October to mid-November is the best overall: cool, autumn leaves, no
  typhoons.
* **June to September:** only Sapporo is comfortable.
* Trips that overlap busy periods (Golden Week, Chuseok, Chinese New Year, Hari
  Raya, MY/SG school holidays) are marked **SKIP**: crowded and dear.

## The price baseline: when is it cheap?

For each origin, city and month (for example *KUL → Seoul, Oct 2027*) the
scanner keeps the cheapest family total from every scan, in
`data/price_history.json`. From those prices it works out:

| | Meaning |
|---|---|
| **Normal** | the median price |
| **Cheap under** | in the cheapest 25% seen **and** at least 10% under normal |
| **Promo under** | in the cheapest 10% seen and at least 15% under normal, **or** 25%+ under normal |

Each threshold needs both conditions because a quarter of all prices are in
the cheapest 25% by definition, even when prices hardly move.

Until a route-month has 8 scans (about 2 days), the baseline is borrowed, from
the most reliable source available:

1. **history**: that route and month's own scans (high confidence)
2. **route**: the same route in other months, scaled for the season (medium)
3. **fare cache**: Travelpayouts' cheapest price per month, if you run
   `baseline --bootstrap` with a token (medium)
4. **guess**: rough figures in `config.yaml` → `baseline_guess` (low). A guess
   alone never triggers a plain BUY; only a promotion-level price does.

### Verdicts

Every trip gets one verdict:

| Verdict | When | Telegram? |
|---|---|---|
| **BUY NOW** | promotion-level price on a valuable trip | ✅ |
| **BUY** | cheap price on a valuable trip | ✅ |
| **BUY SOON** | normal price, under 60 days to departure (fares usually climb) | ✅ |
| **WAIT** | normal price, still months away: hold out for a promotion | weekly digest only |
| **SKIP** | not worth it: weather, a busy period, or not direct | no |

A **valuable** trip has comfort ≥ 80/100 after busy-period penalties, no busy
period, and direct flights.

Extra alerts:
* 🔥 **Promotion spotted**: one airline is 20%+ under normal on 3+ routes or
  months in the same scan. Sales usually last only a few days.
* 🚨 **Possible mistake fare**: 40%+ under normal. This alerts even above your
  budget cap; book fast, before paying for hotels.
* ⚠️ **Scanner broken**: Google Flights stopped answering. Sent once, plus
  a ✅ when it works again.
* 🗓️ **Weekly digest** on Sunday morning: the best trip per city, its trend
  vs last week, and any sale season coming up (MATTA Fair, NATAS, 11.11 / 12.12).

The same trip is never announced twice, and the same route and month at most
once a week, unless the price drops another 5%.

## Where prices come from

| Source | What | Key needed |
|---|---|---|
| **Google Flights** via [fast-flights](https://github.com/AWeirdDev/flights) | Live prices for your exact party (children priced properly), direct only, self-transfer itineraries hidden | none |
| **Travelpayouts** (Aviasales data API) | Cached prices other travellers found recently; one request covers a whole month | free token |
| **Demo** | made-up prices that move between runs, with occasional fake sales | none |

`source: auto` (the default):
* **Without a token**, Google Flights tries 2 date pairs per city, origin and
  month on each run, and different dates each run. Every 6 hours that adds
  up to good coverage of the month within a week or two.
* **With a token**, the fare cache first finds the cheap dates for every month,
  then Google Flights re-prices the best 15 live for your family.

## Quick start

```bash
cd flight-scanner
pip install -r requirements-scan.txt         # includes the Google Flights scraper
python -m flightscan seasons                 # weather guide
python -m flightscan scan                    # live prices, ranked, with verdicts
python -m flightscan baseline                # normal / cheap / promo per route-month
python -m flightscan watch                   # scan + update baseline + alerts
python -m flightscan watch --every 360       # keep doing it every 6 hours on your PC
```

To try everything offline with made-up prices, add `--demo`. Useful options:
`--months 2027-10 2027-11`, `--cities TYO SEL`, `--origins KUL`,
`--adults 2 --children 1`, and `--allow-stops` to include one-stop flights.

Every scan writes `output/report.html`, which contains:
* the weather heatmap;
* the top trips, with a verdict and the reason for each;
* the **price baseline** table, with a gauge showing where today's price sits
  and a trend line;
* the cheapest family total per city per month.

## Run it automatically on GitHub (every 6 hours)

`.github/workflows/flight-scanner.yml` already does this. Your computer can stay off.

1. **Settings → Secrets and variables → Actions**:
   * `FLIGHT_TELEGRAM_BOT_TOKEN` and `FLIGHT_TELEGRAM_CHAT_ID`: a Telegram bot
     just for flights (make one with @BotFather; get your chat ID from
     @userinfobot). Without them, the scanner uses the auction tracker's
     `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`, so alerts come from that bot.
   * Optional: `TRAVELPAYOUTS_TOKEN` (free from travelpayouts.com → Tools → API).
     It checks more dates per run and lets you run
     `python -m flightscan baseline --bootstrap` to get a baseline on day one.
2. Merge to the default branch. GitHub only runs schedules from there.
3. **Actions → Flight scanner → Run workflow** runs a scan straight away. Tick
   "digest" to get the weekly summary too.

The workflow saves the price history back to the repo after each run. That
saved history *is* the baseline, so it gets better every day.

## Tuning: `config.yaml`

| Setting | What it does |
|---|---|
| `party` | adults, children, infants |
| `origins.SIN.extra_cost_per_person` | cost of getting from KL to Changi; set 0 if you live in SG/JB |
| `search.max_transfers` | 0 = direct only (default) |
| `search.nights_min / nights_max` | trip length (default 6-11 nights) |
| `alerts.cheap_min_under`, `promo_min_under`, `promo_pct_min_under` | how cheap counts as cheap or as a promotion |
| `alerts.min_comfort_buy` | how good the weather must be before a BUY |
| `alerts.budget_family_total` | never alert above this (except mistake fares) |
| `google.departure_hours` | e.g. `[7, 22]` to skip red-eye flights with kids |
| `google.dates_per_route_month` | more dates per run = faster coverage, more risk of being blocked |
| `baseline_guess`, `season_price_factor` | the starting guess, until real prices exist |
| `peaks`, `sale_calendar` | busy periods to avoid, and sale seasons to watch (approximate: check the dates) |

## What this borrows from other open-source projects

I read these GitHub projects before building this:

| Project | Idea used here |
|---|---|
| [AWeirdDev/flights](https://github.com/AWeirdDev/flights) (fast-flights, 2k★) | Google Flights prices without an API key; family passengers; hiding self-transfer itineraries |
| [sportiz91/flight-digests](https://github.com/sportiz91/flight-digests) | GitHub Actions + Telegram with price history committed to the repo. **Split jobs:** the scraper runs in a job that holds no secrets, and the job with the Telegram token never installs it. Versions pinned. |
| [nikosklms/FareBot](https://github.com/nikosklms/FareBot) | Polite request pacing with backoff (1 → 15 min) when rate-limited; a health check that reports once when the scraper breaks and once when it is fixed; checks no more often than every 6 hours |
| [brunoteixeiralc/bsb_track_price](https://github.com/brunoteixeiralc/bsb_track_price) | Anti-spam (re-alert only on a further drop); a statistical **mistake-fare detector** that overrides the budget cap; buy / wait verdicts; a weekly report |
| [affromero/flight-finder](https://github.com/affromero/flight-finder) | A chain of price sources (cheap cache first, then live re-pricing); price evolution charts |

What none of them had, and this one adds:
* a **weather comfort filter**;
* **true family cost** across budget and full-service airlines;
* a **promotion detector** that spots one airline cheap on many routes at once;
* a "**cheap AND valuable**" rule before anything says BUY.

## Limits: read before booking

* Google Flights has no official API. fast-flights reads the public page, so
  if Google changes it, scans come back empty until fast-flights is updated
  (`pip install -U fast-flights`, then update the pin in
  `requirements-scan.txt`). The health alert tells you when this happens.
* fast-flights 3.1.0 needs `typing_extensions` but does not declare it, so
  `requirements-scan.txt` pins it.
* Google Flights only shows the outbound flights on the first page, so the
  return flight's stops are assumed to match. Direct-only searches avoid most
  of the doubt.
* The baseline is only as good as the history behind it. Give it a week or
  two before trusting plain BUY signals; promotion-level drops are clear
  sooner.
* Weather figures are long-term averages, not forecasts. The 2027 holiday and
  sale dates in `config.yaml` are approximate.
* **Always confirm the total on the airline's site for the whole family before
  paying.**

## Moving this into its own repository

Everything lives in `flight-scanner/` and the workflow file. To move it:

1. Copy the folder's contents to the root of the new repo.
2. Copy `.github/workflows/flight-scanner.yml` and delete its two
   `defaults: run: working-directory` blocks.
3. Change the `flight-scanner/output/...` paths in it to `output/...`.
