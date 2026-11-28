"""Glue Python shell job - GoatBots card definitions (SOR -> SOT tradeable_printings).

Reads goatbots/card_definitions/ingest_date=YYYY-MM-DD/card-definitions.zip from the SOR (one JSON
object {catid: {name, cardset, rarity, version, foil}}, uploaded by hand) and MERGEs the non-foil
printings into mtgo_sot.tradeable_printings: new CatIDs are inserted, known ones get last_seen updated.

Job arguments: --ingest_date YYYY-MM-DD --sor_bucket --sot_bucket --artifacts_bucket --workgroup
"""
import datetime as dt
import io
import json
import sys
import zipfile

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

key = f"goatbots/card_definitions/ingest_date={INGEST}/card-definitions.zip"
with zipfile.ZipFile(io.BytesIO(s3.get_object(Bucket=SOR, Key=key)["Body"].read())) as z:
    defs = json.loads(z.read(z.infolist()[0]))

day = dt.date.fromisoformat(INGEST)
df = pd.DataFrame([(int(catid), d.get("name"), d.get("cardset"), d.get("rarity"))
                   for catid, d in defs.items() if not d.get("foil")],
                  columns=["catid", "name", "set_code", "rarity"]).drop_duplicates("catid")
df["first_seen"], df["last_seen"] = day, day
print(f"tradeable printings (non-foil): {len(df)}")

sql = s3.get_object(Bucket=ART, Key="sql/ddl/tradeable_printings.sql")["Body"].read().decode().replace("{sot_bucket}", SOT)
athena.run(sql, WG)
schema = pa.schema([("catid", pa.int32()), ("name", pa.string()), ("set_code", pa.string()),
                    ("rarity", pa.string()), ("first_seen", pa.date32()), ("last_seen", pa.date32())])
stg, prefix = athena.stage(df, SOT, "tradeable_printings", schema, DB, WG)
try:
    athena.run(f"""
    MERGE INTO {DB}.tradeable_printings t USING {DB}.{stg} s ON t.catid = s.catid
    WHEN MATCHED THEN UPDATE SET name = s.name, set_code = s.set_code, rarity = s.rarity, last_seen = s.last_seen
    WHEN NOT MATCHED THEN INSERT VALUES (s.catid, s.name, s.set_code, s.rarity, s.first_seen, s.last_seen)""", WG)
finally:
    athena.drop_stage(stg, SOT, prefix, DB, WG)
print("goatbots definitions done")
