"""Lambda - daily Scryfall ingestion (source -> SOR).

Asks Scryfall's bulk-data API for today's "default cards" file (JSON Lines, gzipped, ~80 MB) and
streams it, unchanged, into the SOR:
    s3://<sor>/scryfall/default_cards/ingest_date=YYYY-MM-DD/<file name from Scryfall>
The file is never opened or modified here: transformation is the Glue job's work.

Idempotent: if that file is already in the SOR, nothing is downloaded. Returns where the file is,
so the next step (the Glue job) knows which partition to read.
"""
import datetime as dt
import json
import os
import urllib.request

import boto3

SOR = os.environ["SOR_BUCKET"]
BULK_API = "https://api.scryfall.com/bulk-data/default-cards"
HEADERS = {"User-Agent": "mtgo-market/1.0", "Accept": "application/json"}  # Scryfall asks for both
s3 = boto3.client("s3")


def handler(event, context):
    with urllib.request.urlopen(urllib.request.Request(BULK_API, headers=HEADERS), timeout=30) as r:
        meta = json.load(r)
    url = meta["jsonl_download_uri"]
    ingest_date = dt.datetime.now(dt.timezone.utc).date().isoformat()
    key = f"scryfall/default_cards/ingest_date={ingest_date}/{url.rsplit('/', 1)[-1]}"
    out = {"ingest_date": ingest_date, "bucket": SOR, "key": key, "scryfall_updated_at": meta["updated_at"]}

    try:
        s3.head_object(Bucket=SOR, Key=key)
        print(f"already in the SOR: s3://{SOR}/{key}")
        return dict(out, skipped=True)
    except s3.exceptions.ClientError as e:
        if e.response["Error"]["Code"] not in ("404", "NoSuchKey"):
            raise

    # stream: the HTTP response goes straight into a multipart upload, never fully in memory
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
        s3.upload_fileobj(r, SOR, key, ExtraArgs={
            "ContentType": "application/gzip",
            "Metadata": {"source-url": url, "scryfall-updated-at": meta["updated_at"]},
        })
    size = s3.head_object(Bucket=SOR, Key=key)["ContentLength"]
    print(f"saved s3://{SOR}/{key} ({size / 1e6:.1f} MB)")
    return dict(out, skipped=False, bytes=size)
