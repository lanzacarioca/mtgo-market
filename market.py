"""MTGO Market - wishlist price dashboard for Magic: The Gathering Online.

Usage:
    python market.py              update every source and open the dashboard
    python market.py --offline    only rebuild the dashboard from the local database
    python market.py --no-open    do not open the browser
    python market.py --paid "Card Name" QTY PRICE
                                  record what you really paid for the newest estimated buys of a card

GoatBots data: download it with your browser from https://www.goatbots.com/download-prices
(the daily price-history.zip and/or the yearly price-history-YYYY.zip files) and drop the files
in this folder or in data/goatbots/. The app sorts them into data/goatbots/yearly and /daily.
"""
import datetime as dt
import os
import shutil
import sqlite3
import sys
import webbrowser
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from src import analysis, costbasis, dashboard, portfolio, sources

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
DB = os.path.join(DATA, "market.db")
GOAT_DIR = os.path.join(DATA, "goatbots")   # yearly/ and daily/ (permanent source)
CACHE = os.path.join(DATA, "cache")         # MTGJSON (disposable)
WISHLIST = os.path.join(DATA, "wishlist.dek")  # MTGO deck file: import it into MTGO as-is
WISHLIST_EXAMPLE = os.path.join(BASE, "wishlist.example.dek")  # copied to data/ on the first run
BLOCKED_SETS = os.path.join(DATA, "blocked_sets.txt")  # sets whose printings are never picked
PURCHASES = os.path.join(DATA, "purchases.csv")          # cost basis ledger (see src/costbasis.py)
COLLECTION = os.path.join(DATA, "Full Trade List.dek")  # MTGO collection export (see src/portfolio.py)
OUTPUT = os.path.join(BASE, "site", "index.html")        # static site, ready for any static host
MTGJSON_MAX_AGE_H = 20  # AllPrices is ~150 MB; download it at most once a day

def read_wishlist(path):
    """{card: qty} from an MTGO .dek file (main deck and sideboard summed).
    The CatID only keeps the file importable into MTGO; prices are tracked by card name
    (cheapest printing, see src/analysis.py)."""
    cards = {}
    for el in ET.parse(path).getroot().iter("Cards"):
        name, qty = (el.get("Name") or "").strip(), int(el.get("Quantity", 0))
        if name and qty > 0:
            cards[name] = cards.get(name, 0) + qty
    return cards


def update_wishlist_printings(path, cards):
    """Rewrites each card's CatID in the .dek to the printing the analysis picked (the cheapest
    today), so the file always imports into MTGO with the cheapest printings. Returns the count."""
    picked = {c["card"]: c["printing"]["catid"] for c in cards if not c["no_data"]}
    tree = ET.parse(path)
    changed = 0
    for el in tree.getroot().iter("Cards"):
        cat = picked.get((el.get("Name") or "").strip())
        if cat and el.get("CatID") != str(cat):
            el.set("CatID", str(cat))
            changed += 1
    if changed:
        lines = ['<?xml version="1.0" encoding="utf-8"?>',
                 '<Deck xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
                 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">',
                 "  <NetDeckID>0</NetDeckID>", "  <PreconstructedDeckID>0</PreconstructedDeckID>"]
        for el in tree.getroot().iter("Cards"):
            lines.append(f'  <Cards CatID="{el.get("CatID")}" Quantity="{el.get("Quantity")}" '
                         f'Sideboard="{el.get("Sideboard", "false")}" Name={quoteattr(el.get("Name"))} '
                         f'Annotation="{el.get("Annotation", "0")}" />')
        lines.append("</Deck>")
        with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:  # same encoding as MTGO exports
            f.write("\n".join(lines) + "\n")
    return changed


def read_blocked_sets(path):
    """One rule per line: a set code (SPM) or a piece of the set name (Marvel). # = comment."""
    if not os.path.exists(path):
        return ()
    with open(path, encoding="utf-8-sig") as f:
        return tuple(l.split("#")[0].strip().lower() for l in f if l.split("#")[0].strip())


def paid(args):
    """--paid "Card Name" QTY PRICE"""
    try:
        card, qty, price = args[0], int(args[1]), float(args[2].replace(",", "."))
    except (IndexError, ValueError):
        sys.exit('usage: python market.py --paid "Card Name" QTY PRICE')
    # copies not in the collection yet are recorded as pending, on the wishlist's printing of the card
    catid = None
    if os.path.exists(WISHLIST):
        for el in ET.parse(WISHLIST).getroot().iter("Cards"):
            if (el.get("Name") or "").strip().lower() == card.lower() and el.get("CatID", "0") != "0":
                catid, card = int(el.get("CatID")), el.get("Name").strip()
    done, pending = costbasis.mark_paid(PURCHASES, card, qty, price, catid, dt.date.today().isoformat())
    if done:
        print(f"{done} {card} confirmed at {price:g} Tix each")
    if pending:
        print(f"{pending} {card} recorded at {price:g} Tix each, pending: export your collection from MTGO "
              f"and they move to the collection on the next run")
    if done + pending < qty:
        print(f"! {qty - done - pending} copies of {card} not recorded: no estimated buy and the card is "
              f"not in the wishlist. Export your collection, run python market.py, then try again.")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if "--paid" in sys.argv:
        return paid(sys.argv[sys.argv.index("--paid") + 1:])
    os.makedirs(DATA, exist_ok=True)
    if not os.path.exists(WISHLIST):
        shutil.copy(WISHLIST_EXAMPLE, WISHLIST)
        print(f"Created {WISHLIST} from the example: replace it with your own list.")
    wishlist = read_wishlist(WISHLIST)
    con = sqlite3.connect(DB)
    sources.schema(con)
    today = dt.date.today()

    holdings = portfolio.read_dek(COLLECTION) if os.path.exists(COLLECTION) else None
    portfolio.schema(con)
    if "--offline" not in sys.argv:
        sources.scryfall(con, wishlist, today.isoformat())
        if holdings:
            portfolio.fetch(con, holdings, today.isoformat())
        sources.mtgjson(con, CACHE, MTGJSON_MAX_AGE_H)
    # GoatBots zips may be dropped in the project root or in data/goatbots/
    sources.goatbots(con, [BASE, GOAT_DIR], GOAT_DIR)
    sources.check_goat_definitions(con, GOAT_DIR)

    pf = portfolio.value(con, holdings, today) if holdings else None
    if pf:
        prices = {r["catid"]: r["price"] for r in pf["rows"]}
        for ch in costbasis.reconcile(PURCHASES, holdings, prices, today.isoformat()):
            print(f"  purchases.csv: {ch}")
        costbasis.attach(pf, PURCHASES)
    cards = analysis.analyze(con, wishlist, today, read_blocked_sets(BLOCKED_SETS))
    n = update_wishlist_printings(WISHLIST, cards)
    if n:
        print(f"  wishlist.dek: {n} card(s) moved to the cheapest printing")
    top = analysis.opportunities(cards, 6)
    last = lambda s: con.execute("SELECT MAX(day) FROM price WHERE source=?", (s,)).fetchone()[0]
    meta = dict(
        generated=dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        goat_last=last("goatbots"), ch_last=last("cardhoarder"),
        history_days=max((c["days"] for c in cards if not c["no_data"]), default=0),
    )
    # GoatBots without a recent file = history only (the current price comes from Cardhoarder, via the APIs)
    gl = meta["goat_last"]
    meta["goat_current"] = bool(gl and gl >= (today - dt.timedelta(days=analysis.FRESH_DAYS)).isoformat())
    os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
    with open(OUTPUT, "w", encoding="utf-8") as f:
        f.write(dashboard.render(cards, top, meta, pf))
    print("\nTop opportunities:")
    for i, c in enumerate(top, 1):
        tag = "  (next in line)" if c.get("runner_up") else ""
        print(f"  {i}. {c['card']:<32} {c['best']:>8.2f} Tix  {c['vs_median']:+6.1f}% vs median  {c['signal'][3]}{tag}")
    if pf:
        print(f"\nPortfolio: {pf['total']:,.2f} Tix ({pf['qty']} cards priced, "
              f"{len(pf['unpriced'])} printings unpriced)")
    print(f"\nDashboard: {OUTPUT}")
    if "--no-open" not in sys.argv:
        webbrowser.open("file://" + OUTPUT)


if __name__ == "__main__":
    main()
