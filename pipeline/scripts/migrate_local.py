"""One-time migration of the local app's personal data to DynamoDB (table mtgo-user).

  data/purchases.csv        -> LOT items  (ledger, same order, same statuses)
  data/Full Trade List.dek  -> COLL items (the collection) + META
  data/wishlist.dek         -> WISH items

Refuses to run if the table already has ledger lots, so it can never duplicate the ledger.
Usage (from the repo root):  AWS_PROFILE=melquiadessys python pipeline/scripts/migrate_local.py
"""
import collections
import csv
import datetime as dt
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

DATA = "data"
table = boto3.resource("dynamodb", region_name="us-east-1").Table("mtgo-user")


def dek(path):
    out = collections.OrderedDict()
    for el in ET.parse(path).getroot().iter("Cards"):
        key = (int(el.get("CatID")), el.get("Name"))
        out[key] = out.get(key, 0) + int(el.get("Quantity", 0))
    return out


if table.query(KeyConditionExpression=Key("PK").eq("LOT"), Limit=1)["Items"]:
    sys.exit("the table already has ledger lots: migration already done, nothing written")

lots = []
with open(f"{DATA}/purchases.csv", newline="", encoding="utf-8") as f:
    for i, r in enumerate(csv.DictReader(f)):
        item = {"PK": "LOT", "SK": f"{r['date']}#{i:06d}", "catid": int(r["catid"]), "card": r["card"],
                "qty": int(r["qty"]), "status": r["status"], "note": r.get("note") or ""}
        if (r.get("price_tix") or "").strip():
            item["price"] = Decimal(r["price_tix"].strip())
        lots.append(item)

coll = dek(f"{DATA}/Full Trade List.dek")
wish = collections.Counter()
for (_, name), qty in dek(f"{DATA}/wishlist.dek").items():
    wish[name] += qty

with table.batch_writer() as bw:
    for item in lots:
        bw.put_item(Item=item)
    for (catid, name), qty in coll.items():
        bw.put_item(Item={"PK": "COLL", "SK": str(catid), "qty": qty, "name": name})
    for name, qty in wish.items():
        bw.put_item(Item={"PK": "WISH", "SK": name, "qty": qty, "added": dt.date.today().isoformat()})
    bw.put_item(Item={"PK": "META", "SK": "collection", "uploaded_at": dt.date.today().isoformat(),
                      "key": "local migration", "cards": sum(coll.values())})

print(f"migrated {len(lots)} ledger lots, {len(coll)} collection printings, {len(wish)} wishlist cards")
