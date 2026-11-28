"""The user's data in DynamoDB (single-table design) and the purchase ledger logic.

Table mtgo-user, key (PK, SK):
  PK=WISH  SK=<card name>          qty                          the wishlist
  PK=COLL  SK=<catid>              qty, name                    the collection (last upload)
  PK=LOT   SK=<date>#<sequence>    catid, card, qty, price,     the purchase ledger, in time order
                                   status, note
  PK=META  SK=collection           uploaded_at, key, cards      last collection upload

Ledger lots (same rules as the local app's purchases.csv):
  qty > 0 buy, qty < 0 sale. status: opening (collection when the ledger started), estimated (buy found
  in an upload, priced at that day's price until confirmed), paid (confirmed price), pending (paid
  before the upload shows it), sold (copies that left the collection, at that day's price).
  Sales consume the oldest lots first (FIFO): the difference is the realized profit.
"""
import datetime as dt
import json
import os
import time
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

EVENT_TICKET = 1
table = boto3.resource("dynamodb").Table(os.environ["USER_TABLE"])
s3 = boto3.client("s3")
_cache = {}


def items(pk):
    out, kw = [], {"KeyConditionExpression": Key("PK").eq(pk)}
    while True:
        r = table.query(**kw)
        out += r["Items"]
        if "LastEvaluatedKey" not in r:
            return out
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def site_json(name, max_age_s=600):
    """data/<name>.json from the site bucket, cached for a few minutes in the warm Lambda."""
    hit = _cache.get(name)
    if hit and time.time() - hit[0] < max_age_s:
        return hit[1]
    body = s3.get_object(Bucket=os.environ["SITE_BUCKET"], Key=f"data/{name}.json")["Body"].read()
    data = json.loads(body)
    _cache[name] = (time.time(), data)
    return data


def num(v):
    return None if v is None else float(v)


def dec(v):
    return None if v is None else Decimal(str(round(v, 4)))


def new_sk(day):
    return f"{day}#{int(time.time() * 1000)}{int(time.perf_counter_ns() % 1000):03d}"


def lot_item(day, catid, card, qty, price, status, note=""):
    item = {"PK": "LOT", "SK": new_sk(day), "catid": int(catid), "card": card, "qty": int(qty),
            "status": status, "note": note}
    if price is not None:
        item["price"] = dec(price)
    return item


def positions(lots):
    """({catid: {qty, cost, known_qty, avg, estimated, unknown}}, realized) - FIFO in SK order."""
    open_lots, realized = {}, 0.0
    for r in sorted(lots, key=lambda r: r["SK"]):
        if r["status"] == "pending":
            continue
        q = open_lots.setdefault(int(r["catid"]), [])
        qty, price = int(r["qty"]), num(r.get("price"))
        if qty > 0:
            q.append([qty, price, r["status"]])
            continue
        left = -qty
        while left and q:
            take = min(left, q[0][0])
            if price is not None and q[0][1] is not None:
                realized += take * (price - q[0][1])
            q[0][0] -= take
            left -= take
            if not q[0][0]:
                q.pop(0)
    out = {}
    for catid, q in open_lots.items():
        qty = sum(l[0] for l in q)
        if not qty:
            continue
        known = [l for l in q if l[1] is not None]
        kq, cost = sum(l[0] for l in known), sum(l[0] * l[1] for l in known)
        out[catid] = dict(qty=qty, cost=cost, known_qty=kq, avg=cost / kq if kq else None,
                          estimated=any(l[2] == "estimated" for l in q), unknown=kq < qty)
    return out, realized


def reconcile(holdings, prices, day):
    """Brings the ledger in line with a collection upload. holdings: {catid: (qty, name)}.
    Returns human-readable changes. Same rules as the local app (see module docstring)."""
    lots = items("LOT")
    first = not lots
    held, pending = {}, {}
    for r in lots:
        if r["status"] == "pending":
            pending.setdefault(int(r["catid"]), []).append(r)
        else:
            held[int(r["catid"])] = held.get(int(r["catid"]), 0) + int(r["qty"])
    names = {int(r["catid"]): r["card"] for r in lots}
    changes, writes = [], []
    for catid in sorted(set(holdings) | set(held)):
        if catid == EVENT_TICKET:            # Tix are money, not a position
            continue
        qty, name = holdings.get(catid, (0, names.get(catid, "?")))
        diff = qty - held.get(catid, 0)
        same_card = [r for c, rs in pending.items() if c != catid for r in rs
                     if r["card"].lower() == name.lower()]
        for r in pending.get(catid, []) + same_card:
            if r["status"] == "pending" and 0 < int(r["qty"]) <= diff:
                r["status"], r["catid"] = "paid", catid
                writes.append(r)
                diff -= int(r["qty"])
                changes.append(f"{r['qty']} {r['card']} now in the collection (paid {num(r.get('price')):g})")
        if not diff:
            continue
        status = "opening" if first else "estimated" if diff > 0 else "sold"
        writes.append(lot_item(day, catid, name, diff, prices.get(catid), status))
        if not first:
            changes.append(f"{'+' if diff > 0 else ''}{diff} {name}")
    with table.batch_writer() as bw:
        for w in writes:
            bw.put_item(Item=w)
    if first:
        changes.append(f"ledger started with {sum(w['qty'] for w in writes)} cards")
    return changes


def mark_paid(card, qty, price, catid_if_new, day):
    """Confirms the price of the newest 'estimated' copies of a card; copies with no estimated lot are
    recorded as 'pending' (bought, not in the collection upload yet). Returns (confirmed, pending)."""
    lots = sorted(items("LOT"), key=lambda r: r["SK"], reverse=True)
    left, writes = qty, []
    for r in lots:
        if not left:
            break
        if r["status"] == "estimated" and int(r["qty"]) > 0 and r["card"].lower() == card.lower():
            if int(r["qty"]) > left:                       # split: part paid, part still estimated
                writes.append(dict(r, SK=new_sk(r["SK"][:10]), qty=left, price=dec(price), status="paid"))
                r["qty"] = int(r["qty"]) - left
                left = 0
            else:
                r["price"], r["status"] = dec(price), "paid"
                left -= int(r["qty"])
            writes.append(r)
    pending = 0
    if left and catid_if_new:
        writes.append(lot_item(day, catid_if_new, card, left, price, "pending"))
        pending, left = left, 0
    with table.batch_writer() as bw:
        for w in writes:
            bw.put_item(Item=w)
    return qty - left - pending, pending


def today():
    return dt.datetime.now(dt.timezone.utc).date().isoformat()
