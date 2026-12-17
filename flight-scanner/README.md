# Flight scanner: Japan, Korea, Taiwan, Beijing & Australia from KL or Singapore

A personal flight-deal watcher. It looks for the **cheapest return ticket
per person, direct**, from Kuala Lumpur (KUL) or Singapore (SIN), on dates
that fit your leave, in months with good weather, and messages you on
Telegram when one is cheap. All prices are in **Singapore dollars (S$)**
(`currency` in `config.yaml`).

Destinations: Tokyo (NRT/HND), Osaka (KIX), Sapporo (CTS), Fukuoka, Seoul (ICN),
Busan, Jeju, Taipei (TPE), Kaohsiung (KHH), Beijing (PEK/PKX), and in **Australia**: Sydney,
Melbourne, Brisbane, Perth, Gold Coast and Adelaide.

## The rules, in one place

| Rule | Setting in `config.yaml` |
|---|---|
| Price = one adult, return, direct, ticket only (no bags, no hotel) | `party`, `search.max_transfers: 0` |
| Cheapest return combination: two direct one-way tickets (say Scoot out, AirAsia back) count when together they cost less than any return ticket for those dates | `search.combine_one_ways` |
| Good weather only: months that are too cold, too hot or rainy are never searched | `search.min_weather_score` |
| Dates must fit your leave: at least 7 weekdays away, at most 7 days of leave. Public holidays (Singapore) need no leave | `trip.weekdays`, `trip.max_leave_days`, `public_holidays` |
| Cheapest first. Trips within S$15 of each other: both weekends first, then a public holiday inside, then dates clear of Malaysian school and public holidays, then better weather | `weights.mode: price`, `weights.prefer_within` |
| Malaysian school holidays (Group B: KL, Selangor) 🏫 and Malaysian public holidays 🇲🇾 are marked: flights from KL are busier and dearer then. They don't change the leave count (that uses Singapore's public holidays) | `peaks` (`kind: school`), `malaysia_public_holidays` |
| Super good deals only: 30%+ under the normal price (or in the cheapest 10% seen and 20%+ under), a steal price, or a mistake fare. Never merely cheap | `alerts.only_best`, `alerts.promo_min_under` |
| Deal sites and blogs are read every run for mistake fares from KUL/SIN, bug fares from nearby, and cheap or bugged business class in Asia-Pacific | `deal_feeds`, `bug_alerts` |

With 7 weekdays and 7 days of leave, typical trips are:
* **Sat → Tue 11 days later**, or **Thu → Sun**: both weekends, 7 days of leave;
* **Mon → Tue next week**: 9 days, one weekend, 7 days of leave (often cheaper:
  midweek flights);
* any of these with a **public holiday inside**: one day less leave, or one day longer.

Example message:

```
🔥 BUY NOW: promotion price
✈️ KUL → Taipei, Taiwan
Sat 20 Mar – Tue 30 Mar 2027 (10 nights)
🗓️ 11 days, 6 days of leave, both weekends, 🎉 Good Friday
AirAsia X (budget), direct
💰 S$190 per person, return, direct
📊 Normal S$330 · cheap under S$290 · promo under S$231
[ ✈️ Check & track on Google Flights ]
```

Want a whole-family total instead? Set `party` to your family and turn on
`budget_extras_per_person`, `budget_checked_bags` and `estimate_ground_costs`
(hotel + daily spending), and `weights.mode: value`.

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
| Taipei | ✅ drizzly | ✅ | ✅ | warm | plum rain | plum rain, hot | hot, typhoons | hot, typhoons | hot | warm | ✅ | ✅ |
| Kaohsiung | ✅ dry, sunny | ✅ | warm | hot | hot | rainy | hot | typhoons | hot | hot | hot | ✅ |
| Beijing | freezing | freezing | cold, dust | ✅ blossoms | warm | hot | hot, storms | hot, rainy | borderline | ✅ golden autumn | cold | freezing |
| Sydney | hot | hot, humid | warm | ✅ | ✅ | ✅ | ✅ cool | ✅ | ✅ | ✅ | ✅ jacarandas | warm |
| Melbourne | hot spells | hot spells | ✅ | ✅ | ✅ | chilly | chilly | chilly | ✅ | ✅ | ✅ | ✅ |
| Brisbane / Gold Coast | hot, storms | hot, wet | hot, wet | warm | ✅ | ✅ | ✅ | ✅ | ✅ (Gold Coast) | warm | hot | hot |
| Perth | hot | hot | hot | warm | ✅ | ✅ wet | ✅ wet | ✅ | ✅ wildflowers | ✅ | warm | hot |
| Adelaide | hot | hot | warm | ✅ | ✅ | ✅ | cool | ✅ | ✅ | ✅ | warm | hot |

* **Mid-April to May** and **October to mid-November** are good for every city.
  Late October to mid-November is the best overall: cool, autumn leaves, no
  typhoons.
* **June to September:** only Sapporo is comfortable.
* **Australia is the other way round** (southern hemisphere): autumn (Mar–May)
  and spring (Sep–Nov) everywhere, Brisbane and the Gold Coast in winter
  (Jun–Aug). Its summer (Dec–Feb) is too hot, and also its school holidays.
* **Taiwan fills the gap: November to March**, when Japan and Korea are cold.
  The December school break and Chinese New Year fit here. Taiwan is also
  much cheaper on the ground (hotels, food, transport) than Tokyo or Seoul.
* Trips that overlap big busy periods (Golden Week, Chuseok, Chinese New
  Year) are marked **SKIP**: crowded and dear. Malaysian school holidays only
  cost a few comfort points and a 🏫 mark.

## The price baseline: when is it cheap?

For each origin, city and month (for example *KUL → Seoul, Oct 2027*) the
scanner keeps the cheapest family total from every scan, in
`data/price_history.json`. From those prices it works out:

| | Meaning |
|---|---|
| **Normal** | the median price |
| **Cheap under** | in the cheapest 25% seen **and** at least 10% under normal |
| **Promo under** | in the cheapest 10% seen and at least 20% under normal, **or** 30%+ under normal |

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

### Waiting for the best deal (`alerts.only_best: true`, the default)

You said you are happy to wait, so the scanner stays quiet on fares that are
merely cheap (BUY, BUY SOON). It messages only on:

1. **Promotion-level prices** (BUY NOW), and only once that route and month
   has at least `alerts.min_samples` (8) real scans behind it, about 16 hours.
   The starting guess is never trusted enough to shout "promotion".
2. **Mistake fares**, two ways:
   * 40%+ under the route-month's normal price; or, **from the very first
     scan**, 40%+ under the median of the other dates in that month seen in
     the same scan (the fare cache returns a whole month, so a lone S$120
     fare among S$300 ones stands out at once);
   * **deal-site posts**: mistake fares and flash sales on deal sites, posted
     within minutes. Posts from Kuala Lumpur or Singapore to your cities or
     countries, from the last 3 days, return tickets only, are forwarded once
     each. Not checked for weather or leave, so check the dates.
   * **bug fares beyond your routes** (see [Bug fares](#bug-fares-mistake-fares)):
     economy bugs from KUL/SIN or nearby to anywhere, and cheap or bugged
     business class starting anywhere in Asia-Pacific.
3. **Steal prices**, from the very first scan: a fixed price per country
   (`alerts.steal_price_per_person`: Japan S$280, Korea S$250, Taiwan S$170,
   Australia S$320, per person, return, direct).
4. **Promotions**: one airline far below normal on several routes at once.

One message per city: other good dates for the same city are listed in it
(➕), with a Google Flights and a Skyscanner Singapore link to check.

Mistake fares usually last hours, which is why the scan runs every 2 hours.
When one comes: book on the airline's own site if the price is the same there,
pay by credit card, and book nothing non-refundable (hotels, tours) until the
ticket is issued and a few days have passed. Airlines sometimes cancel them.

Set `only_best: false` to also get BUY and BUY SOON alerts.

## Optional: whole-trip cost (family mode)

A cheap flight to an expensive city is not a cheap holiday. Every trip gets an
estimate of what the stay costs: hotel per night and spending per person per
day, from `ground_costs` in `config.yaml`. Children count as 60%, one room
takes 4 people, and hotels follow the same seasons as flights.

| City | Hotel/night | Spending/person/day (S$) |
|---|---|---|
| Tokyo | 195 | 65 |
| Osaka | 160 | 60 |
| Seoul | 135 | 50 |
| Taipei | 115 | 40 |
| Sydney | 260 | 90 |
| Perth | 210 | 80 |

The value score ranks trips by **whole-trip cost per holiday day**, plus
weather and how easy the flights are. Red-eye departures (00:00–05:59) lose
points, because they are hard on small children and waste the first day.
These are rough mid-range figures: change them to match how your family
travels. The top list shows at most 3 trips per city, so one cheap city
cannot crowd out the rest.

## Optional: school holidays only

If the children are at school, you can only go in the school holidays. Then
there is no point scanning (or ranking down) other dates. In `config.yaml`:

```yaml
travel:
  only_school_holidays: MY-B   # none, MY-B (Malaysia group B: KL, Selangor...) or SG
  extra_windows:               # your own dates, e.g. leave you have booked
    - {start: 2027-10-01, end: 2027-10-10, name: "annual leave"}
```

With this set:
* only months and dates inside the holidays are searched, and every trip
  starts and ends inside one;
* school-holiday crowds no longer count against a trip. Every option is in
  the holidays, and the baseline compares holiday prices with holiday
  prices. Other busy periods (Golden Week, Chinese New Year...) still do.

Dates in the config: Malaysia group B 5–31 Dec 2026, then 6–14 Mar, 22 May–6
Jun, 28 Aug–5 Sep and 4–31 Dec 2027; Singapore 13–21 Mar, 29 May–27 Jun,
4–12 Sep and from 20 Nov 2027. Check them against the official calendar each
year.

## Google's own price verdict (optional)

Google Flights knows years of prices for every route. For a search, it says
whether prices are **low, typical or high**, and what the typical range is.
[SerpApi](https://serpapi.com/google-flights-price-insights) returns that
verdict for a program. Free plan: 100 searches a month.

Add a `SERPAPI_KEY` secret and the alert job looks up the best-value
route-months, at most 3 a day, and reuses each answer for 7 days. Then:
* the verdict shows "Google: low price (typical S$x–y)";
* **Google says low** → BUY, even before your own baseline has history;
* **Google says high** → a plain BUY becomes WAIT (a promotion-level drop
  still alerts).

The report's baseline table has a "Google says" column.

## Bug fares (mistake fares)

A bug fare is a price nobody meant to sell. Either an airline filed a wrong fare, or an
online travel agency priced one wrongly. One example is Qantas business class from Tokyo
to London via Melbourne for ¥29,810 (about RM770), sold only on Expedia Japan in yen.
Price APIs and Google Flights rarely see these. Google shows the airline's real price, and
an agency-only bug never reaches it. People find them and post them, so each run reads
the sites where they appear first:

| Site | Good for |
|---|---|
| Secret Flying | worldwide error fares, often "Business Class from South-East Asia ..." |
| Fly4free | error fares and sales |
| The MileLion, Mainly Miles | Singapore: SQ / MH / Scoot deals, business-class sales from SIN and KUL |
| One Mile at a Time, View from the Wing | premium-cabin mistake fares, worldwide |
| Travel-Dealz | business class deals, many starting in Asia |
| OzBargain (travel) | Qantas / Jetstar / Virgin bugs, posted by Australians within minutes |
| Turning Left for Less, Point Hacks | premium-cabin deals (UK and Australian points blogs) |
| Premium Flights "from Asia" | business-class deals starting in Asia |
| Telegram: SG Travel Promos, SG Airfare Promos | Singapore deal channels (Scoot, AirAsia, SQ sales), read through their public web preview |

Three kinds of post reach Telegram (`bug_alerts` in `config.yaml`):

* **📣 deal**: your own routes (KUL/SIN to Japan, Korea, Taiwan, Beijing, Australia), return, at
  promotion level: at most 70% of that city's usual price (`baseline_guess`,
  `bug_alerts.deal_max_ratio`). The price must sit with your city: a Telegram sale
  that lists many cities is read line by line, so "Chongqing from S$365 · Seoul
  from S$583" is Seoul at S$583. Low-cost carriers (Scoot, Jetstar, AirAsia ...)
  quote one way, so their price is doubled unless the post says return. A post
  with no price (an advert, "up to 12% off") is not sent unless it says mistake fare.
* **🚨 bug**: the post says error, mistake, glitch, pricing error or bug fare, and
  starts from KUL, SIN or a nearby city (Penang, Bangkok, Jakarta, Bali ...). It
  can go anywhere, one-way included.
* **🐞💺 business-class bug / cheap business class**: business, first or premium
  economy that is a bug, or under S$1,500 return / S$900 one-way per person. It can
  start anywhere in Asia-Pacific, Tokyo or Sydney included, so it can be worth a
  cheap flight to get to the start.

News about bugs ("... won't honour ...", "How to find ...", reviews) is skipped.
At most 6 posts are sent per run, bugs first. The rest go out on the next run, and a
post that Telegram failed to deliver is sent again.

**How you hear about one: its own quick job, every 15 minutes.** Bug fares often last
less than an hour, too short for the 2-hourly scan. So the **Bug fares** workflow
(`.github/workflows/bug-fares.yml`) only reads these sites. It takes about 30 seconds,
does no flight search, and sends to the same Telegram bot. What it sent is kept in
`data/deal_feeds.json`, apart from the price history.

1. **Check the bot:** Actions → **Bug fares** → Run workflow → tick **test**. A
   `[TEST]` alert should reach Telegram within a minute. If the run fails with
   "Telegram not set up", add the bot secrets (see below).
2. **Make it punctual:** GitHub often starts schedules late or skips them. Add a second
   cron-job.org job, the same as the scanner's below, but:
   * URL ending `/workflows/bug-fares.yml/dispatches`;
   * every 15 minutes;
   * body `{"ref": "<default branch>"}`.
3. Locally, `python -m flightscan bugs` reads the sites once and sends (or prints)
   what's new. `--test` sends the sample alert.

**Before you book a bug fare:**

1. Book exactly as the post says. Some only work on one country's site, in its
   currency (Expedia **.co.jp in yen**, say).
2. Pay by credit card. Choose a refundable fare if there is one.
3. Buy nothing non-refundable (a flight to get to the start, hotels) until the ticket
   number is issued. Wait a few weeks after that if you can. Airlines and agencies cancel
   many bug fares. Qantas did not honour an earlier Expedia bug, and in 2024 it offered
   business or a refund instead of the first class it had sold.

**Subscribe yourself as well (fastest; a bot can't read these):**

* **Secret Flying's WhatsApp channel for error fares only**, and its free email alerts
  for Kuala Lumpur and Singapore (secretflying.com/alerts). Error fares can be gone in
  minutes, and this is where Secret Flying posts them first.
* **Facebook notifications** for Malaysian and Singapore deal pages you trust, such as
  飞常好玩 Play n Fly.

**Not automated:**

* Facebook pages and WhatsApp channels: a bot can't read them.
* **FlyerTalk** "Premium Fare Deals" and **飞客茶馆 (Flyertea)**: forums where bugs
  often appear first, but they block bots.
* Paid services (Going Elite, Thrifty Traveler Premium, Jack's Flight Club
  Premium) send business-class bug alerts too, mostly for US/UK departures.

## Use it with these (free) tools

No single tool covers everything. This scanner's job is **discovery**:
which city, which month, which dates, and is this a real deal. Pair it with:

* **Google Flights "Track prices"**: when the scanner finds the trip, open
  it with the alert's button and switch tracking on. Google emails you
  when that exact flight changes price. It can also track "any dates" for a
  route ([how](https://support.google.com/travel/answer/6235879)).
* **Airline newsletters and apps**: AirAsia, Scoot, Batik, MAS, SIA, Starlux,
  EVA, China Airlines. Members-first sales are often only in the app.
* **MATTA Fair** (March and September in KL): airlines and agents sell
  discounted fares and packages.

The scanner already watches 11.11 / 12.12-style sale seasons and spots
promotions by itself (one airline cheap on many routes at once).

## Where prices come from

> **Tested on GitHub on 12 Dec 2026: Google Flights blocks GitHub's servers.**
> It shows a bot check ("Verifying...") or a page with no flights, even for
> the simplest search. So on GitHub you need the free **Travelpayouts token**
> (an official API that works from anywhere). Scraping Google Flights works
> from a home connection: run the scanner on your own computer to use it.
> When Google is blocked the scanner stops after 3 searches and messages you
> once. Check any time with **Actions → Flight scanner → Run workflow →
> probe**.

| Where it runs | Best setup |
|---|---|
| GitHub Actions (automatic, PC off) | `TRAVELPAYOUTS_TOKEN` (whole-month fares in one request) + optional `SERPAPI_KEY` (Google's verdict and live check of the top picks) |
| Your own computer (`watch --every 360`) | Google Flights works; with the token as well, you get the full funnel |

Skyscanner was considered: its API and MCP server are only for approved
business partners (application to its partnerships team), so they are not
an option for a personal scanner.

| Source | What | Key needed |
|---|---|---|
| **Google Flights** via [fast-flights](https://github.com/AWeirdDev/flights) | Live prices for your exact party (children priced properly), direct only, self-transfer itineraries hidden | none |
| **Travelpayouts** (Aviasales data API) | Cached prices other travellers found recently; one request covers a whole month | free token |
| **Demo** | made-up prices that move between runs, with occasional fake sales | none |

### How each run spends its searches

A Google Flights search prices **one** date pair and takes seconds, and too
many in a row get the runner blocked. There are about 180 date pairs per city
and month, and 152 comfortable city-months. Checking everything every run
is impossible, so each run spends a fixed budget wisely
(`google.max_requests_per_run`, default 60, with an 18-minute time limit):

1. **Re-check the best dates found so far** (about 40%), best deal first.
   A price drop on a date that is already cheap is the alert worth having.
   Checking those dates every 2 hours catches it within hours instead of
   leaving it to luck.
2. **Explore new dates** with the rest: the city-months checked least
   recently go first, and nearer months before months that are 9+ months away.
   Every city-month gets checked within a day.
3. **Skip dead routes.** A route that keeps coming back with no direct flights
   is tried only once a week.

**More searches per run: split jobs.** Google starts bot-checking after about
30 requests in a row from one IP (measured by affromero/flight-finder), and on
GitHub about a third to a half of our searches got a "Verifying..." page.
`scan --shard I/N` runs part I of N: every job makes the same plan and takes
every N-th search, at most `google.requests_per_job` (30) each, and job 0 also
reads the fare cache. Run them as parallel jobs, each on its own runner and
IP, and merge them with `watch --from fares-*.json`. Four jobs give 120
searches per run, about 1,400 a day. A bot-check page is also tried once more
with a fresh session before it counts as a failure (as punitarani/fli does).

**Coverage.** Every run logs, and the weekly digest shows, how many of the
city-months were checked in the last 24 hours and which were not.

When Google stops answering, the run pauses once (30 s) and then gives up
until the next run, instead of waiting minutes. It always finishes well
inside GitHub's 30-minute limit and saves what it found.

**With the free `TRAVELPAYOUTS_TOKEN`**, each run also reads the fare cache,
which covers a whole month of dates in under a second. Google first re-prices
the cache's best finds (only dates that fit your rules), then spends the rest
of its budget exploring as usual. The cache only holds fares that Aviasales
users searched in the last 48 hours, and few of them search from KL or
Singapore: in December 2026 it had fares for about a third of the
city-months, mostly trips too short for your leave. So it adds to Google
rather than replacing it.

## Quick start

```bash
cd flight-scanner
pip install -r requirements-scan.txt         # includes the Google Flights scraper
python -m flightscan seasons                 # weather guide
python -m flightscan scan                    # live prices, ranked, with verdicts
python -m flightscan baseline                # normal / cheap / promo per route-month
python -m flightscan watch                   # scan + update baseline + alerts
python -m flightscan watch --every 120       # keep doing it every 2 hours on your PC
```

To try everything offline with made-up prices, add `--demo`. Useful options:
`--months 2027-10 2027-11`, `--cities TYO SEL`, `--origins KUL`,
`--adults 2 --children 1`, and `--allow-stops` to include one-stop flights.

Every scan writes `output/report.html`, which contains:
* the weather heatmap;
* the top trips, with a verdict and the reason for each, the flights total,
  and the whole-trip cost per day;
* the **price baseline** table, with a gauge showing where today's price sits
  and a trend line;
* the cheapest family total per city per month.

## Run it automatically on GitHub (every 2 hours)

`.github/workflows/flight-scanner.yml` already does this. Your computer can stay off.

1. **Settings → Secrets and variables → Actions**:
   * `FLIGHT_TELEGRAM_BOT_TOKEN` and `FLIGHT_TELEGRAM_CHAT_ID`: a Telegram bot
     just for flights (make one with @BotFather; get your chat ID from
     @userinfobot). Without them, the scanner uses the auction tracker's
     `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`, so alerts come from that bot.
   * Optional: `TRAVELPAYOUTS_TOKEN` (free from travelpayouts.com → Tools → API).
     It checks more dates per run and lets you run
     `python -m flightscan baseline --bootstrap` to get a baseline on day one.
   * Optional: `SERPAPI_KEY` (free plan at serpapi.com) for Google's
     low / typical / high verdict.
2. Merge to the default branch. GitHub only runs schedules from there.
3. **Actions → Flight scanner → Run workflow** runs a scan straight away. Tick
   "digest" to get the weekly summary too.
4. **Add an outside timer. Don't count on GitHub's schedule alone.** In this
   repo, GitHub ran the auction tracker's daily schedule 5 to 13 hours late.
   It did not run the flight scanner's 2-hourly schedule even once in its
   first 20 hours. GitHub says scheduled runs can be delayed, or dropped,
   when it is busy. A free timer that starts the workflow every 2 hours
   fixes this; the GitHub schedule stays as a backup.
   1. GitHub → **Settings → Developer settings → Personal access tokens →
      Fine-grained tokens → Generate new token**:
      * only this repository;
      * permission **Actions: Read and write**, nothing else;
      * expiry 1 year. Put a reminder in your calendar to renew it.
   2. On [cron-job.org](https://cron-job.org) (free), create a job:
      * URL `https://api.github.com/repos/OWNER/REPO/actions/workflows/flight-scanner.yml/dispatches`
      * method **POST**, every 2 hours at minute 23;
      * headers `Authorization: Bearer <the token>`,
        `Accept: application/vnd.github+json`,
        `Content-Type: application/json`;
      * body `{"ref": "<default branch>", "inputs": {"auto": "true"}}`.

      `auto` tells the workflow the timer started it, so Sunday's first
      run still sends the weekly digest. Paste the token only into
      cron-job.org, never into a chat or a file.
   3. Click **Test run** there. A new run should appear under Actions with
      the event `workflow_dispatch`.

The workflow saves the price history back to the repo after each run. That
saved history *is* the baseline, so it gets better every day.

What arrives on Telegram:
* **BUY NOW alerts**, with the price per person, the leave it needs, the
  reason, and a **"Check & track on Google Flights"** button;
* **promotion** and **mistake-fare** alerts, and mistake fares or sales
  posted by deal sites;
* the **weekly digest** on Sunday morning: best trip per city, the best
  value overall, sale seasons coming up, with the full HTML report attached;
* a health message if the price source breaks, and another when it is fixed.

## Tuning: `config.yaml`

| Setting | What it does |
|---|---|
| `party` | adults, children, infants |
| `travel.only_school_holidays`, `travel.extra_windows` | travel only in school holidays or on your own dates |
| `ground_costs`, `ground_cost_child_share` | hotel and daily spending estimates per city |
| `google_insights.max_per_day`, `refresh_days` | how many Google price checks to use (SerpApi quota) |
| `alerts.max_peak_penalty_buy` | how busy a period can be and still allow BUY (default 14: long weekends OK, Golden Week not) |
| `origins.SIN.extra_cost_per_person` | cost of getting from KL to Changi; set 0 if you live in SG/JB |
| `search.max_transfers` | 0 = direct only (default) |
| `trip.weekdays`, `trip.max_leave_days` | dates must cover 7+ weekdays and need at most 7 days of leave |
| `search.nights_min / nights_max` | trip length when `trip` is removed (8-13 nights) |
| `alerts.cheap_min_under`, `promo_min_under`, `promo_pct_min_under` | how cheap counts as cheap or as a promotion |
| `alerts.min_comfort_buy` | how good the weather must be before a BUY |
| `alerts.budget_family_total` | never alert above this (S$ per person; except mistake fares) |
| `alerts.only_best` | true: only promotion-level prices and mistake fares (default) |
| `alerts.error_fare`, `snapshot_min_fares` | how far under normal counts as a mistake fare (40%) |
| `deal_feeds` | the deal sites read every run, and how recent a post must be |
| `bug_alerts` | bug fares beyond your routes: nearby cities, business-class price caps |
| `google.departure_hours` | e.g. `[7, 22]` to skip red-eye flights with kids |
| `google.max_requests_per_run`, `time_budget_minutes`, `recheck_share` | how many searches a run makes, its time limit, and how many go to re-checking the best dates |
| `google.dates_per_route_month` | new dates tried per city-month when the budget allows |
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
| [affromero/flight-finder](https://github.com/affromero/flight-finder) | A chain of price sources (cheap cache first, then live re-pricing); its measurement that Google rate-limits at about 30 requests per IP, which led to the split jobs |
| [punitarani/fli](https://github.com/punitarani/fli) (3.5k★) | Retry a "Verifying..." bot check once with a fresh session. Also why there is no shortcut: since Aug 2026 Google's price-calendar API needs a browser-made token, so every date costs one page |
| [salamon30/flight-deal-alert](https://github.com/salamon30/flight-deal-alert) | Fixed **steal prices** per region that alert before any history exists; one message per city with its other cheap dates; deal-site feeds |
| [mayscraft/flight-deal-radar](https://github.com/mayscraft/flight-deal-radar), [ckm1268-cell/FlightsPricingTracker](https://github.com/ckm1268-cell/FlightsPricingTracker) | SIN and KUL trackers on the fare cache; a second booking site (Skyscanner) linked in every alert |

What none of them had, and this one adds:
* a **weather comfort filter**;
* **true family cost** across budget and full-service airlines;
* a **promotion detector** that spots one airline cheap on many routes at once;
* **whole-trip cost per day** (hotel and spending), not just the fare;
* **school-holiday windows**, so families are not shown dates they cannot use;
* Google's own **low/typical/high** verdict, as a second opinion on the baseline;
* a "**cheap AND valuable**" rule before anything says BUY;
* dates that fit **your leave** (weekdays, Singapore public holidays), with
  Malaysian school and public holidays marked.

Ideas seen but not used (yet): a dashboard on GitHub Pages; price charts in
alerts; keeping the price history in the Actions cache instead of commits;
Ryanair/Wizz-style airline APIs (none for AirAsia, Scoot or Jetstar);
residential proxies or browsers to get past Google's bot checks (cost money);
hidden-city fares (against airline rules).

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
* Hotel and spending figures are rough mid-range estimates for comparing
  cities, not quotes.
* Deal-site posts come from people who found the fare elsewhere: the
  departure city and price are as they wrote them, and dates often run out
  within hours.
* The free SerpApi plan has 100 searches a month. The default of 3 a day
  uses about 90.
* **Always confirm the total on the airline's site for the whole family before
  paying.**

## Moving this into its own repository

Everything lives in `flight-scanner/` and the workflow file. To move it:

1. Copy the folder's contents to the root of the new repo.
2. Copy `.github/workflows/flight-scanner.yml` and delete its two
   `defaults: run: working-directory` blocks.
3. Change the `flight-scanner/output/...` paths in it to `output/...`.
