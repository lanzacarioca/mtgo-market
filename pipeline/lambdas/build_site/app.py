"""Lambda - build the site's data (SOT/gold -> site bucket), last step of the daily workflow.

1. (Re)creates the gold views from the SQL files in the artifacts bucket (git is the source of truth).
2. Runs a few Athena queries and writes JSON for the browser:
     public  s3://<site>/data/market.json   staples per format, play rates, price stats, 90-day series
             s3://<site>/data/cards.json    cheapest tradeable printing of every card (wishlist lookups)
             s3://<site>/data/prices.json   current price stats of every printing (portfolio by CatID)
     private s3://<user>/derived/series.json 90-day series of the cards you want or own
             s3://<user>/derived/portfolio_history.json  daily value of today's holdings, up to 12 months
   Nothing personal goes to the site bucket: your wishlist and collection only shape the private file.

Results are read straight from the CSV Athena writes to S3 (much faster than paging GetQueryResults).
"""
import csv
import datetime as dt
import io
import json
import os
import re
import time

import boto3
from boto3.dynamodb.conditions import Key

WG = os.environ["WORKGROUP"]
ART = os.environ["ARTIFACTS_BUCKET"]
SITE = os.environ["SITE_BUCKET"]
USER_BUCKET = os.environ["USER_BUCKET"]
TABLE = os.environ["USER_TABLE"]
athena = boto3.client("athena")
s3 = boto3.client("s3")
table = boto3.resource("dynamodb").Table(TABLE)


def run(sql):
    qid = athena.start_query_execution(QueryString=sql, WorkGroup=WG)["QueryExecutionId"]
    while True:
        q = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = q["Status"]["State"]
        if state in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(1.5)
    if state != "SUCCEEDED":
        raise RuntimeError(f"Athena {state}: {q['Status'].get('StateChangeReason')}\n{sql[:300]}")
    return q["ResultConfiguration"]["OutputLocation"]


NUMBER = re.compile(r"^-?\d+(\.\d+)?(E-?\d+)?$")


def rows(sql):
    """Runs a SELECT and returns its rows as dicts (numbers converted, empty -> None)."""
    loc = run(sql)
    bucket, key = loc.removeprefix("s3://").split("/", 1)
    text = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode("utf-8")
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        for k, v in r.items():
            if v == "":
                r[k] = None
            elif NUMBER.match(v):   # only real numbers: a card named "Infinity" stays a string
                r[k] = int(v) if v.lstrip("-").isdigit() else float(v)
        out.append(r)
    return out


def put_json(bucket, key, obj, max_age=3600):
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(obj, separators=(",", ":")).encode(),
                  ContentType="application/json", CacheControl=f"max-age={max_age}")


def query_items(pk):
    items, kw = [], {"KeyConditionExpression": Key("PK").eq(pk)}
    while True:
        r = table.query(**kw)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            return items
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]


def series(catids):
    if not catids:
        return {}
    ids = ",".join(str(int(c)) for c in sorted(catids))
    out = {}
    for r in rows(f"""SELECT catid, cast(price_date AS varchar) AS d, tix FROM mtgo_sot.prices
                      WHERE price_date > current_date - INTERVAL '90' DAY AND catid IN ({ids})
                      ORDER BY catid, price_date"""):
        out.setdefault(str(r["catid"]), []).append([r["d"], r["tix"]])
    return out


TICKET = 1   # Event Ticket: the currency itself, always 1 Tix


def portfolio_history(holdings, days=365):
    """Daily value of what you hold today, priced on each past day: [[date, tix], ...] up to `days` back.
    A printing with no price on a day keeps its last known price (its first one, before it was listed),
    so the curve moves with the market only, never because a card enters or leaves the data."""
    held = {c: q for c, q in holdings.items() if c != TICKET and q > 0}
    tickets = holdings.get(TICKET, 0)
    if not held:
        return []
    ids = ",".join(str(int(c)) for c in sorted(held))
    by_day, first = {}, {}
    for r in rows(f"""SELECT catid, cast(price_date AS varchar) AS d, tix FROM mtgo_sot.prices
                      WHERE price_date > current_date - INTERVAL '{int(days)}' DAY AND catid IN ({ids})
                        AND tix IS NOT NULL ORDER BY price_date"""):
        by_day.setdefault(r["d"], {})[r["catid"]] = r["tix"]
        first.setdefault(r["catid"], r["tix"])
    last, out = dict(first), []
    for d in sorted(by_day):
        last.update(by_day[d])
        out.append([d, round(sum(last.get(c, 0) * q for c, q in held.items()) + tickets, 2)])
    return out


STAT_COLS = ("tix", "change_7d_pct", "change_30d_pct", "vs_median_pct", "range_pct", "pct", "sma30",
             "sma30_prev", "low_12m", "median_12m", "high_12m", "days")


def handler(event, context):
    # 1. views from git
    views = s3.list_objects_v2(Bucket=ART, Prefix="sql/views/").get("Contents", [])
    for v in sorted(views, key=lambda o: o["Key"]):
        run(s3.get_object(Bucket=ART, Key=v["Key"])["Body"].read().decode("utf-8"))
    print(f"{len(views)} views refreshed")

    # 2. market: staples and the decks behind them
    staples = rows("SELECT * FROM mtgo_gold.staples ORDER BY format, play_pct DESC")
    decks = rows("""SELECT format, count(DISTINCT event_slug) AS events,
                           count(DISTINCT event_slug || '#' || cast(deck_no AS varchar)) AS decks
                    FROM mtgo_sot.deck_cards WHERE event_date > current_date - INTERVAL '30' DAY
                    GROUP BY format""")
    staple_ids = {r["catid"] for r in staples if r["catid"]}
    market = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
              "formats": {d["format"]: {"events": d["events"], "decks": d["decks"]} for d in decks},
              "staples": staples, "series": series(staple_ids)}
    put_json(SITE, "data/market.json", market)

    # 3. every card's cheapest tradeable printing (wishlist) and every printing's stats (portfolio)
    cards = rows("SELECT name, front_name, catid, set_code, set_name, image_url, " + ", ".join(STAT_COLS) +
                 " FROM mtgo_gold.card_cheapest")
    put_json(SITE, "data/cards.json", {r["name"]: r for r in cards})          # read by the API, not the browser
    put_json(SITE, "data/names.json", sorted(r["name"] for r in cards))       # wishlist search box
    prices = rows("""SELECT s.catid, c.name, c.set_code, c.set_name, c.image_url, """ +
                  ", ".join(f"s.{c}" for c in STAT_COLS) + """
                     FROM mtgo_gold.printing_stats s JOIN mtgo_sot.cards c ON c.catid = s.catid
                     WHERE s.last_date >= current_date - INTERVAL '3' DAY""")
    put_json(SITE, "data/prices.json", {str(r["catid"]): r for r in prices})  # read by the API, not the browser

    # 4. private: series of the cards you want (their cheapest printing) or own
    by_name = {r["name"]: r["catid"] for r in cards}
    by_front = {r["front_name"]: r["catid"] for r in cards}
    wanted = {by_name.get(w["SK"]) or by_front.get(w["SK"]) for w in query_items("WISH")}
    holdings = {}
    for c in query_items("COLL"):
        holdings[int(c["SK"])] = holdings.get(int(c["SK"]), 0) + int(c["qty"])
    mine = (wanted | set(holdings)) - {None}
    put_json(USER_BUCKET, "derived/series.json", series(mine), max_age=0)
    history = portfolio_history(holdings)
    put_json(USER_BUCKET, "derived/portfolio_history.json", history, max_age=0)

    print(f"staples {len(staples)}, cards {len(cards)}, printings {len(prices)}, personal series {len(mine)}, "
          f"portfolio history {len(history)} days")
    return {"staples": len(staples), "cards": len(cards), "printings": len(prices)}
