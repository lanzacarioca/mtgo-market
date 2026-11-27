"""Cost basis: what each card in the collection cost, and the profit or loss on it.

Ledger: data/purchases.csv, one line per lot, kept in sync with the collection export:
    date,catid,card,qty,price_tix,status,note
  - qty > 0 is a buy, qty < 0 a sale (or a card traded away);
  - status: opening   - the collection as it was when the ledger started, at that day's price
            estimated - a buy the app detected (the .dek has more copies than the ledger), priced
                        at that day's price until you confirm it
            paid      - a buy whose real price you confirmed (python market.py --paid ...)
            pending   - a buy recorded with --paid BEFORE it shows up in the collection export; the
                        next export with those extra copies turns it into "paid"
            sold      - a sale the app detected, at that day's price (bots actually pay less;
                        edit the price in the file to record what you got).
The file can be edited by hand at any time; a blank price means "unknown" and leaves that lot out
of the profit figures.

Every run compares the collection with the ledger: extra copies become an "estimated" lot,
missing copies a "sold" line. Sales consume the oldest lots first (FIFO): the difference between
the sale price and those lots' cost is the realized profit. The rest is the unrealized profit:
today's price minus the average cost of the lots still held.
"""
import csv
import os

from .portfolio import EVENT_TICKET

FIELDS = ["date", "catid", "card", "qty", "price_tix", "status", "note"]
BUY_STATUSES = ("opening", "estimated", "paid")


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, newline="", encoding="utf-8") as f:
        rows = []
        for r in csv.DictReader(f):
            if not (r.get("catid") or "").strip():
                continue
            rows.append(dict(date=r["date"].strip(), catid=int(r["catid"]), card=r["card"].strip(),
                             qty=int(r["qty"]), price=_num(r.get("price_tix")),
                             status=(r.get("status") or "").strip(), note=(r.get("note") or "").strip()))
        return rows


def save(path, rows):
    tmp = path + ".part"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        for r in rows:
            w.writerow([r["date"], r["catid"], r["card"], r["qty"],
                        "" if r["price"] is None else f"{r['price']:.3f}".rstrip("0").rstrip("."),
                        r["status"], r["note"]])
    os.replace(tmp, path)


def _num(s):
    s = (s or "").strip().replace(",", ".")
    return float(s) if s else None


def reconcile(path, holdings, prices, day):
    """Brings the ledger in line with the collection. holdings: {catid: (qty, name)};
    prices: {catid: today's price}. Creates the ledger (all 'opening') on the first run.
    Returns a list of human-readable changes."""
    rows = load(path)
    first = rows is None
    rows = rows or []
    held, pending = {}, {}
    for r in rows:
        if r["status"] == "pending":
            pending.setdefault(r["catid"], []).append(r)
        else:
            held[r["catid"]] = held.get(r["catid"], 0) + r["qty"]
    names = {r["catid"]: r["card"] for r in rows}
    changes = []
    for catid in sorted(set(holdings) | set(held)):
        if catid == EVENT_TICKET:  # Tix are money, not a position
            continue
        qty, name = holdings.get(catid, (0, names.get(catid, "?")))
        diff = qty - held.get(catid, 0)
        # extra copies cover the pending buys first: same printing, then the same card in another
        # printing (the bot may hand over a different one than the wishlist's)
        same_card = [r for c, rs in pending.items() if c != catid for r in rs
                     if r["card"].lower() == name.lower()]
        for r in pending.get(catid, []) + same_card:
            if r["status"] == "pending" and 0 < r["qty"] <= diff:
                r["status"], r["catid"] = "paid", catid
                diff -= r["qty"]
                changes.append(f"{r['qty']} {r['card']} now in the collection (paid {r['price']:g})")
        if not diff:
            continue
        status = "opening" if first else "estimated" if diff > 0 else "sold"
        rows.append(dict(date=day, catid=catid, card=name, qty=diff, price=prices.get(catid),
                         status=status, note=""))
        if not first:
            changes.append(f"{'+' if diff > 0 else ''}{diff} {name}")
    if first:
        changes.append(f"ledger started with {sum(r['qty'] for r in rows)} cards at today's prices")
    if first or changes:
        save(path, rows)
    return changes


def positions(path):
    """({catid: {qty, cost, avg, estimated, unknown}}, realized_profit) - FIFO over the ledger."""
    rows = load(path) or []
    lots, realized = {}, 0.0
    for r in rows:  # file order = chronological order
        q = lots.setdefault(r["catid"], [])
        if r["status"] == "pending":  # bought but not in the collection yet
            continue
        if r["qty"] > 0:
            q.append([r["qty"], r["price"], r["status"]])
            continue
        left = -r["qty"]
        while left and q:
            take = min(left, q[0][0])
            if r["price"] is not None and q[0][1] is not None:
                realized += take * (r["price"] - q[0][1])
            q[0][0] -= take
            left -= take
            if not q[0][0]:
                q.pop(0)
    out = {}
    for catid, q in lots.items():
        qty = sum(l[0] for l in q)
        if not qty:
            continue
        known = [l for l in q if l[1] is not None]
        kq = sum(l[0] for l in known)
        cost = sum(l[0] * l[1] for l in known)
        out[catid] = dict(qty=qty, cost=cost, known_qty=kq, avg=cost / kq if kq else None,
                          estimated=any(l[2] == "estimated" for l in q), unknown=kq < qty)
    return out, realized


def mark_paid(path, card, qty, price, catid=None, day=None):
    """Confirms the real price of the newest 'estimated' lots of a card (by name, any printing).
    Copies with no estimated lot are added as a 'pending' lot of printing `catid` (when given).
    Returns (copies confirmed, copies added as pending)."""
    rows = load(path)
    if rows is None:
        return 0, 0
    left, i = qty, len(rows) - 1
    while left and i >= 0:
        r = rows[i]
        if r["status"] == "estimated" and r["qty"] > 0 and r["card"].lower() == card.lower():
            if r["qty"] > left:  # split: part paid, part still estimated
                rows.insert(i + 1, dict(r, qty=left, price=price, status="paid"))
                r["qty"] -= left
                left = 0
            else:
                r["price"], r["status"] = price, "paid"
                left -= r["qty"]
        i -= 1
    added = 0
    if left and catid:
        rows.append(dict(date=day, catid=catid, card=card, qty=left, price=price, status="pending", note=""))
        added, left = left, 0
    save(path, rows)
    return qty - left - added, added


def attach(pf, path):
    """Adds cost and profit figures to the portfolio data built by portfolio.value()."""
    pos, realized = positions(path)
    invested = value_known = 0.0
    for r in pf["rows"]:
        p = pos.get(r["catid"])
        if not p or p["avg"] is None or r.get("ticket"):
            continue
        r.update(cost=p["avg"], est=p["estimated"] or p["unknown"],
                 pnl=(r["price"] - p["avg"]) * p["known_qty"],
                 pnl_pct=(r["price"] / p["avg"] - 1) * 100 if p["avg"] else None)
        invested += p["cost"]
        value_known += r["price"] * p["known_qty"]
    pf["cost"] = dict(invested=invested, unrealized=value_known - invested,
                      pct=(value_known / invested - 1) * 100 if invested else None, realized=realized,
                      estimated=sum(1 for p in pos.values() if p["estimated"]))
