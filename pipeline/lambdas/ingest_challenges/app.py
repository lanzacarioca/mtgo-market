"""Lambda - daily MTGO Challenge results (mtgo.com -> SOR).

mtgo.com has no results API. Its monthly listing (decklists?year=&month=) links every event, and
each event page embeds the full results (every deck, standings, CatIDs) as a JSON object assigned
to window.MTGO.decklists.data. This function:
  1. reads the listing of the current month (and of the previous one in the first days of a month);
  2. keeps the Challenges of the tracked formats from the last LOOKBACK_DAYS days that are not in
     the SOR yet;
  3. downloads each page, cuts the JSON object out of it and saves it UNCHANGED to
       s3://<sor>/mtgo/challenges/ingest_date=YYYY-MM-DD/<event_slug>.json
     (the HTML around it is not kept: only the data the site publishes).
An event whose results are not published yet is skipped and tried again on the next run.
At most MAX_EVENTS per run, so a long backlog never hits the 15-minute Lambda limit.

mtgo.com is slow and, under load, sometimes answers a page shell without the JSON object. Such a page
is retried twice; if it still has no data it is left for the next run (it is still not in the SOR).
Only when NO page has the JSON object (mtgo.com changed) does the run FAIL, so the orchestration and
the alarms notice it.
"""
import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import boto3

SOR = os.environ["SOR_BUCKET"]
FORMATS = os.environ.get("FORMATS", "modern,standard,pauper,legacy,pioneer,vintage").split(",")
LOOKBACK_DAYS = int(os.environ.get("LOOKBACK_DAYS", "7"))
MAX_EVENTS = int(os.environ.get("MAX_EVENTS", "40"))
WORKERS = 2          # mtgo.com takes ~10 s to build each page: a couple in parallel, politely
PREFIX = "mtgo/challenges/"
LIST_URL = "https://www.mtgo.com/decklists?year={y}&month={m:02d}"
EVENT_URL = "https://www.mtgo.com/decklist/{slug}"
# mtgo.com answers a slow redirect to clients that do not look like a browser; this one still names the app
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; mtgo-market/1.0)", "Accept": "text/html"}
EVENT_RE = re.compile(r"/decklist/((" + "|".join(FORMATS) + r")-challenge-(?:16|32)-(\d{4}-\d{2}-\d{2})\d+)\b")
DATA_RE = re.compile(r"window\.MTGO\.decklists\.data\s*=\s*")
s3 = boto3.client("s3")


def get(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError) as e:
            print(f"  retry {attempt + 1} {url}: {e}")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"mtgo.com did not answer: {url}")


def known_slugs():
    """Event slugs already in the SOR (any ingest_date still kept)."""
    out = set()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=SOR, Prefix=PREFIX):
        for o in page.get("Contents", []):
            out.add(o["Key"].rsplit("/", 1)[-1].removesuffix(".json"))
    return out


def handler(event, context):
    today = dt.datetime.now(dt.timezone.utc).date()
    since = (today - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    months = {(today.year, today.month)}
    first = today.replace(day=1) - dt.timedelta(days=1)
    if today.day <= LOOKBACK_DAYS:
        months.add((first.year, first.month))

    listed = {}
    for y, m in sorted(months):
        for slug, fmt, day in EVENT_RE.findall(get(LIST_URL.format(y=y, m=m))):
            if day >= since:
                listed[slug] = day
    if not listed:  # there are Challenges every day: an empty listing means the page changed
        raise RuntimeError(f"no Challenge links found in the listing since {since} (site changed?)")
    known = known_slugs()
    todo = sorted((s for s in listed if s not in known), key=lambda s: listed[s])
    print(f"{len(listed)} Challenges in the last {LOOKBACK_DAYS} days, {len(todo)} not in the SOR yet")
    todo = todo[:MAX_EVENTS]

    def fetch(slug):
        for attempt in range(3):
            html = get(EVENT_URL.format(slug=slug))
            time.sleep(1.5)
            m = DATA_RE.search(html)
            if m:
                data, _ = json.JSONDecoder().raw_decode(html, m.end())
                return slug, ("ok" if data.get("decklists") else "not_published"), data
            title = re.search(r"<title>(.*?)</title>", html, re.S)
            print(f"  {slug}: no JSON object (attempt {attempt + 1}: {len(html)} bytes, "
                  f"title {title.group(1).strip()[:60] if title else None!r})")
            time.sleep(10 * (attempt + 1))
        return slug, "no_json", None

    ingest_date = today.isoformat()
    saved, waiting, broken = [], [], []
    with ThreadPoolExecutor(WORKERS) as pool:
        for slug, status, data in pool.map(fetch, todo):
            if status == "ok":
                key = f"{PREFIX}ingest_date={ingest_date}/{slug}.json"
                s3.put_object(Bucket=SOR, Key=key, Body=json.dumps(data, ensure_ascii=False).encode("utf-8"),
                              ContentType="application/json")
                saved.append(slug)
            elif status == "not_published":
                waiting.append(slug)
            else:
                broken.append(slug)
    print(f"saved {len(saved)}, results not published yet {len(waiting)}, "
          f"without the JSON object {len(broken)} (left for the next run)")
    if broken and not saved and not waiting:
        raise RuntimeError(f"no mtgo.com page had window.MTGO.decklists.data (site changed?): {broken}")
    return {"ingest_date": ingest_date, "bucket": SOR, "saved": len(saved), "waiting": len(waiting),
            "failed": len(broken), "events": saved}
