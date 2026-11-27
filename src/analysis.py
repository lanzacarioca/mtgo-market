"""Per-card price analysis, in the style of stock-market technical analysis.

Reference printing: each card is analyzed on ONE printing (CatID), the same one across stores
and across the whole history. By default it is the cheapest one today among printings with a
reasonable history.

Price history (Cardhoarder scale, the source kept up to date by the APIs):
  - days with a Cardhoarder price: actual price;
  - earlier days: GoatBots price x adjustment factor (median of Cardhoarder/GoatBots
    over the days where both stores have a price for that printing).
  The series is daily: days without a price repeat the last known price.

Indicators (on the daily series, up to 12 months):
  - 12m percentile : where today's price sits among every day of the period (0 = low, 1 = high)
  - SMA30 / SMA90  : 30- and 90-day simple moving averages; SMA30 slope over 10 days
  - trend          : down = price below SMA30 with SMA30 falling, OR price >15% below SMA30
                     (breakdown); up = price above SMA30 with SMA30 rising; otherwise sideways
  - RSI(14)        : relative strength index (Wilder). <30 oversold, >70 overbought
  - volatility     : standard deviation of daily returns (90d), annualized
  - drawdown       : distance from today's price to the period high

Signal (evaluated in this order). Labels use buyer language on purpose: the goal is to time a
purchase of cards you want to play with, not to give investment advice.
  1. Still dropping : downtrend -> wait, even if cheap ("don't catch a falling knife")
  2. Expensive      : RSI >= 70 (overbought: rose too fast) or percentile >= 75%
  3. Great price    : percentile <= 25%
  4. Good price     : percentile <= 45%
  5. Fair price     : everything else
"""
import datetime as dt
import math
import statistics

WINDOW_DAYS = 365      # history considered
MIN_DAYS = 30          # minimum days of history to emit a signal
MIN_OVERLAP = 10       # days in common to compute the GoatBots -> Cardhoarder factor
MIN_PRICE = 0.25       # below this the card leaves monitoring (stays in the wishlist and the database;
                       # it comes back on its own once the price rises above this value)
FRESH_DAYS = 3         # a price older than this does not count as "current"
SLOPE = 0.03           # SMA30 change over 10 days that counts as a trend (3%)
BREAKDOWN = 0.15       # price this far below SMA30 = downtrend, even before the average turns
RSI_HIGH, RSI_LOW = 70, 30

# key: (css class, icon, label)
SIGNALS = {
    "great": ("strong", "▼▼", "Great price"),
    "good": ("good", "▼", "Good price"),
    "fair": ("neutral", "●", "Fair price"),
    "expensive": ("bad", "▲", "Expensive"),
    "dropping": ("falling", "↘", "Still dropping"),
}
SIGNAL_ORDER = ["great", "good", "fair", "dropping", "expensive"]


def _printings(con, card, since):
    """{catid: {"info": {...}, "cardhoarder": {day: tix}, "goatbots": {day: tix}}}"""
    q = """SELECT p.catid, p.set_code, p.set_name, p.number, p.img, pr.source, pr.day, pr.tix
           FROM printing p LEFT JOIN price pr ON pr.catid = p.catid AND pr.day >= ?
           WHERE p.card = ?"""
    out = {}
    for catid, code, set_name, number, img, source, day, tix in con.execute(q, (since, card)):
        d = out.setdefault(catid, {"info": dict(catid=catid, set_code=code, set_name=set_name or code,
                                                number=number or "", img=img),
                                   "cardhoarder": {}, "goatbots": {}})
        if source:
            d[source][day] = tix
    return out


def _last(series):
    return max(series.items()) if series else None  # (day, price)


def _pick_printing(printings, fresh_since):
    """Cheapest 'right now' among printings with a reasonable history."""
    cands = []
    for catid, d in printings.items():
        current = [u[1] for u in (_last(d["cardhoarder"]), _last(d["goatbots"])) if u and u[0] >= fresh_since]
        if not current:
            continue
        coverage = len(set(d["cardhoarder"]) | set(d["goatbots"]))
        cands.append((catid, min(current), coverage))
    if not cands:  # nothing up to date: use whatever has the longest history
        cands = [(c, (_last(d["cardhoarder"]) or _last(d["goatbots"]) or (None, 0))[1],
                  len(set(d["cardhoarder"]) | set(d["goatbots"]))) for c, d in printings.items()
                 if d["cardhoarder"] or d["goatbots"]]
    if not cands:
        return None
    max_cov = max(c[2] for c in cands)
    cands = [c for c in cands if c[2] >= 0.5 * max_cov]
    return min(cands, key=lambda c: c[1])[0]


def _stitch(ch, gb):
    """Adjusted GoatBots (past) + Cardhoarder (actual). Returns (points, actual_start, factor)."""
    common = [d for d in ch if d in gb and gb[d] > 0]
    if ch and len(common) >= MIN_OVERLAP:
        factor = statistics.median(ch[d] / gb[d] for d in common)
        start = min(ch)
        pts = [(d, p * factor) for d, p in sorted(gb.items()) if d < start] + sorted(ch.items())
        return pts, start, factor
    if ch:
        return sorted(ch.items()), min(ch), None
    return sorted(gb.items()), None, None  # GoatBots only


def _daily(pts):
    """Continuous daily series: days without a price repeat the last known one."""
    d0 = dt.date.fromisoformat(pts[0][0])
    d1 = dt.date.fromisoformat(pts[-1][0])
    m, out, last = dict(pts), [], pts[0][1]
    for i in range((d1 - d0).days + 1):
        day = (d0 + dt.timedelta(days=i)).isoformat()
        last = m.get(day, last)
        out.append((day, last))
    return out


def _sma(vals, n, end=0):
    """Simple moving average of n days ending 'end' days ago."""
    if len(vals) < n + end:
        return None
    window = vals[len(vals) - end - n:len(vals) - end]
    return sum(window) / n


def _rsi(vals, n=14):
    if len(vals) < n + 1:
        return None
    ch = [b - a for a, b in zip(vals, vals[1:])]
    gain = sum(max(c, 0) for c in ch[:n]) / n
    loss = sum(max(-c, 0) for c in ch[:n]) / n
    for c in ch[n:]:  # Wilder smoothing
        gain = (gain * (n - 1) + max(c, 0)) / n
        loss = (loss * (n - 1) + max(-c, 0)) / n
    if loss == 0:
        return 100.0 if gain > 0 else 50.0
    return 100 - 100 / (1 + gain / loss)


def _volatility(vals, n=90):
    v = vals[-(n + 1):]
    rets = [math.log(b / a) for a, b in zip(v, v[1:]) if a > 0 and b > 0]
    return statistics.pstdev(rets) * math.sqrt(365) * 100 if len(rets) >= 20 else None


def _change(vals, k):
    return (vals[-1] / vals[-1 - k] - 1) * 100 if len(vals) > k and vals[-1 - k] else None


def _trend(vals):
    """('down' | 'up' | 'sideways', sma30, sma90, slope of SMA30 over 10 days)."""
    price = vals[-1]
    sma30, sma90 = _sma(vals, 30), _sma(vals, 90)
    sma30_prev = _sma(vals, 30, end=10)
    slope = (sma30 / sma30_prev - 1) if sma30 and sma30_prev else None
    if sma30 and ((slope is not None and price < sma30 and slope < -SLOPE)
                  or price < sma30 * (1 - BREAKDOWN)):
        trend = "down"
    elif slope is not None and price > sma30 and slope > SLOPE:
        trend = "up"
    else:
        trend = "sideways"
    return trend, sma30, sma90, slope


def series(con, catid, since):
    """Daily Cardhoarder-scale series of ONE printing since a date: (pts, actual_start, factor).
    Same stitching as the wishlist (adjusted GoatBots before the first Cardhoarder day)."""
    d = {"cardhoarder": {}, "goatbots": {}}
    for source, day, tix in con.execute("SELECT source, day, tix FROM price WHERE catid=? AND day>=?", (catid, since)):
        d[source][day] = tix
    if not d["cardhoarder"] and not d["goatbots"]:
        return [], None, None
    raw, start, factor = _stitch(d["cardhoarder"], d["goatbots"])
    return _daily(raw), start, factor


def blocked(set_code, set_name, rules):
    """True if a printing's set matches a rule: an exact set code or a piece of the set name."""
    code, name = (set_code or "").lower(), (set_name or "").lower()
    return any(r == code or r in name for r in rules)


def analyze(con, wishlist, today=None, blocked_sets=()):
    """wishlist: {card: qty}; blocked_sets: set codes / name fragments (lowercase) never picked."""
    today = today or dt.date.today()
    since = (today - dt.timedelta(days=WINDOW_DAYS)).isoformat()
    fresh_since = (today - dt.timedelta(days=FRESH_DAYS)).isoformat()
    out = []
    for card, qty in wishlist.items():
        printings = {c: d for c, d in _printings(con, card, since).items()
                     if not blocked(d["info"]["set_code"], d["info"]["set_name"], blocked_sets)}
        catid = _pick_printing(printings, fresh_since) if printings else None
        if catid is None:
            out.append(dict(card=card, qty=qty, no_data=True))
            continue
        d = printings[catid]
        raw, actual_start, factor = _stitch(d["cardhoarder"], d["goatbots"])
        pts = _daily(raw)
        vals = [p for _, p in pts]
        price, n = vals[-1], len(vals)

        # --- value
        ordered = sorted(vals)
        median = statistics.median(ordered)
        pct = (sum(v < price for v in vals) + 0.5 * sum(v == price for v in vals)) / n  # mid-rank
        # --- trend
        trend, sma30, sma90, slope = _trend(vals)
        # --- momentum and risk
        rsi = _rsi(vals[-120:])
        vol = _volatility(vals)
        change = {}
        for k in (7, 30, 90):
            v = _change(vals, k)
            if v is not None:
                change[k] = v

        # --- signal
        signal_key = None
        if n >= MIN_DAYS:
            if trend == "down":
                signal_key = "dropping"
            elif (rsi or 0) >= RSI_HIGH or pct >= 0.75:
                signal_key = "expensive"
            elif pct <= 0.25:
                signal_key = "great"
            elif pct <= 0.45:
                signal_key = "good"
            else:
                signal_key = "fair"

        # --- stores (today's price)
        stores, dates = {}, {}
        for s in ("cardhoarder", "goatbots"):
            u = _last(d[s])
            if u:
                dates[s] = u[0]
                if u[0] >= fresh_since:
                    stores[s] = u[1]
        stale = not stores
        if stale:
            stores = {"cardhoarder" if d["cardhoarder"] else "goatbots": price}
        best_store = min(stores, key=stores.get)

        # --- alerts
        alerts = []
        start = dt.date.fromisoformat(pts[0][0])
        if start > today - dt.timedelta(days=WINDOW_DAYS - 7):
            alerts.append(f"Recent printing (since {start:%b %d, %Y}): range and median include the release hype")
        if rsi is not None and rsi >= RSI_HIGH:
            alerts.append(f"Overbought (RSI {rsi:.0f}): rose fast, often gives back part of the gain")
        if signal_key == "dropping" and rsi is not None and rsi < RSI_LOW:
            alerts.append(f"Oversold (RSI {rsi:.0f}): a bounce is possible, but the trend is still down")
        if signal_key == "dropping" and pct <= 0.25:
            alerts.append("Cheap for the year but still falling: wait for the 30-day average to stop dropping")

        out.append(dict(
            card=card, qty=qty, no_data=False, printing=d["info"],
            pts=pts, actual_start=actual_start, factor=factor,
            price=price, median=median, low=ordered[0], high=ordered[-1], pct=pct,
            vs_median=(price - median) / median * 100, drawdown=(price / ordered[-1] - 1) * 100,
            sma30=sma30, sma90=sma90, slope=slope, trend=trend, rsi=rsi, vol=vol,
            change=change, stores=stores, dates=dates, best=stores[best_store], best_store=best_store, days=n,
            signal_key=signal_key, signal=(signal_key,) + SIGNALS[signal_key] if signal_key else None, alerts=alerts,
            stale=stale, last_day=pts[-1][0], monitored=stores[best_store] >= MIN_PRICE,
        ))
    return out


def opportunities(cards, n=6):
    """Cheap vs the last 12 months (Great / Good price) and not in a downtrend.
    If fewer than n qualify, the remaining slots go to the 'next in line': the cheapest-for-the-year
    Fair-price cards, then Still-dropping ones. They are flagged with runner_up=True."""
    live = [c for c in cards if not c["no_data"] and c["monitored"] and c["signal_key"]]
    rank = lambda c: (c["pct"], c["vs_median"])
    top = sorted((c for c in live if c["signal_key"] in ("great", "good")), key=rank)[:n]
    for c in top:
        c["runner_up"] = False
    for key in ("fair", "dropping"):
        for c in sorted((c for c in live if c["signal_key"] == key), key=rank):
            if len(top) >= n:
                break
            c["runner_up"] = True
            top.append(c)
    return top
