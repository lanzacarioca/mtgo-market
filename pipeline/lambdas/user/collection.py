"""Lambda - a collection export was uploaded (S3 "Object Created" event via EventBridge).

Reads the MTGO .dek (Collection -> select all -> Export), replaces the collection in DynamoDB and
reconciles the purchase ledger: extra copies become an 'estimated' buy (or settle a 'pending' one),
missing copies a 'sold' line. Then asks build-site to refresh the private price series in the
background, so new cards get their chart without waiting for the next daily run.
"""
import json
import os
import xml.etree.ElementTree as ET

import boto3

import ledger
from ledger import items, site_json, table, today

s3 = boto3.client("s3")
lam = boto3.client("lambda")


def read_dek(data):
    """{catid: (qty, name)} - main deck and sideboard summed."""
    out = {}
    for el in ET.fromstring(data).iter("Cards"):
        catid, qty = int(el.get("CatID")), int(el.get("Quantity", 0))
        prev = out.get(catid, (0, el.get("Name")))
        out[catid] = (prev[0] + qty, prev[1])
    return out


def handler(event, context):
    detail = event["detail"]
    bucket, key = detail["bucket"]["name"], detail["object"]["key"]
    holdings = read_dek(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    print(f"{key}: {len(holdings)} printings, {sum(q for q, _ in holdings.values())} cards")

    prices = {int(k): v["tix"] for k, v in site_json("prices").items() if v.get("tix") is not None}
    for change in ledger.reconcile(holdings, prices, today()):
        print(f"  ledger: {change}")

    # the collection = this upload, exactly
    old = {c["SK"] for c in items("COLL")}
    with table.batch_writer() as bw:
        for catid, (qty, name) in holdings.items():
            bw.put_item(Item={"PK": "COLL", "SK": str(catid), "qty": qty, "name": name})
        for sk in old - {str(c) for c in holdings}:
            bw.delete_item(Key={"PK": "COLL", "SK": sk})
    table.put_item(Item={"PK": "META", "SK": "collection", "uploaded_at": today(), "key": key,
                         "cards": sum(q for q, _ in holdings.values())})

    lam.invoke(FunctionName=os.environ["BUILD_SITE_FUNCTION"], InvocationType="Event", Payload=b"{}")
    return {"printings": len(holdings)}
