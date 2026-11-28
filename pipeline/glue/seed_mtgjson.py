"""Glue Python shell job - ONE-TIME history seed from MTGJSON (SOR -> SOT).

Reads, from the SOR partition given by --ingest_date:
  mtgjson/all_identifiers/.../AllIdentifiers.json.gz   uuid -> MTGO CatID, name, set, number, rarity
  mtgjson/all_prices/.../AllPrices.json.gz             ~90 days of Cardhoarder MTGO prices per uuid
and MERGEs into the Iceberg tables mtgo_sot.cards and mtgo_sot.prices (foils are left out).

Both files are a single JSON object of 1-2 GB once unzipped, so they are read as a STREAM with
ijson (one card at a time) instead of json.load(), which would need the whole object in memory.

Job arguments: --ingest_date YYYY-MM-DD --sor_bucket ... --sot_bucket ... --artifacts_bucket ... --workgroup ...
The table DDL is read from s3://<artifacts_bucket>/sql/ddl/ (the same files as pipeline/sql/ddl in git).
"""
import datetime as dt
import gzip
import sys

import boto3
import ijson
import pandas as pd
import pyarrow as pa
from awsglue.utils import getResolvedOptions

import athena

args = getResolvedOptions(sys.argv, ["ingest_date", "sor_bucket", "sot_bucket", "artifacts_bucket", "workgroup"])
INGEST = args["ingest_date"]
SOR, SOT, ART, WG = args["sor_bucket"], args["sot_bucket"], args["artifacts_bucket"], args["workgroup"]
DB = "mtgo_sot"
s3 = boto3.client("s3")


def stream(key, path):
    """Yields (key, value) pairs of the JSON object at `path` inside a gzipped S3 file."""
    body = s3.get_object(Bucket=SOR, Key=key)["Body"]
    with gzip.GzipFile(fileobj=body) as f:
        yield from ijson.kvitems(f, path, use_float=True)


def ddl(name):
    sql = s3.get_object(Bucket=ART, Key=f"sql/ddl/{name}.sql")["Body"].read().decode().replace("{sot_bucket}", SOT)
    athena.run(sql, WG)


# ---------- 1. tables (idempotent) ----------
ddl("prices")
ddl("cards")

# ---------- 2. cards: uuid -> CatID and printing details ----------
uuid_cat, cards = {}, []
now = pd.Timestamp.utcnow().tz_localize(None).floor("ms")
for uuid, c in stream(f"mtgjson/all_identifiers/ingest_date={INGEST}/AllIdentifiers.json.gz", "data"):
    catid = (c.get("identifiers") or {}).get("mtgoId")
    if not catid:
        continue  # not on MTGO (or foil-only: foils are left out)
    catid = int(catid)
    uuid_cat[uuid] = catid
    cards.append(dict(catid=catid, name=c.get("name"), set_code=c.get("setCode"), set_name=None,
                      collector_number=c.get("number"), rarity=c.get("rarity"), image_url=None,
                      scryfall_id=(c.get("identifiers") or {}).get("scryfallId"), mtgjson_uuid=uuid,
                      updated_at=now))
cards = pd.DataFrame(cards).drop_duplicates("catid")
print(f"cards: {len(cards)} MTGO printings")

cards_schema = pa.schema([("catid", pa.int32()), ("name", pa.string()), ("set_code", pa.string()),
                          ("set_name", pa.string()), ("collector_number", pa.string()), ("rarity", pa.string()),
                          ("image_url", pa.string()), ("scryfall_id", pa.string()), ("mtgjson_uuid", pa.string()),
                          ("updated_at", pa.timestamp("ms"))])
stg, prefix = athena.stage(cards, SOT, "cards", cards_schema, DB, WG)
try:
    # SCD type 1: a printing already known keeps whatever a newer source (Scryfall) wrote, except blanks
    athena.run(f"""
    MERGE INTO {DB}.cards t USING {DB}.{stg} s ON t.catid = s.catid
    WHEN MATCHED THEN UPDATE SET
      name = coalesce(t.name, s.name), set_code = coalesce(t.set_code, s.set_code),
      collector_number = coalesce(t.collector_number, s.collector_number),
      rarity = coalesce(t.rarity, s.rarity), mtgjson_uuid = s.mtgjson_uuid,
      scryfall_id = coalesce(t.scryfall_id, s.scryfall_id)
    WHEN NOT MATCHED THEN INSERT VALUES
      (s.catid, s.name, s.set_code, s.set_name, s.collector_number, s.rarity, s.image_url,
       s.scryfall_id, s.mtgjson_uuid, s.updated_at)""", WG)
finally:
    athena.drop_stage(stg, SOT, prefix, DB, WG)

# ---------- 3. prices: Cardhoarder retail, non-foil ----------
rows = []
for uuid, p in stream(f"mtgjson/all_prices/ingest_date={INGEST}/AllPrices.json.gz", "data"):
    catid = uuid_cat.get(uuid)
    normal = (((p.get("mtgo") or {}).get("cardhoarder") or {}).get("retail") or {}).get("normal") or {}
    if catid is None or not normal:
        continue
    for day, tix in normal.items():
        if tix:
            rows.append((day, catid, float(tix)))
prices = pd.DataFrame(rows, columns=["price_date", "catid", "tix"]).drop_duplicates(["price_date", "catid"])
prices["price_date"] = pd.to_datetime(prices["price_date"]).dt.date
prices["store"], prices["origin"] = "cardhoarder", "mtgjson"
prices["ingest_date"] = dt.date.fromisoformat(INGEST)
prices = prices[["price_date", "catid", "store", "tix", "origin", "ingest_date"]]
print(f"prices: {len(prices)} rows, {prices['price_date'].min()} to {prices['price_date'].max()}")

prices_schema = pa.schema([("price_date", pa.date32()), ("catid", pa.int32()), ("store", pa.string()),
                           ("tix", pa.float64()), ("origin", pa.string()), ("ingest_date", pa.date32())])
stg, prefix = athena.stage(prices, SOT, "prices", prices_schema, DB, WG)
try:
    # idempotent: a day already loaded (e.g. by Scryfall) is kept; only missing days are inserted
    athena.run(f"""
    MERGE INTO {DB}.prices t USING {DB}.{stg} s
      ON t.price_date = s.price_date AND t.catid = s.catid AND t.store = s.store
    WHEN NOT MATCHED THEN INSERT VALUES
      (s.price_date, s.catid, s.store, s.tix, s.origin, s.ingest_date)""", WG)
finally:
    athena.drop_stage(stg, SOT, prefix, DB, WG)

print("seed done")
