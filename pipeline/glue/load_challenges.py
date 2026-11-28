"""Glue Python shell job - MTGO Challenges (SOR -> SOT deck_cards).

Reads one SOR partition (--ingest_date) of one dataset (--dataset):
  challenges_backfill  mtgo/challenges_backfill/ingest_date=.../decks.jsonl.gz
                       first load, exported from the local app: one deck per line
  challenges           mtgo/challenges/ingest_date=.../<event_slug>.json
                       daily ingestion: each event's JSON exactly as mtgo.com publishes it
and MERGEs one row per (event, deck, card) into the Iceberg table mtgo_sot.deck_cards.

Job arguments: --dataset --ingest_date YYYY-MM-DD --sor_bucket --sot_bucket --artifacts_bucket --workgroup
"""
import datetime as dt
import gzip
import json
import sys

import boto3
import pandas as pd
import pyarrow as pa
from awsglue.utils import getResolvedOptions

import athena

args = getResolvedOptions(sys.argv, ["dataset", "ingest_date", "sor_bucket", "sot_bucket",
                                     "artifacts_bucket", "workgroup"])
DATASET, INGEST = args["dataset"], args["ingest_date"]
SOR, SOT, ART, WG = args["sor_bucket"], args["sot_bucket"], args["artifacts_bucket"], args["workgroup"]
DB = "mtgo_sot"
FORMATS = {"modern", "standard", "pauper", "legacy", "pioneer", "vintage"}
s3 = boto3.client("s3")


def card_name(name):
    # MTGO writes split cards as "Fire/Ice"; Scryfall (and the cards table) as "Fire // Ice"
    return name.replace(" // ", "/").replace("/", " // ").strip()


def keys(prefix):
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=SOR, Prefix=prefix):
        for o in page.get("Contents", []):
            yield o["Key"]


def read(key):
    body = s3.get_object(Bucket=SOR, Key=key)["Body"].read()
    return gzip.decompress(body).decode("utf-8") if key.endswith(".gz") else body.decode("utf-8")


rows = []
prefix = f"mtgo/{DATASET}/ingest_date={INGEST}/"
if DATASET == "challenges_backfill":
    for key in keys(prefix):
        for line in read(key).splitlines():
            d = json.loads(line)
            for c in d["cards"]:
                rows.append((d["event_date"], d["format"], d["event_slug"], d["deck_no"],
                             card_name(c["name"]), c["main"], c["side"], d["origin"]))
elif DATASET == "challenges":
    for key in keys(prefix):
        slug = key.rsplit("/", 1)[-1].removesuffix(".json")
        fmt = slug.split("-", 1)[0]
        if fmt not in FORMATS:
            continue
        event = json.loads(read(key))
        day = event["starttime"][:10]
        for n, deck in enumerate(event.get("decklists") or []):
            cards = {}
            for c in (deck.get("main_deck") or []) + (deck.get("sideboard_deck") or []):
                name = card_name((c.get("card_attributes") or {}).get("card_name") or "")
                if not name:
                    continue
                main, side = cards.get(name, (0, 0))
                qty = int(c.get("qty") or 0)
                cards[name] = (main, side + qty) if str(c.get("sideboard")).lower() == "true" else (main + qty, side)
            rows += [(day, fmt, slug, n, name, m, s, "mtgo") for name, (m, s) in cards.items()]
else:
    raise ValueError(f"unknown dataset {DATASET}")

if not rows:
    print(f"nothing in s3://{SOR}/{prefix}")
    sys.exit(0)

df = pd.DataFrame(rows, columns=["event_date", "format", "event_slug", "deck_no", "card_name",
                                 "main_qty", "side_qty", "origin"])
df["event_date"] = pd.to_datetime(df["event_date"]).dt.date
df["ingest_date"] = dt.date.fromisoformat(INGEST)
df = df.drop_duplicates(["event_slug", "deck_no", "card_name"])
print(f"deck_cards: {len(df)} rows, {df['event_slug'].nunique()} events, "
      f"{df[['event_slug', 'deck_no']].drop_duplicates().shape[0]} decks")

sql = s3.get_object(Bucket=ART, Key="sql/ddl/deck_cards.sql")["Body"].read().decode().replace("{sot_bucket}", SOT)
athena.run(sql, WG)

schema = pa.schema([("event_date", pa.date32()), ("format", pa.string()), ("event_slug", pa.string()),
                    ("deck_no", pa.int32()), ("card_name", pa.string()), ("main_qty", pa.int32()),
                    ("side_qty", pa.int32()), ("origin", pa.string()), ("ingest_date", pa.date32())])
stg, stg_prefix = athena.stage(df, SOT, "deck_cards", schema, DB, WG)
try:
    # idempotent: an event already loaded is replaced row by row, never duplicated
    athena.run(f"""
    MERGE INTO {DB}.deck_cards t USING {DB}.{stg} s
      ON t.event_slug = s.event_slug AND t.deck_no = s.deck_no AND t.card_name = s.card_name
    WHEN MATCHED THEN UPDATE SET main_qty = s.main_qty, side_qty = s.side_qty,
      origin = s.origin, ingest_date = s.ingest_date
    WHEN NOT MATCHED THEN INSERT VALUES
      (s.event_date, s.format, s.event_slug, s.deck_no, s.card_name, s.main_qty, s.side_qty,
       s.origin, s.ingest_date)""", WG)
finally:
    athena.drop_stage(stg, SOT, stg_prefix, DB, WG)
print("challenges done")
