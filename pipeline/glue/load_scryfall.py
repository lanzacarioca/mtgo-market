"""Glue Python shell job - daily Scryfall load (SOR -> SOT cards and prices).

Reads the Scryfall "default cards" file of one SOR partition (--ingest_date): JSON Lines, gzipped,
~80 MB, one card per line. The file is read line by line (a stream), so memory stays small.
Keeps only MTGO printings (mtgo_id; foils are left out) and MERGEs:
  mtgo_sot.cards   name, set, number, rarity, image: Scryfall is the reference catalog (SCD type 1)
  mtgo_sot.prices  today's Cardhoarder sell price (Scryfall's prices.tix), dated by the day
                   Scryfall generated the file

Job arguments: --ingest_date YYYY-MM-DD --sor_bucket --sot_bucket --artifacts_bucket --workgroup
"""
import datetime as dt
import gzip
import io
import json
import sys

import boto3
import pandas as pd
import pyarrow as pa
from awsglue.utils import getResolvedOptions

import athena

args = getResolvedOptions(sys.argv, ["ingest_date", "sor_bucket", "sot_bucket", "artifacts_bucket", "workgroup"])
INGEST = args["ingest_date"]
SOR, SOT, ART, WG = args["sor_bucket"], args["sot_bucket"], args["artifacts_bucket"], args["workgroup"]
DB = "mtgo_sot"
s3 = boto3.client("s3")

prefix = f"scryfall/default_cards/ingest_date={INGEST}/"
objs = s3.list_objects_v2(Bucket=SOR, Prefix=prefix).get("Contents", [])
if not objs:
    print(f"nothing in s3://{SOR}/{prefix}")
    sys.exit(0)
key = max(objs, key=lambda o: o["LastModified"])["Key"]
obj = s3.get_object(Bucket=SOR, Key=key)
# the price date is the day Scryfall generated the file (saved by the ingestion Lambda), in UTC
price_date = dt.date.fromisoformat((obj["Metadata"].get("scryfall-updated-at") or INGEST)[:10])
print(f"reading s3://{SOR}/{key} (prices of {price_date})")

now = pd.Timestamp.utcnow().tz_localize(None).floor("ms")
cards, prices = [], []
with gzip.GzipFile(fileobj=obj["Body"]) as raw:
    for line in io.TextIOWrapper(raw, encoding="utf-8"):
        line = line.strip().rstrip(",")
        if not line or line in ("[", "]"):
            continue
        c = json.loads(line)
        catid = c.get("mtgo_id")
        if not catid:
            continue
        uris = c.get("image_uris") or ((c.get("card_faces") or [{}])[0].get("image_uris") or {})
        cards.append(dict(catid=int(catid), name=c.get("name"), set_code=(c.get("set") or "").upper(),
                          set_name=c.get("set_name"), collector_number=c.get("collector_number"),
                          rarity=c.get("rarity"), image_url=uris.get("normal"), scryfall_id=c.get("id"),
                          mtgjson_uuid=None, updated_at=now))
        tix = (c.get("prices") or {}).get("tix")
        if tix:
            prices.append((int(catid), float(tix)))

cards = pd.DataFrame(cards).drop_duplicates("catid")
prices = pd.DataFrame(prices, columns=["catid", "tix"]).drop_duplicates("catid")
prices["price_date"], prices["store"], prices["origin"] = price_date, "cardhoarder", "scryfall"
prices["ingest_date"] = dt.date.fromisoformat(INGEST)
prices = prices[["price_date", "catid", "store", "tix", "origin", "ingest_date"]]
print(f"cards: {len(cards)} MTGO printings, prices: {len(prices)}")

for name in ("cards", "prices"):
    sql = s3.get_object(Bucket=ART, Key=f"sql/ddl/{name}.sql")["Body"].read().decode().replace("{sot_bucket}", SOT)
    athena.run(sql, WG)

cards_schema = pa.schema([("catid", pa.int32()), ("name", pa.string()), ("set_code", pa.string()),
                          ("set_name", pa.string()), ("collector_number", pa.string()), ("rarity", pa.string()),
                          ("image_url", pa.string()), ("scryfall_id", pa.string()), ("mtgjson_uuid", pa.string()),
                          ("updated_at", pa.timestamp("ms"))])
stg, stg_prefix = athena.stage(cards, SOT, "cards", cards_schema, DB, WG)
try:
    # Scryfall is the reference catalog: its fields overwrite; the MTGJSON uuid is kept
    athena.run(f"""
    MERGE INTO {DB}.cards t USING {DB}.{stg} s ON t.catid = s.catid
    WHEN MATCHED THEN UPDATE SET
      name = s.name, set_code = s.set_code, set_name = s.set_name, collector_number = s.collector_number,
      rarity = s.rarity, image_url = s.image_url, scryfall_id = s.scryfall_id, updated_at = s.updated_at
    WHEN NOT MATCHED THEN INSERT VALUES
      (s.catid, s.name, s.set_code, s.set_name, s.collector_number, s.rarity, s.image_url,
       s.scryfall_id, s.mtgjson_uuid, s.updated_at)""", WG)
finally:
    athena.drop_stage(stg, SOT, stg_prefix, DB, WG)

prices_schema = pa.schema([("price_date", pa.date32()), ("catid", pa.int32()), ("store", pa.string()),
                           ("tix", pa.float64()), ("origin", pa.string()), ("ingest_date", pa.date32())])
stg, stg_prefix = athena.stage(prices, SOT, "prices", prices_schema, DB, WG)
try:
    # idempotent: re-running a day overwrites that day's price instead of duplicating it
    athena.run(f"""
    MERGE INTO {DB}.prices t USING {DB}.{stg} s
      ON t.price_date = s.price_date AND t.catid = s.catid AND t.store = s.store
    WHEN MATCHED THEN UPDATE SET tix = s.tix, origin = s.origin, ingest_date = s.ingest_date
    WHEN NOT MATCHED THEN INSERT VALUES
      (s.price_date, s.catid, s.store, s.tix, s.origin, s.ingest_date)""", WG)
finally:
    athena.drop_stage(stg, SOT, stg_prefix, DB, WG)
print("scryfall done")
