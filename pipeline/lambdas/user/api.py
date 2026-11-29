"""Lambda - the user API (API Gateway HTTP API, payload v2). Every route requires a Cognito JWT,
checked by the API Gateway authorizer before this code runs.

  GET  /me                      wishlist, collection, ledger lots, positions, private price series
                                and the portfolio value history
  PUT  /wishlist                {card, qty}            qty 0 removes the card
  GET  /wishlist.dek            the wishlist as an MTGO deck file, on the cheapest tradeable printings
  POST /lots/paid               {card, qty, price}     confirm what you paid (or record it ahead)
  PUT  /lots                    {sk, price}            fix the price of one ledger lot
  POST /collection/upload-url   -> presigned URL: the browser PUTs the .dek straight into S3
"""
import datetime as dt
import json
import os
from xml.sax.saxutils import quoteattr

import boto3

import ledger
from ledger import dec, items, num, site_json, table, today

UPLOAD_BUCKET = os.environ["UPLOAD_BUCKET"]
s3 = boto3.client("s3")
lam = boto3.client("lambda")


def reply(status, body, headers=None):
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    return {"statusCode": status, "headers": h,
            "body": body if isinstance(body, str) else json.dumps(body, default=_json)}


def _json(v):
    return float(v) if v.__class__.__name__ == "Decimal" else str(v)


def body(event):
    try:
        return json.loads(event.get("body") or "{}")
    except ValueError:
        return {}


def derived(name, default):
    """A private file written by build-site (missing until its first run)."""
    try:
        return json.loads(s3.get_object(Bucket=UPLOAD_BUCKET, Key=f"derived/{name}.json")["Body"].read())
    except s3.exceptions.NoSuchKey:
        return default


def get_me():
    lots = items("LOT")
    pos, realized = ledger.positions(lots)
    series = derived("series", {})
    meta = next(iter(items("META")), {})
    cards, prices = site_json("cards"), site_json("prices")
    return {
        # enriched here, so the browser never downloads the price files of the whole market
        "wishlist": [dict(cards.get(w["SK"]) or {"name": w["SK"]}, card=w["SK"], qty=int(w["qty"]))
                     for w in items("WISH")],
        "collection": [dict(prices.get(c["SK"]) or {}, catid=int(c["SK"]), name=c["name"], qty=int(c["qty"]))
                       for c in items("COLL")],
        "lots": [{"sk": l["SK"], "catid": int(l["catid"]), "card": l["card"], "qty": int(l["qty"]),
                  "price": num(l.get("price")), "status": l["status"]} for l in lots],
        "positions": {str(k): v for k, v in pos.items()},
        "realized": realized,
        "series": series,
        "portfolio_history": derived("portfolio_history", []),
        "collection_uploaded_at": meta.get("uploaded_at"),
    }


def put_wishlist(b):
    card, qty = (b.get("card") or "").strip(), int(b.get("qty") or 0)
    if not card:
        return reply(400, {"error": "card is required"})
    if card not in site_json("cards"):
        return reply(404, {"error": f"unknown card: {card}"})
    if qty <= 0:
        table.delete_item(Key={"PK": "WISH", "SK": card})
    else:
        new = "Item" not in table.get_item(Key={"PK": "WISH", "SK": card})
        table.put_item(Item={"PK": "WISH", "SK": card, "qty": qty, "added": today()})
        if new:  # a new card needs its price series: rebuild the private series in the background
            lam.invoke(FunctionName=os.environ["BUILD_SITE_FUNCTION"], InvocationType="Event", Payload=b"{}")
    return reply(200, {"card": card, "qty": max(qty, 0)})


def wishlist_dek():
    cards = site_json("cards")
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             '<Deck xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">',
             "  <NetDeckID>0</NetDeckID>", "  <PreconstructedDeckID>0</PreconstructedDeckID>"]
    for w in sorted(items("WISH"), key=lambda w: w["SK"]):
        c = cards.get(w["SK"])
        name = c["front_name"] if c else w["SK"]          # MTGO names double-faced cards by the front face
        lines.append(f'  <Cards CatID="{c["catid"] if c else 0}" Quantity="{int(w["qty"])}" Sideboard="false" '
                     f'Name={quoteattr(name)} Annotation="0" />')
    lines.append("</Deck>")
    return {"statusCode": 200, "body": "﻿" + "\r\n".join(lines) + "\r\n",
            "headers": {"Content-Type": "application/octet-stream",
                        "Content-Disposition": 'attachment; filename="wishlist.dek"'}}


def post_paid(b):
    card, qty, price = (b.get("card") or "").strip(), int(b.get("qty") or 0), b.get("price")
    if not card or qty <= 0 or price is None:
        return reply(400, {"error": "card, qty > 0 and price are required"})
    c = site_json("cards").get(card)
    done, pending = ledger.mark_paid(card, qty, float(price), c["catid"] if c else None, today())
    return reply(200, {"confirmed": done, "pending": pending, "not_recorded": qty - done - pending})


def put_lot(b):
    sk, price = b.get("sk"), b.get("price")
    if not sk or price is None:
        return reply(400, {"error": "sk and price are required"})
    item = table.get_item(Key={"PK": "LOT", "SK": sk}).get("Item")
    if not item:
        return reply(404, {"error": "lot not found"})
    item["price"] = dec(float(price))
    if item["status"] == "estimated":
        item["status"] = "paid"
    table.put_item(Item=item)
    return reply(200, {"sk": sk, "price": float(price), "status": item["status"]})


def upload_url():
    key = f"uploads/collection/{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H%M%S}.dek"
    url = s3.generate_presigned_url("put_object", Params={"Bucket": UPLOAD_BUCKET, "Key": key}, ExpiresIn=300)
    return reply(200, {"url": url, "key": key})


def handler(event, context):
    route = event.get("routeKey")
    b = body(event)
    if route == "GET /me":
        return reply(200, get_me())
    if route == "PUT /wishlist":
        return put_wishlist(b)
    if route == "GET /wishlist.dek":
        return wishlist_dek()
    if route == "POST /lots/paid":
        return post_paid(b)
    if route == "PUT /lots":
        return put_lot(b)
    if route == "POST /collection/upload-url":
        return upload_url()
    return reply(404, {"error": f"no route {route}"})
