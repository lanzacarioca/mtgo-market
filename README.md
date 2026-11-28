# MTGO Market

A stock-market-style price dashboard for **Magic: The Gathering Online (MTGO)** cards.
You list the cards you want to buy; the dashboard tells you, for each one, whether today's price is cheap
or expensive against the last 12 months, and whether it is still falling. It also highlights the best
buying opportunities.

It is built in plain Python (standard library only) and renders a single static HTML page with a
minimal, screener-style UI (light and dark themes follow the OS setting).

## Highlights

- **Multi-source price history.** Merges three free sources into one daily series per card:
  live prices from the Scryfall API, ~90 days of history from MTGJSON, and up to four years of
  GoatBots daily files.
- **Technical analysis like a stock screener.** 12-month percentile, 30/90-day moving averages,
  RSI(14), annualized volatility and drawdown feed an explainable signal: is now a good time to buy, or wait?
- **"Don't catch a falling knife."** A card that is cheap for the year but still trending down is
  flagged *Still dropping*, not *Great price*.
- **One printing per card.** Every card is analyzed on a single printing (same CatID across stores
  and history), so charts never jump between editions.
- **Data validation.** Scryfall's exact-name search also matches faces of double-faced cards
  (e.g. *Emeritus of Ideation // Ancestral Recall*). The app keeps full-name matches only and
  cross-checks every CatID against GoatBots' card dictionary.
- **Incremental, idempotent imports.** GoatBots files are tracked per (day, card), so re-downloading
  a yearly file or repeating a daily one never duplicates data.
- **Polite to every source.** Rate-limit handling with `Retry-After` for Scryfall, a once-a-day cap
  for the 150 MB MTGJSON file, streaming reads instead of loading it into memory, and no automated
  access where a site's `robots.txt` disallows it.

## What the dashboard shows

- **Summary tiles:** wishlist cost at the cheapest store, how it compares with the 12-month median,
  number of cards at a good price.
- **Top 6 opportunities:** cards at a great or good price (cheap against the last 12 months **and not in a downtrend**),
  with the card image, a price chart (price, 30-day average, 12-month median) and key indicators.
- **Watchlist table:** every card with price per store, 7/30-day change, median, 12-month range, trend,
  RSI and signal. Sortable, searchable, and hovering a row shows the card image.
- Cards below 0.25 Tix are moved to a collapsed "Not monitored" section and come back automatically
  if their price rises.

The page has two tabs, **Wishlist** (above) and **Portfolio**:

- **Portfolio:** the current value of your whole MTGO collection, read from a `.dek` export. Every card is
  priced on its *exact* printing (the export carries the MTGO CatID), foils included. Tiles show the
  total, the 7/30/90-day and 12-month change in Tix and %, and the biggest 30-day moves. A chart rebuilds
  the value over the last 12 months (today's holdings at each day's price, same stitched history as the
  wishlist). The holdings table shows price, 30-day change, 12-month range, a 90-day sparkline, total and
  share of the portfolio. Items with no current price are listed as *Unpriced* and left out of the total.
  Event Tickets count 1 Tix each.
- **Profit / loss:** a cost basis ledger (`data/purchases.csv`) gives each holding its average cost and
  profit in Tix and %, plus a tile with the total cost, unrealized and realized profit (see below).

### Indicators

Computed on the daily series of up to 12 months.

| Indicator | What it measures |
|---|---|
| **12m range / percentile** | where today's price sits between the year's low and high (like a 52-week range) |
| **30-day moving average (SMA30)** | trend: price above or below the average, and whether the average is rising or falling |
| **RSI(14)** | relative strength: ≤ 30 oversold, ≥ 70 overbought |
| **Volatility** | how much the price swings (std. dev. of 90 days of daily returns, annualized) |
| **From high** | drop since the year's high (drawdown) |

### Signal

The logic is **value with a trend filter**: buy when a card is cheap against its own year *and* has stopped
falling. The labels use buyer language on purpose: the goal is to time the purchase of cards you want to
play with, not to give investment advice. Evaluated in this order:

| Signal | Rule |
|---|---|
| ↘ Still dropping | price below SMA30 with SMA30 dropping, or more than 15% below it. **Wait**, even if cheap |
| ▲ Expensive | RSI ≥ 70 (rose too fast) or among the 25% most expensive days of the year |
| ▼▼ Great price | among the 25% cheapest days of the year |
| ▼ Good price | up to the 45th percentile |
| ● Fair price | everything else |

All prices are the stores' **sell** prices (what you pay), in Tix.

## Data platform (AWS)

The market history (prices of every MTGO printing and what the Challenges play) is being moved to a
serverless data lake on AWS: see [pipeline/README.md](pipeline/README.md). This local app keeps what is
personal: the wishlist, the collection and the purchase ledger.

## Getting started

Requires **Python 3.8+**. No third-party packages.

1. Put your wanted cards in `data/wishlist.dek`, a regular MTGO deck file (the first run creates it from
   `wishlist.example.dek`): build the list as a deck in MTGO
   and export it (Deck -> Export -> `.dek`), or edit the file by hand. It can be imported back into MTGO
   at any time. Each line looks like:
   ```
   <Cards CatID="53155" Quantity="1" Sideboard="false" Name="Black Lotus" Annotation="0" />
   ```
   Main deck and sideboard quantities are summed. Cards are tracked by **name**: the app analyzes the cheapest
   printing today and, on every run, rewrites each `CatID` in the file to that printing, so
   importing the file into MTGO always brings up the cheapest versions. A new card can be added with
   `CatID="0"`; the first run fills it in.
   To never get printings from some sets, list them in `data/blocked_sets.txt`, one per line: a set code
   (`SPM`) or a piece of the set name (`Marvel`). The next cheapest printing is used instead.
2. *(Optional, recommended)* Download the GoatBots files (see below).
3. Run:
   ```
   python market.py
   ```
   `site/index.html` is generated and opened in your browser. It is a single self-contained static page,
   so the `site/` folder can be deployed as-is to any static host (e.g. Cloudflare Pages).
4. *(Optional)* For the Portfolio tab, export your collection from MTGO as a `.dek` file and save it as
   `data/Full Trade List.dek`. Export again whenever your collection changes.
5. *(Optional)* After buying cards, export the collection again and run the app: the new copies are added
   to the ledger at that day's price. Then record what you really paid (see *Profit / loss*).

| Command | What it does |
|---|---|
| `python market.py` | update prices and open the dashboard |
| `python market.py --offline` | rebuild the dashboard from local data only |
| `python market.py --no-open` | do not open the browser |
| `python market.py --paid "Card" QTY PRICE` | record what you paid for the newest estimated copies of a card |

## Profit / loss

`data/purchases.csv` holds one line per lot: `date,catid,card,qty,price_tix,status,note`. It is kept in
sync with the collection export on every run:

- **First run:** every card you own becomes an `opening` lot at that day's price (profit starts at zero).
- **New copies** in the export become an `estimated` lot at that day's price. Confirm the real price with
  `python market.py --paid "Flusterstorm" 3 0.86` (it updates the newest estimated copies, any printing),
  or edit the file. Until then the dashboard marks the cost as *est.*
- **Copies that leave** the export (sold or traded) become a `sold` line at that day's price; the oldest
  lots are consumed first (FIFO) and the difference is the **realized** profit. Bots pay less than the
  sell price, so edit the price if you know what you got.

The file can be edited by hand; a blank price means unknown and leaves that lot out of the figures.
Event Tickets are money, not positions, and are not tracked.

## Data sources

| Source | Provides | How it arrives |
|---|---|---|
| [Scryfall](https://scryfall.com/docs/api) | today's Cardhoarder price, the MTGO id (CatID) of each printing, card image links | API, automatic |
| [MTGJSON](https://mtgjson.com) | ~90 days of Cardhoarder history | automatic download (at most once a day) |
| [GoatBots](https://www.goatbots.com/download-prices) | daily GoatBots prices since 2023 | **manual download** |

**Current price** = Cardhoarder (via the APIs, always up to date). **History** = actual Cardhoarder price on
the days it exists; before that, GoatBots **adjusted** by the typical gap between the two stores (median of
Cardhoarder/GoatBots over the days both have a price for that printing). That segment is dashed in the chart.

### GoatBots (manual download)

GoatBots' `robots.txt` disallows automated access to their downloads folder, so the app **never downloads
these files on its own**. To use them:

1. Open https://www.goatbots.com/download-prices in your browser.
2. Download the yearly files (`price-history-2023.zip` … `price-history-2026.zip`). They make up the history.
3. *(Optional)* Download `price-history.zip` (latest day) to compare GoatBots' current price too.
4. *(Recommended)* Download `card-definitions.zip`, GoatBots' CatID → card dictionary, used to validate
   that every CatID is the right card.
5. Drop the files in the project folder (or in `data/goatbots/`) and run `python market.py`.

Without a GoatBots file from the last 3 days, GoatBots is used **as history only** and the dashboard shows
the Cardhoarder price.

## Project structure

```
market.py        entry point (the only file you run)
wishlist.example.dek  example wishlist (copied to data/ on the first run)
src/
  sources.py     fetches and imports prices (Scryfall, MTGJSON, GoatBots)
  analysis.py    indicators, signal and opportunity ranking
  portfolio.py   collection (.dek) parsing, pricing and value snapshots
  costbasis.py   purchase ledger: cost basis, realized and unrealized profit
  dashboard.py   renders the HTML dashboard
site/index.html  generated page (not committed)
data/            created on first run, not committed
  market.db        SQLite database with the whole imported history
  wishlist.dek     your cards (MTGO deck file)
  Full Trade List.dek  your MTGO collection export (optional)
  purchases.csv    cost basis ledger (created on the first run with a collection)
  blocked_sets.txt sets never picked for the wishlist (optional)
  goatbots/yearly/ GoatBots yearly zips (fixed history, keep them)
  goatbots/daily/  daily zips, renamed with their date
  cache/           MTGJSON files (safe to delete, re-downloaded)
```

## Card images

Card images are **not stored**: the database keeps only the link to Scryfall's CDN (`cards.scryfall.io`)
and the browser downloads and caches them. Images via [Scryfall](https://scryfall.com);
Magic: The Gathering © Wizards of the Coast.

## Limitations

- **No buy prices** (what bots pay for your cards): no public, usable source publishes them. The portfolio
  value is therefore a replacement value (what it would cost to buy the collection), not a cash-out value.
- **Foil prices** come from MTGJSON or GoatBots (Scryfall's Tix price is non-foil only).
- MTGJSON keeps only ~90 days. Longer history comes from GoatBots' yearly files or from the app's own
  daily accumulation.
- The GoatBots → Cardhoarder adjustment is an estimate. On penny cards the relative gap between stores
  is large, so the dashed segment is less reliable.
- Indicators describe the past; they do not predict the future. A ban, a reprint or a metagame shift
  moves prices overnight. Recent printings are flagged because their range and median include the
  release hype.

## Credits

Price data from [GoatBots](https://www.goatbots.com) (their download page asks for a link to their homepage
when the data is used on a website), [Cardhoarder](https://www.cardhoarder.com) prices via
[Scryfall](https://scryfall.com) and [MTGJSON](https://mtgjson.com). Card images via Scryfall.
The generated dashboard links to all of them in its footer.

## Disclaimer

Personal project, not affiliated with Wizards of the Coast, Daybreak Games, GoatBots, Cardhoarder,
Scryfall or MTGJSON. Not financial advice. Price data belongs to its sources and is not redistributed here.
