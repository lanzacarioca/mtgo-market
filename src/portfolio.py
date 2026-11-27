"""Portfolio: current value of the whole MTGO collection.

Input: a .dek file exported from MTGO (Collection -> select all -> Export, e.g. "Full Trade List.dek").
Each <Cards> line carries the CatID (= the printing's MTGO id), so every card is priced on its
EXACT printing, with no name search.

Price: today's Cardhoarder sell price from Scryfall (/cards/collection, 75 ids per call); foils
from MTGJSON (Scryfall only has non-foil Tix prices). History: the same stitched Cardhoarder +
adjusted GoatBots series as the wishlist. Anything without a current price is listed as
"unpriced" and left out of the total instead of being guessed. Event Tickets count 1 Tix each.

The value is a REPLACEMENT value (what it would cost to buy the collection), not what the bots
would pay for it: there is no free source for bot buy prices.

Every run stores a snapshot in portfolio_value(day, ...) to chart the value over time.
"""
import datetime as dt
import json
import statistics
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from . import analysis
from .sources import HEADERS, SCRYFALL_DELAY

EVENT_TICKET = 1   # CatID of the Event Ticket
BATCH = 75         # Scryfall /cards/collection limit


def schema(con):
    # collection_card(catid, card, set_code, set_name, number, img, foil) lives in sources.schema:
    # the price importers read it too
    con.executescript("""
    CREATE TABLE IF NOT EXISTS portfolio_value (day TEXT PRIMARY KEY, tix REAL, cards INTEGER, unpriced INTEGER);
    """)


def read_dek(path):
    """{catid: (qty, name)} - main deck and sideboard summed."""
    out = {}
    for el in ET.parse(path).getroot().iter("Cards"):
        catid, qty = int(el.get("CatID")), int(el.get("Quantity", 0))
        prev = out.get(catid, (0, el.get("Name")))
        out[catid] = (prev[0] + qty, prev[1])
    return out


def _post_json(url, body, tries=5):
    data = json.dumps(body).encode()
    headers = dict(HEADERS, **{"Content-Type": "application/json"})
    for t in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers)) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = float(e.headers.get("Retry-After") or 2 ** (t + 1))
                print(f"  Scryfall rate limit, waiting {wait:.0f}s...")
                time.sleep(wait)
                continue
            raise
    raise RuntimeError(f"gave up after {tries} attempts: {url}")


def fetch(con, holdings, day):
    """Maps every CatID of the collection and stores today's Cardhoarder price."""
    ids = [c for c in holdings if c != EVENT_TICKET]
    print(f"Scryfall: pricing {len(ids)} collection printings...")
    for i in range(0, len(ids), BATCH):
        wanted = set(ids[i:i + BATCH])
        res = _post_json("https://api.scryfall.com/cards/collection",
                         {"identifiers": [{"mtgo_id": c} for c in wanted]})
        for c in res.get("data", []):
            uris = c.get("image_uris") or (c.get("card_faces") or [{}])[0].get("image_uris") or {}
            tix = (c.get("prices") or {}).get("tix")
            # a mtgo_id identifier matches either the card's mtgo_id or its mtgo_foil_id
            for catid, foil in ((c.get("mtgo_id"), False), (c.get("mtgo_foil_id"), True)):
                if catid not in wanted:
                    continue
                con.execute("INSERT OR REPLACE INTO collection_card VALUES (?,?,?,?,?,?,?)",
                            (catid, c["name"], c["set"].upper(), c.get("set_name"), c.get("collector_number"),
                             uris.get("normal"), int(foil)))
                if tix is not None and not foil:  # Scryfall's tix price is non-foil; foils come from MTGJSON
                    con.execute("INSERT OR REPLACE INTO price VALUES ('cardhoarder',?,?,?)",
                                (day, catid, float(tix)))
        time.sleep(SCRYFALL_DELAY)
    con.commit()


def value(con, holdings, today):
    """Prices the collection, adds each printing's 12-month history and indicators, rebuilds the
    portfolio value over the last 12 months (today's holdings at each day's prices) and stores
    today's snapshot. Returns the data for the dashboard."""
    since = (today - dt.timedelta(days=analysis.WINDOW_DAYS)).isoformat()
    fresh = (today - dt.timedelta(days=analysis.FRESH_DAYS)).isoformat()
    meta = {r[0]: r[1:] for r in con.execute(
        "SELECT catid, card, set_code, set_name, number, img, foil FROM collection_card")}
    rows, unpriced = [], []
    for catid, (qty, name) in holdings.items():
        card, set_code, set_name, number, img, foil = meta.get(catid, (name, None, None, None, None, 0))
        r = dict(catid=catid, card=card, qty=qty, set_code=set_code, set_name=set_name,
                 number=number, img=img, foil=bool(foil), pts=[])
        if catid == EVENT_TICKET:
            r.update(price=1.0, ticket=True)
        else:
            pts, _, factor = analysis.series(con, catid, since)
            cur = con.execute("SELECT tix FROM price WHERE source='cardhoarder' AND catid=? AND day>=? "
                              "ORDER BY day DESC LIMIT 1", (catid, fresh)).fetchone()
            if not cur and pts and pts[-1][0] >= fresh:  # no Cardhoarder price (e.g. foils): recent GoatBots
                cur = (pts[-1][1],)
            if not cur:
                r["why"] = "not found on Scryfall" if catid not in meta else "no current price"
                unpriced.append(r)
                continue
            r.update(price=cur[0], pts=pts, factor=factor)
            vals = [v for _, v in pts]
            if len(vals) >= 2:
                ordered = sorted(vals)
                r.update(low=ordered[0], high=ordered[-1], median=statistics.median(ordered),
                         days=len(vals), change={k: analysis._change(vals, k) for k in (7, 30, 90)},
                         drawdown=(r["price"] / ordered[-1] - 1) * 100)
                if len(vals) >= analysis.MIN_DAYS:
                    r["trend"] = analysis._trend(vals)[0]
        r["total"] = r["price"] * qty
        rows.append(r)
    total = sum(r["total"] for r in rows)
    for r in rows:
        r["share"] = r["total"] / total * 100 if total else 0
    rows.sort(key=lambda r: -r["total"])

    # value over time: today's holdings priced day by day (before a printing's first price, its
    # first known price is used, so the curve shows price moves, not data gaps)
    days = [(today - dt.timedelta(days=i)).isoformat() for i in range(analysis.WINDOW_DAYS, -1, -1)]
    curve = [0.0] * len(days)
    for r in rows:
        m = dict(r["pts"])
        first = r["pts"][0][1] if r["pts"] else r["price"]
        last = first
        for i, d in enumerate(days):
            last = m.get(d, last)
            curve[i] += (r["price"] if d == days[-1] else last) * r["qty"]
    covered = sum(r["total"] for r in rows if len(r["pts"]) >= analysis.MIN_DAYS or r.get("ticket"))
    vals = curve
    change = {k: analysis._change(vals, k) for k in (7, 30, 90, 365)}
    movers = sorted((r for r in rows if (r.get("change") or {}).get(30) is not None),
                    key=lambda r: r["total"] - r["total"] / (1 + r["change"][30] / 100))

    con.execute("INSERT OR REPLACE INTO portfolio_value VALUES (?,?,?,?)",
                (today.isoformat(), round(total, 3), sum(r["qty"] for r in rows), len(unpriced)))
    con.commit()
    return dict(rows=rows, unpriced=sorted(unpriced, key=lambda r: r["card"]), total=total,
                qty=sum(r["qty"] for r in rows), unique=len(rows), pts=list(zip(days, curve)),
                change=change, coverage=covered / total * 100 if total else 0,
                loser=movers[0] if movers else None, gainer=movers[-1] if movers else None)
