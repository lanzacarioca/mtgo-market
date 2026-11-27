"""Price sources (all in Tix, the stores' SELL price):

- Scryfall : today's Cardhoarder price and the CatID (mtgo_id) of every MTGO printing.
- MTGJSON  : daily Cardhoarder history (~90 days), from AllPrices.json.gz.
- GoatBots : price-history*.zip files downloaded MANUALLY from their website (their robots.txt
             disallows automated downloads). Each zip has one .txt per day holding
             JSON {CatID: price}. Yearly (price-history-YYYY.zip) and daily (price-history.zip).

Everything is stored in price(source, day, catid, tix). CatID = the printing's id on MTGO.

Cross-check: if data/goatbots/card-definitions.zip exists (GoatBots' CatID -> card dictionary),
the CatIDs coming from Scryfall are validated against it.

data/ folder:
    market.db          database (accumulated history)
    goatbots/yearly/   GoatBots yearly zips  - permanent source, keep them
    goatbots/daily/    daily zips, renamed with their date
    cache/             MTGJSON (AllPrices + set files) - safe to delete, re-downloaded
"""
import glob
import gzip
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HEADERS = {"User-Agent": "mtgo-market/1.0", "Accept": "application/json"}
MTGJSON = "https://mtgjson.com/api/v5"
SCRYFALL_DELAY = 0.25  # Scryfall asks for a pause between calls and answers 429 otherwise


# ---------- HTTP ----------
def http_json(url, tries=5):
    for t in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS)) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = float(e.headers.get("Retry-After") or 2 ** (t + 1))
                print(f"  Scryfall rate limit, waiting {wait:.0f}s...")
                time.sleep(wait)
                continue
            if e.code == 404:
                return None
            raise
    raise RuntimeError(f"gave up after {tries} attempts: {url}")


def download(url, path, max_age_h):
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age_h * 3600:
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    print(f"  downloading {url.rsplit('/', 1)[-1]} ...")
    tmp = path + ".part"
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS)) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    os.replace(tmp, path)
    return path


# ---------- database ----------
def schema(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS printing (catid INTEGER PRIMARY KEY, card TEXT, set_code TEXT,
                                         set_name TEXT, number TEXT, img TEXT);
    -- printings of the user's collection (see portfolio.py); foil = 1 for a foil CatID
    CREATE TABLE IF NOT EXISTS collection_card (catid INTEGER PRIMARY KEY, card TEXT, set_code TEXT,
                                                set_name TEXT, number TEXT, img TEXT, foil INTEGER);
    CREATE TABLE IF NOT EXISTS price (source TEXT, day TEXT, catid INTEGER, tix REAL,
                                      PRIMARY KEY (source, day, catid));
    -- which GoatBots (day, catid) pairs were already read: avoids re-reading, tolerates repeated/updated zips
    CREATE TABLE IF NOT EXISTS goat_read (day TEXT, catid INTEGER, PRIMARY KEY (day, catid));
    """)


# ---------- Scryfall ----------
def scryfall(con, names, day):
    """Maps every (non-foil) MTGO printing of each card and stores today's Cardhoarder price."""
    print(f"Scryfall: {len(names)} cards...")
    for name in names:
        url = "https://api.scryfall.com/cards/search?" + urllib.parse.urlencode(
            {"q": f'!"{name}" game:mtgo', "unique": "prints"})
        first = True
        while url:
            data = http_json(url)
            if data is None:
                print(f"  ! card not found: {name}")
                break
            if first:  # re-map from scratch (clears wrong printings from older runs)
                con.execute("DELETE FROM printing WHERE card=?", (name,))
                first = False
            for c in data["data"]:
                if not c.get("mtgo_id"):
                    continue
                # an exact search also matches FACES of other cards: "Emeritus of Ideation // Ancestral Recall"
                # is a different card, not Ancestral Recall. Only accept a full-name match, or the FRONT
                # face of a double-faced card (MTGO .dek files name DFCs by their front face only).
                if name.lower() not in (c["name"].lower(), c["name"].split(" // ")[0].lower()):
                    continue
                # only the image LINK (Scryfall CDN); the browser downloads and caches it
                uris = c.get("image_uris") or (c.get("card_faces") or [{}])[0].get("image_uris") or {}
                con.execute("INSERT OR REPLACE INTO printing VALUES (?,?,?,?,?,?)",
                            (c["mtgo_id"], name, c["set"].upper(), c.get("set_name"), c.get("collector_number"),
                             uris.get("normal")))
                tix = (c.get("prices") or {}).get("tix")
                if tix is not None:
                    con.execute("INSERT OR REPLACE INTO price VALUES ('cardhoarder',?,?,?)",
                                (day, c["mtgo_id"], float(tix)))
            url = data.get("next_page") if data.get("has_more") else None
            time.sleep(SCRYFALL_DELAY)
    con.commit()


def check_goat_definitions(con, goat_dir):
    """Validates mapped CatIDs against GoatBots' card-definitions.zip (when present).
    A CatID whose GoatBots name is a different card is dropped, with a warning."""
    path = os.path.join(goat_dir, "card-definitions.zip")
    if not os.path.exists(path):
        return
    try:
        with zipfile.ZipFile(path) as z:
            defs = json.loads(z.read(z.infolist()[0]))
    except (zipfile.BadZipFile, ValueError, IndexError):
        print("  ! card-definitions.zip is unreadable, check skipped")
        return
    norm = lambda s: s.lower().split(" // ")[0]
    bad = []
    for catid, card in con.execute("SELECT catid, card FROM printing").fetchall():
        g = defs.get(str(catid))
        if g and norm(g.get("name", "")) != norm(card):
            bad.append((catid, card, g.get("name")))
    for catid, card, gname in bad:
        print(f"  ! CatID {catid}: Scryfall says '{card}', GoatBots says '{gname}' - dropped")
        con.execute("DELETE FROM printing WHERE catid=?", (catid,))
    con.commit()


# ---------- MTGJSON ----------
def _scan_gz(path, uuids):
    """Extracts the '"<uuid>": {...}' objects from the gzipped JSON without loading the whole file."""
    keys = {f'"{u}":'.encode(): u for u in uuids}
    found, buf = {}, b""
    with gzip.open(path, "rb") as f:
        while keys:
            chunk = f.read(8 << 20)
            buf += chunk
            for k, u in list(keys.items()):
                i = buf.find(k)
                if i < 0:
                    continue
                start, depth = i + len(k), 0
                for j in range(start, len(buf)):
                    ch = buf[j]
                    if ch == 0x7B:
                        depth += 1
                    elif ch == 0x7D:
                        depth -= 1
                        if depth == 0:
                            found[u] = json.loads(buf[start:j + 1])
                            del keys[k]
                            break
            if not chunk:
                break
            buf = buf[-200_000:]  # keep the tail for objects that cross the chunk boundary
    return found


def tracked(con):
    """{catid: set_code} of every printing with price history: wishlist + collection."""
    return dict(con.execute("SELECT catid, set_code FROM printing UNION "
                            "SELECT catid, set_code FROM collection_card WHERE set_code IS NOT NULL"))


def mtgjson(con, cache_dir, max_age_h):
    """Cardhoarder history (~90 days) for every tracked printing, foils included
    (a foil has its own CatID: MTGJSON's mtgoFoilId, priced under retail.foil)."""
    printings = tracked(con)
    if not printings:
        return
    uuid_cat = {}  # uuid -> [(catid, "normal" | "foil")]
    for code in sorted(set(printings.values())):
        try:
            p = download(f"{MTGJSON}/{code}.json.gz", os.path.join(cache_dir, "mtgjson_sets", f"{code}.json.gz"),
                         max_age_h=24 * 30)
        except urllib.error.HTTPError as e:
            print(f"  ! MTGJSON has no set {code} ({e.code}), skipped")
            continue
        for c in json.load(gzip.open(p))["data"]["cards"]:
            ids = c.get("identifiers", {})
            for key, kind in (("mtgoId", "normal"), ("mtgoFoilId", "foil")):
                if ids.get(key) and int(ids[key]) in printings:
                    uuid_cat.setdefault(c["uuid"], []).append((int(ids[key]), kind))
    allp = download(f"{MTGJSON}/AllPrices.json.gz", os.path.join(cache_dir, "AllPrices.json.gz"), max_age_h)
    print(f"MTGJSON: reading history for {sum(map(len, uuid_cat.values()))} printings...")
    rows = []
    for u, obj in _scan_gz(allp, uuid_cat).items():
        retail = obj.get("mtgo", {}).get("cardhoarder", {}).get("retail") or {}
        for catid, kind in uuid_cat[u]:
            rows += [("cardhoarder", d, catid, p) for d, p in (retail.get(kind) or {}).items() if p]
    # INSERT OR IGNORE: today's Scryfall price takes priority over MTGJSON's
    con.executemany("INSERT OR IGNORE INTO price VALUES (?,?,?,?)", rows)
    con.commit()
    print(f"  {len(rows)} data points")


# ---------- GoatBots ----------
RE_DAY = re.compile(r"(\d{4}-\d{2}-\d{2})")
RE_YEARLY = re.compile(r"price-history-(\d{4})\.zip$")


def _zip_days(path):
    """{day: ZipInfo} for price-history-YYYY-MM-DD.txt entries (everything else is ignored)."""
    with zipfile.ZipFile(path) as z:
        return {m.group(1): i for i in z.infolist()
                if (m := RE_DAY.search(i.filename)) and i.file_size < 50 << 20}


def _organize(inboxes, goat_dir):
    """Moves loose zips (project root or data/goatbots/) into yearly/ or daily/."""
    yearly, daily = os.path.join(goat_dir, "yearly"), os.path.join(goat_dir, "daily")
    os.makedirs(yearly, exist_ok=True)
    os.makedirs(daily, exist_ok=True)
    for folder in inboxes:
        defs = os.path.join(folder, "card-definitions.zip")
        if folder != goat_dir and os.path.exists(defs):  # CatID -> card dictionary (used by the cross-check)
            os.replace(defs, os.path.join(goat_dir, "card-definitions.zip"))
            print("  GoatBots: card-definitions.zip -> data/goatbots/")
        for p in glob.glob(os.path.join(folder, "price-history*.zip")):
            name = os.path.basename(p)
            try:
                days = _zip_days(p)
            except zipfile.BadZipFile:
                print(f"  ! {name}: corrupted zip, ignored (download it again)")
                continue
            if not days:
                print(f"  ! {name}: no daily files inside, ignored")
                continue
            if RE_YEARLY.search(name):
                dest = os.path.join(yearly, name)  # a newer yearly file replaces the old one (it has more days)
            else:
                dest = os.path.join(daily, f"price-history-{max(days)}.zip")
            os.replace(p, dest)
            print(f"  GoatBots: {name} -> {os.path.relpath(dest, goat_dir)}")


def goatbots(con, inboxes, goat_dir):
    """Organizes the zips and imports only the (day, card) pairs not read yet."""
    _organize(inboxes, goat_dir)
    catids = set(tracked(con))
    read = {}
    for day, c in con.execute("SELECT day, catid FROM goat_read"):
        read.setdefault(day, set()).add(c)
    zips = sorted(glob.glob(os.path.join(goat_dir, "yearly", "*.zip"))) + \
        sorted(glob.glob(os.path.join(goat_dir, "daily", "*.zip")))
    total_days = total_prices = 0
    for p in zips:
        try:
            days = _zip_days(p)
        except zipfile.BadZipFile:
            print(f"  ! {os.path.basename(p)}: corrupted zip, ignored")
            continue
        pending = {d: catids - read.get(d, set()) for d in days}
        pending = {d: need for d, need in pending.items() if need}
        if not pending:
            continue
        rows, marks = [], []
        with zipfile.ZipFile(p) as z:
            for d, need in pending.items():
                try:
                    data = json.loads(z.read(days[d]))
                except (ValueError, zipfile.BadZipFile) as e:
                    print(f"  ! {os.path.basename(p)} {d}: unreadable file ({e.__class__.__name__}), skipped")
                    continue
                for c in need:
                    v = data.get(str(c))
                    if isinstance(v, (int, float)) and v > 0:
                        rows.append(("goatbots", d, c, float(v)))
                    marks.append((d, c))
                read.setdefault(d, set()).update(need)
        con.executemany("INSERT OR REPLACE INTO price VALUES (?,?,?,?)", rows)
        con.executemany("INSERT OR IGNORE INTO goat_read VALUES (?,?)", marks)
        con.commit()
        total_days += len(pending)
        total_prices += len(rows)
        print(f"  GoatBots {os.path.basename(p)}: {len(pending)} day(s), {len(rows)} prices")
    if total_days:
        print(f"GoatBots: {total_days} day(s) read, {total_prices} new prices")
