# Family flight scanner: Japan & Korea from KL or Singapore

Finds family flights to **Japan or Korea** in months when the weather is
**comfortable: not too cold and not too hot**. It ranks the trips by what the
whole family really pays, and it can keep scanning and **send a Telegram alert
when a cheap flight appears**.

* **Origins:** Kuala Lumpur (KUL) and Singapore (SIN). Singapore adds the cost
  of getting there from KL (coach plus maybe a hotel night).
* **Destinations:** Tokyo, Osaka, Sapporo, Fukuoka, Seoul, Busan and Jeju
  (any airport in each city).
* **Weather first:** each city-month gets a comfort score: daytime highs of about
  17-23 °C are ideal. A month that is too cold, chilly, too hot or in rainy
  season is **never scanned**, so its fares can never show up as a "deal".
* **True family cost:** budget airlines (AirAsia X, Scoot...) charge children the
  full fare and charge extra for bags, meals and seats. The scanner adds all of
  that before comparing them with full-service airlines (MAS, SIA, JAL...),
  where children pay about 75% and bags are included.
* **Busy periods:** Golden Week, Chuseok, Chinese New Year, Hari Raya and
  school holidays are flagged and lose points.

## Which months pass the weather test

| | Jan | Feb | Mar | Apr | May | Jun | Jul | Aug | Sep | Oct | Nov | Dec |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Tokyo | cold | cold | chilly | ✅ | ✅ | rainy, warm | hot | hot | warm | ✅ | ✅ | chilly |
| Osaka / Kyoto | cold | cold | chilly | ✅ | ✅ (warm end) | hot | hot | hot | hot | ✅ | ✅ | chilly |
| Fukuoka | cold | cold | chilly | ✅ | ✅ | warm | hot | hot | hot | ✅ | ✅ | chilly |
| Sapporo | snow | snow | cold | cold | ✅ | ✅ | ✅ | warm | ✅ | ✅ cool | cold | snow |
| Seoul | freezing | freezing | cold | ✅ | ✅ | hot | monsoon | hot | borderline | ✅ | chilly | freezing |
| Busan / Jeju | cold | cold | chilly | ✅ | ✅ | humid | hot | hot | warm | ✅ | ✅ | cold |

**The short version:**
* **Mid-April to May** and **October to mid-November** are the sweet spots
  for every city.
* **Best overall:** late October to mid-November. It is cool, the autumn leaves
  are out, and you miss both the typhoons and the cherry-blossom crowds.
* **Cheaper shoulder:** May, except Japan's Golden Week (29 Apr to 5 May).
* **June to September:** only Sapporo is comfortable. The rest is rainy
  season or 30 °C+ heat.
* **December to March:** too cold, unless you want snow.

Run `python -m flightscan seasons` to see the scores.

## Quick start

```bash
cd flight-scanner
pip install -r requirements.txt
python -m flightscan seasons              # weather guide, no prices
python -m flightscan scan --demo          # try it with made-up prices
```

For **real prices**, get a free API token at <https://www.travelpayouts.com/>
(sign up, then Tools → API → copy the token):

```bash
export TRAVELPAYOUTS_TOKEN=your_token
python -m flightscan scan                          # next 12 months, both origins
python -m flightscan scan --months 2027-10 2027-11 --cities TYO OSA
python -m flightscan scan --adults 2 --children 1
```

You get a ranked table in the terminal and `output/report.html`: a weather
heatmap, the top trips, and the cheapest family total per city per month.
Each trip has a **Google Flights** link to confirm the exact price for your
whole family before you book.

## Scan constantly and get alerts

`watch` scans, saves prices to `data/price_history.json` and alerts when a
trip in a comfortable month:

* costs **at or under your budget** (`alerts.budget_family_total`, default RM 6,000 all-in), or
* is **15% below its usual price** for that route and month, or
* is a **new lowest price** for that route and month.

The usual and lowest prices need at least 4 scans first, about half a day of
history. Each trip is announced once; you hear about it again only if it gets
another 5% cheaper.

### Option A: GitHub runs it every 3 hours (recommended)

`.github/workflows/flight-scanner.yml` already does this. Your computer does not
need to stay on.

1. Repository → **Settings → Secrets and variables → Actions → New repository secret**:
   * `TRAVELPAYOUTS_TOKEN`: your Travelpayouts token
   * `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`: the auction tracker already uses
     these, so alerts come from the same bot. To send flight alerts to another
     chat (a family group, for example), also add `FLIGHT_TELEGRAM_CHAT_ID`.
2. Merge to the default branch. GitHub only runs schedules from there.
3. **Actions → Flight scanner → Run workflow** runs a scan straight away.

### Option B: your own PC

```bash
python -m flightscan watch --every 180    # scan every 3 hours, forever
```

Without Telegram secrets, alerts are printed to the terminal.

## Tuning: `config.yaml`

| Setting | What it does |
|---|---|
| `party` | adults, children, infants, and the child fare on each kind of airline |
| `origins.SIN.extra_cost_per_person` | cost of getting from KL to Changi; set 0 if you live in SG/JB |
| `search.nights_min / nights_max` | trip length (default 6-11 nights) |
| `search.max_transfers` | 0 = direct flights only |
| `search.min_weather_score` | raise to be stricter about weather |
| `weights` | price vs comfort vs convenience (default 45 / 40 / 15) |
| `budget_extras_per_person` | what bags, meals and seats really cost you |
| `peaks` | busy periods to avoid (approximate: check the official calendars) |
| `alerts` | budget and alert thresholds |

## Limits: read before booking

* Prices come from the Aviasales cache: fares other travellers found in the
  last few days. They are good for spotting cheap months, but they are not
  live and not for your exact party. **Always confirm on Google Flights or the
  airline before paying.**
* The cache is searched one calendar month at a time, so a trip that leaves
  late in one month and returns in the next can be missed.
* Weather figures are approximate long-term averages, not forecasts.
* Holiday dates for 2027 (Hari Raya, school holidays) are approximate.

## Moving this into its own repository

Everything lives in `flight-scanner/` and the workflow file. To split it out:

1. Copy the folder's contents to the root of the new repo.
2. Copy `.github/workflows/flight-scanner.yml`, then delete its
   `defaults: run: working-directory` block and change
   `flight-scanner/output/report.html` to `output/report.html`.
