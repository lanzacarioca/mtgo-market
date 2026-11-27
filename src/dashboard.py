"""Builds the HTML dashboard from the analysis.

Look and feel: minimal, screener-style UI (summary tiles, opportunity cards, sortable table),
light and dark themes following the OS setting. Font: Inter (Google Fonts, OFL, free) with
tabular figures for every number.
"""
import html
import json

from .analysis import MIN_PRICE, SIGNAL_ORDER

STORE = {"goatbots": "GoatBots", "cardhoarder": "Cardhoarder"}
ABBR = {"goatbots": "GB", "cardhoarder": "CH"}
esc = html.escape
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ---------- formatting ----------
def f2(v):
    if v is None:
        return "–"
    return f"{v:,.3f}" if 0 < abs(v) < 0.1 else f"{v:,.2f}"  # pennies: 3 decimals, like the stores


def pct_html(v, buyer=False):
    """Change with an arrow. buyer=True: below = green (good for whoever is buying)."""
    if v is None:
        return '<span class="muted">–</span>'
    cls = "up" if v > 0.05 else "down" if v < -0.05 else "muted"
    if buyer and cls != "muted":
        cls = "down" if cls == "up" else "up"
    arrow = "▲" if v > 0.05 else "▼" if v < -0.05 else ""
    return f'<span class="{cls}">{arrow}&#8239;{f2(abs(v))}%</span>'


def fdate(d):
    """'2026-11-27' -> "Nov 27 '26"."""
    return f"{MONTHS[int(d[5:7]) - 1]} {int(d[8:10])} '{d[2:4]}" if d else "—"


def badge(c):
    if not c.get("signal"):
        return '<span class="seal none">No history</span>'
    _, cls, icon, label = c["signal"]
    return f'<span class="seal {cls}"><i>{icon}</i>{label}</span>'


def printing_html(c, long=True):
    """Analyzed printing: 'SOS · Secrets of Strixhaven · #63'."""
    p = c["printing"]
    parts = [p["set_code"]] + ([p["set_name"]] if long and p["set_name"] != p["set_code"] else [])
    if p["number"]:
        parts.append(f"#{p['number']}")
    return " · ".join(esc(x) for x in parts)


TAGS = [  # alert prefix -> short tag
    ("Recent printing", "new printing"), ("Oversold", "low RSI"),
    ("Overbought", "high RSI"), ("Cheap for the year", "still falling"),
]


def tags_html(c):
    out = []
    if c.get("stale"):
        out.append(f'<span class="tag" title="Last known price is from {fdate(c["last_day"])}">⚠ old price</span>')
    for a in c.get("alerts", []):
        short = next((t for k, t in TAGS if a.startswith(k)), a.split(":")[0])
        out.append(f'<span class="tag" title="{esc(a)}">⚠ {esc(short)}</span>')
    return "".join(out)


TREND = {"up": ("up", "↗", "Up"), "sideways": ("muted", "→", "Sideways"), "down": ("down", "↘", "Down")}


def trend_html(c):
    cls, icon, label = TREND[c["trend"]]
    return f'<span class="{cls}" title="Price vs the 30-day moving average and its slope">{icon} {label}</span>'


def rsi_html(c):
    r = c.get("rsi")
    if r is None:
        return '<span class="muted">–</span>'
    cls = "rsi-hi" if r >= 70 else "rsi-lo" if r <= 30 else ""
    return f'<span class="rsi {cls}" title="RSI(14): below 30 oversold, above 70 overbought">{r:.0f}</span>'


def img_html(c):
    url = c["printing"].get("img")
    if not url:
        return '<div class="cardimg empty">no image</div>'
    # no link: hovering shows the card at real size (same popup as the table)
    return (f'<div class="imgframe" data-img="{esc(url)}">'
            f'<img class="cardimg" src="{esc(url)}" alt="{esc(c["card"])} ({esc(c["printing"]["set_code"])})" loading="lazy"></div>')


# ---------- charts ----------
def sma_series(pts, n=30):
    """Point-by-point n-day moving average (None until n days are available)."""
    out, total = [], 0.0
    for i, (_, p) in enumerate(pts):
        total += p
        if i >= n:
            total -= pts[i - n][1]
        out.append(total / n if i >= n - 1 else None)
    return out


def chart(c, W=420, H=150, P=(8, 6, 20, 6)):
    t, r, b, l = P
    pts = c["pts"]
    ys = [p for _, p in pts]
    lo, hi = min(ys), max(ys)
    pad = (hi - lo) * 0.08 or max(hi * 0.05, 0.05)
    lo, hi = lo - pad, hi + pad
    n = len(pts)
    X = lambda i: l + (W - l - r) * (i / (n - 1) if n > 1 else .5)
    Y = lambda v: t + (H - t - b) * (1 - (v - lo) / (hi - lo))
    path = lambda a, z: " ".join(f"{'M' if i == a else 'L'}{X(i):.1f},{Y(ys[i]):.1f}" for i in range(a, z))
    line = path(0, n)
    area = f"{line} L{X(n - 1):.1f},{H - b} L{X(0):.1f},{H - b} Z"
    # k = first point with an actual Cardhoarder price; before it the line is adjusted GoatBots
    k = next((i for i, (d, _) in enumerate(pts) if c.get("factor") and d >= c["actual_start"]), 0)
    lines = (f'<path d="{path(0, k + 1)}" class="ln adj"/><path d="{path(k, n)}" class="ln"/>' if k
             else f'<path d="{line}" class="ln"/>')
    my = Y(c["median"])
    gid = f"g{abs(hash(c['card'])) % 10**8}"
    return f"""<svg viewBox="0 0 {W} {H}" class="chart" data-pts='{esc(json.dumps(pts))}' data-geo='{json.dumps([l, r, t, b, lo, hi])}' data-k="{k}"
 role="img" aria-label="12-month price history of {esc(c['card'])}">
<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" class="ga"/><stop offset="1" class="gb"/></linearGradient></defs>
<path d="{area}" fill="url(#{gid})"/>
<line x1="{l}" x2="{W - r}" y1="{my:.1f}" y2="{my:.1f}" class="med"/>
{lines}
<circle cx="{X(n - 1):.1f}" cy="{Y(ys[-1]):.1f}" r="3.5" class="dot"/>
<text x="{l}" y="{H - 4}" class="ax">{fdate(pts[0][0])}</text>
<text x="{W - r}" y="{H - 4}" class="ax" text-anchor="end">{fdate(pts[-1][0])}</text>
<g class="hv" visibility="hidden"><line class="xh" y1="{t}" y2="{H - b}"/><circle class="hd" r="4"/></g>
</svg>"""


def spark(pts, W=84, H=24):
    pts = pts[-90:]
    ys = [p for _, p in pts]
    lo, hi = min(ys), max(ys)
    hi = hi if hi > lo else lo + 1
    n = len(ys)
    d = " ".join(f"{'M' if i == 0 else 'L'}{2 + (W - 4) * i / max(n - 1, 1):.1f},{2 + (H - 4) * (1 - (v - lo) / (hi - lo)):.1f}"
                 for i, v in enumerate(ys))
    trend = "up" if ys[-1] > ys[0] else "down" if ys[-1] < ys[0] else "flat"
    return f'<svg viewBox="0 0 {W} {H}" class="spark {trend}" aria-hidden="true"><path d="{d}"/></svg>'


def range_bar(c):
    lo, hi = c["low"], c["high"]
    span = (hi - lo) or 1
    pos = (c["price"] - lo) / span * 100
    med = (c["median"] - lo) / span * 100
    return (f'<div class="rng" title="Low {f2(lo)} · Median {f2(c["median"])} · High {f2(hi)} · Today {f2(c["price"])}">'
            f'<span class="rmed" style="left:{med:.1f}%"></span><span class="rcur" style="left:{pos:.1f}%"></span></div>')


# ---------- blocks ----------
def details(c):
    """Everything that is not on screen, as a hover tooltip."""
    stores = ", ".join(f"{STORE[s]} {f2(v)}" for s, v in sorted(c["stores"].items(), key=lambda x: x[1]))
    vol = f"{f2(c['vol'])}%" if c.get("vol") is not None else "–"
    rsi = f"{c['rsi']:.0f}" if c.get("rsi") is not None else "–"
    lines = [f"Stores: {stores}", f"12m: low {f2(c['low'])} · median {f2(c['median'])} · high {f2(c['high'])}",
             f"Trend: {TREND[c['trend']][2]} · RSI {rsi} · volatility {vol} · from high {f2(c['drawdown'])}%"]
    if c.get("factor"):
        lines.append(f"Dashed line: GoatBots adjusted x{f2(c['factor'])}")
    lines += c.get("alerts", [])
    return esc("\n".join(lines))


def tiles(cards, meta, cheap=()):
    ok = [c for c in cards if not c["no_data"]]
    total = sum(c["best"] * c["qty"] for c in ok)
    total_med = sum(c["median"] * c["qty"] for c in ok)
    buys = [c for c in ok if c["signal"] and c["signal"][1] in ("strong", "good")]
    diff = (total - total_med) / total_med * 100 if total_med else 0
    return f"""<div class="tiles">
<div class="tile"><div class="tl">Wishlist cost</div><div class="tv">{f2(total)} <small>Tix</small></div></div>
<div class="tile"><div class="tl">Good prices</div><div class="tv">{len(buys)} <small>/ {len(ok)}</small></div></div>
<div class="tile" title="At the 12-month median the wishlist would cost {f2(total_med)} Tix"><div class="tl">vs 12-month median</div>
<div class="tv">{pct_html(diff, True)}</div></div>
</div>"""


def opp_card(c, rank):
    runner = '<span class="runner" title="Fewer than 6 cards have a good price today; this is the closest one">Next in line</span>' \
        if c.get("runner_up") else badge(c)
    warn = f'<span class="warn" title="{esc(chr(10).join(c["alerts"]))}">⚠</span>' if c.get("alerts") else ""
    return f"""<article class="opp{' runner-up' if c.get('runner_up') else ''}" title="{details(c)}">
<div class="head2">{img_html(c)}<div class="head2r">
<h3>{esc(c['card'])} {warn}</h3>
<div class="ver">{printing_html(c, False)}</div>
<div class="px">{f2(c['best'])} <small>Tix</small></div>
<div class="chg">{pct_html(c['vs_median'], True)} <span class="muted">vs median</span></div>
<div>{runner}</div>
</div></div>
<div class="chartbox">{chart(c)}<div class="tip" hidden></div></div>
</article>"""


def table(cards):
    rows = []
    ncols = 8
    for c in sorted(cards, key=lambda c: (c["no_data"], c.get("vs_median", 0))):
        if c["no_data"]:
            rows.append(f'<tr><td class="nm">{esc(c["card"])}</td>'
                        f'<td colspan="{ncols - 1}" class="muted">no price data</td></tr>')
            continue
        sig = c["signal"]
        warn = f' <span class="warn" title="{esc(chr(10).join(c["alerts"]))}">⚠</span>' if c.get("alerts") else ""
        qty = f'<small>× {c["qty"]}</small>' if c["qty"] > 1 else ""
        rows.append(f"""<tr title="{details(c)}">
<td class="nm" data-v="{esc(c['card'])}" data-img="{esc(c['printing'].get('img') or '')}">{esc(c['card'])}{warn}<small>{printing_html(c, False)}</small></td>
<td class="n" data-v="{c['best']}">{f2(c['best'])}{qty}</td>
<td class="n" data-v="{c['change'].get(30, '')}">{pct_html(c['change'].get(30))}</td>
<td class="n" data-v="{c['vs_median']}">{pct_html(c['vs_median'], True)}</td>
<td data-v="{c['pct']}">{range_bar(c)}</td>
<td data-v="{SIGNAL_ORDER.index(c['signal_key']) if sig else 9}">{badge(c)}</td>
<td>{spark(c['pts'])}</td>
<td class="n" data-v="{c['best'] * c['qty']}">{f2(c['best'] * c['qty'])}</td>
</tr>""")
    head = [("Card", ""), ("Price", "n"), ("30d", "n"), ("vs median", "n"), ("12m range", ""), ("Signal", ""),
            ("90d", "nosort"), ("Total", "n")]
    th = "".join(f'<th class="{cls}">{h}</th>' for h, cls in head)
    return f"""<section class="panel"><div class="ph"><h2>Watchlist</h2>
<input class="q" type="search" data-for="wl" placeholder="Search" aria-label="Search card"></div>
<div class="tw"><table id="wl" class="sortable"><thead><tr>{th}</tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>"""


def cheap_html(cheap):
    if not cheap:
        return ""
    items = "".join(f'<tr><td class="nm">{esc(c["card"])}<small>{printing_html(c)}</small></td><td class="n">{c["qty"]}</td>'
                    f'<td class="n">{f2(c["best"])}</td><td>{STORE[c["best_store"]]}</td></tr>'
                    for c in sorted(cheap, key=lambda c: -c["best"]))
    return f"""<details class="panel cheap"><summary><b>Not monitored</b> · {len(cheap)} cards below {f2(MIN_PRICE)} Tix
<span class="muted">still in the wishlist, they return automatically above {f2(MIN_PRICE)}</span></summary>
<div class="tw"><table><thead><tr><th>Card · printing</th><th class="n">Qty</th><th class="n">Price</th><th>Store</th></tr></thead>
<tbody>{items}</tbody></table></div></details>"""


# ---------- portfolio tab ----------
def _pf_printing(r):
    parts = [x for x in (r["set_code"], f"#{r['number']}" if r["number"] else None) if x]
    foil = '<span class="badge2">FOIL</span>' if r["foil"] else ""
    return " · ".join(esc(x) for x in parts) + foil


def _pf_details(r):
    if r.get("ticket"):
        return "Event Ticket: 1 Tix each"
    if "low" not in r:
        return "No price history yet"
    lines = [f"12m: low {f2(r['low'])} · median {f2(r['median'])} · high {f2(r['high'])}",
             f"From high {f2(r['drawdown'])}%" + (f" · trend {TREND[r['trend']][2]}" if r.get("trend") else "")]
    if r.get("factor"):
        lines.append(f"Before Cardhoarder data: GoatBots adjusted x{f2(r['factor'])}")
    return esc(chr(10).join(lines))


def _tix_pct(change, total):
    """'+12.30 Tix ▲ 2.1%' for a % change of a value that is worth 'total' today."""
    if change is None:
        return '<span class="muted">–</span>'
    diff = total - total / (1 + change / 100)
    cls = "up" if diff > 0 else "down" if diff < 0 else "muted"
    return f'<span class="{cls}">{"+" if diff > 0 else "−" if diff < 0 else ""}{f2(abs(diff))}</span> <small>Tix</small> {pct_html(change)}'


def _signed(v):
    cls = "up" if v > 0.005 else "down" if v < -0.005 else "muted"
    return f'<span class="{cls}">{"+" if v > 0.005 else "−" if v < -0.005 else ""}{f2(abs(v))}</span>'


def _pnl_tile(c):
    if not c:
        return ""
    est = (f' · <span title="Buys detected from the collection, priced at that day&#39;s price until you confirm '
           f'them with python market.py --paid">{c["estimated"]} estimated</span>') if c["estimated"] else ""
    return f"""<div class="tile" title="Today&#39;s price minus what the cards still held cost (data/purchases.csv)">
<div class="tl">Profit / loss</div><div class="tv sm">{_signed(c['unrealized'])} <small>Tix</small> {pct_html(c['pct'])}</div>
<div class="tsub">cost {f2(c['invested'])} · realized {_signed(c['realized'])}{est}</div></div>"""


def _pnl_cells(r):
    if r.get("cost") is None:
        return '<td class="n muted" data-v="">–</td><td class="n muted" data-v="">–</td>'
    mark = ' <small title="Includes an estimated price">est.</small>' if r.get("est") else ""
    return (f'<td class="n" data-v="{r["cost"]}">{f2(r["cost"])}{mark}</td>'
            f'<td class="n" data-v="{r["pnl"]}">{_signed(r["pnl"])} {pct_html(r["pnl_pct"])}</td>')


def portfolio_html(pf):
    if not pf:
        return """<p class="muted">No collection file. Export your collection from MTGO as a <code>.dek</code> file
(e.g. <code>Full Trade List.dek</code>) and drop it in <code>data/</code>.</p>"""
    ch, total = pf["change"], pf["total"]
    mover = lambda r: (f'{esc(r["card"])} {pct_html(r["change"][30])}' if r else "–")
    tiles_ = f"""<div class="tiles t5">
<div class="tile" title="Cardhoarder sell price: what it would cost to buy this collection. Bots pay less.">
<div class="tl">Portfolio value</div><div class="tv">{f2(total)} <small>Tix</small></div>
<div class="tsub">{pf['qty']:,} cards · {pf['unique']} printings</div></div>
<div class="tile"><div class="tl">Last 30 days</div><div class="tv sm">{_tix_pct(ch.get(30), total)}</div>
<div class="tsub">7 days: {_tix_pct(ch.get(7), total)}</div></div>
<div class="tile"><div class="tl">Last 12 months</div><div class="tv sm">{_tix_pct(ch.get(365), total)}</div>
<div class="tsub">90 days: {_tix_pct(ch.get(90), total)}</div></div>
<div class="tile" title="Largest 30-day change in Tix (price change x quantity)"><div class="tl">Biggest moves (30d)</div>
<div class="mv">{mover(pf['gainer'])}</div><div class="mv">{mover(pf['loser'])}</div></div>
{_pnl_tile(pf.get('cost'))}
</div>"""
    vals = sorted(v for _, v in pf["pts"])
    cov = "" if pf["coverage"] >= 99.5 else (f"Only {f2(pf['coverage'])}% of today's value has 30+ days of history; "
                                             "printings with less are held at their first known price.")
    graph = f"""<h2 class="sec">Value over 12 months</h2><section class="panel pfchart"><div class="chartbox">
{chart(dict(pts=pf['pts'], median=vals[len(vals) // 2], card='Portfolio'), W=1100, H=200)}<div class="tip" hidden></div></div>
<p class="fine">Today's holdings at each day's price: it shows how prices moved, not your buys and sells.
{cov}</p></section>"""
    rows = []
    for r in pf["rows"]:
        hist = "low" in r
        c30 = (r.get("change") or {}).get(30)
        rows.append(f"""<tr title="{_pf_details(r)}">
<td class="nm" data-v="{esc(r['card'])}" data-img="{esc(r['img'] or '')}">{esc(r['card'])}<small>{_pf_printing(r)}</small></td>
<td class="n" data-v="{r['qty']}">{r['qty']}</td>
<td class="n" data-v="{r['price']}">{f2(r['price'])}</td>
<td class="n" data-v="{'' if c30 is None else c30}">{pct_html(c30)}</td>
<td data-v="{(r['price'] - r['low']) / ((r['high'] - r['low']) or 1) if hist else ''}">{range_bar(r) if hist else ''}</td>
<td>{spark(r['pts']) if len(r['pts']) > 1 else ''}</td>
<td class="n" data-v="{r['total']}">{f2(r['total'])}</td>
<td class="n" data-v="{r['share']}">{f2(r['share'])}%<div class="bar" style="width:{min(100, r['share'] / (pf['rows'][0]['share'] or 1) * 100):.1f}%"></div></td>
{_pnl_cells(r)}
</tr>""")
    head = [("Card", ""), ("Qty", "n"), ("Price", "n"), ("30d", "n"), ("12m range", ""), ("90d", "nosort"),
            ("Total", "n"), ("Share", "n"), ("Avg cost", "n"), ("P/L", "n")]
    th = "".join(f'<th class="{cls}">{h}</th>' for h, cls in head)
    table_ = f"""<h2 class="sec">Holdings</h2><section class="panel"><div class="ph"><h2>{pf['unique']} printings</h2>
<input class="q" type="search" data-for="pf" placeholder="Search" aria-label="Search card"></div>
<div class="tw"><table id="pf" class="sortable"><thead><tr>{th}</tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>"""
    unp = ""
    if pf["unpriced"]:
        items = "".join(f'<tr><td class="nm">{esc(r["card"])}<small>{_pf_printing(r)}</small></td>'
                        f'<td class="n">{r["qty"]}</td><td class="muted">{esc(r["why"])}</td></tr>' for r in pf["unpriced"])
        unp = f"""<details class="panel cheap"><summary><b>Unpriced</b> · {len(pf['unpriced'])} printings
<span class="muted">left out of the total</span></summary>
<div class="tw"><table><thead><tr><th>Card · printing</th><th class="n">Qty</th><th>Reason</th></tr></thead>
<tbody>{items}</tbody></table></div></details>"""
    note = """<p class="notes">Value = today's Cardhoarder <b>sell</b> price of each exact printing (foils included), i.e. what
it would cost to buy the collection again. Selling to bots pays less (there is no free source for buy prices).
Event Tickets count 1 Tix each. Hover a row for the 12-month low, median and high.
<b>Profit / loss</b> comes from <code>data/purchases.csv</code>: cards held when it started count at that day&#39;s
price; new copies found in the collection are priced at their day&#39;s price ("est.") until you confirm what you paid
with <code>python market.py --paid "Card" QTY PRICE</code>; copies that leave the collection are recorded as sold
(oldest copies first). Since bots pay less than the sell price, the profit on paper is a little optimistic.</p>"""
    return tiles_ + graph + table_ + unp + note

# ---------- style ----------
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">'
         '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">')

CSS = """
:root{color-scheme:light;
--bg:#f6f7f9;--surface:#ffffff;--fg:#111827;--fg2:#374151;--muted:#5f6673;--line:#e5e7eb;--line2:#eef0f3;--head:#f9fafb;
--accent:#257de0;--sma:#e2621f;--up:#15803d;--down:#c8262c;--amber:#b45309;
--up-bg:#e8f5ec;--down-bg:#fdecec;--amber-bg:#fdf3e2;--neutral-bg:#f1f2f4;--shadow:0 1px 2px rgba(16,24,40,.05)}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;
--bg:#0c0e12;--surface:#14171d;--fg:#eceef2;--fg2:#c9ced6;--muted:#9aa2ae;--line:#262b34;--line2:#1d2129;--head:#181c23;
--accent:#4a9af0;--sma:#f08a4b;--up:#34c759;--down:#ff6b6b;--amber:#f5a524;
--up-bg:rgba(52,199,89,.12);--down-bg:rgba(255,107,107,.12);--amber-bg:rgba(245,165,36,.12);--neutral-bg:rgba(255,255,255,.06);--shadow:none}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
 -webkit-font-smoothing:antialiased}
.n,.tv,.px,td,dd,.lmh b,.fine b{font-variant-numeric:tabular-nums}
.muted{color:var(--muted)} .up{color:var(--up)} .down{color:var(--down)}

/* ---- top */
main{max-width:1180px;margin:0 auto;padding:28px 28px 64px}
.top{display:flex;align-items:baseline;gap:14px;margin-bottom:28px}
.logo{font-weight:700;font-size:18px;letter-spacing:-.01em} .logo b{color:var(--accent);font-weight:700}
.top .meta{margin-left:auto;color:var(--muted);font-size:13px}
.tabs{display:flex;gap:4px;margin-left:24px}
.tabs a{color:var(--muted);text-decoration:none;font-weight:500;padding:4px 12px;border-radius:8px}
.tabs a:hover{color:var(--fg)} .tabs a[aria-current=page]{color:var(--fg);background:var(--surface);box-shadow:inset 0 0 0 1px var(--line)}
.pfchart{padding:12px 16px 6px} .pfchart .fine{font-size:12.5px;color:var(--muted);margin:6px 0 4px}
.bar{height:3px;border-radius:2px;background:var(--accent);min-width:1px;margin:4px 0 0 auto;max-width:70px}
.tiles.t4{grid-template-columns:repeat(4,1fr)} .tiles.t5{grid-template-columns:repeat(5,1fr)} .tv.sm{font-size:20px;margin-top:8px} .tv.sm small{font-size:13px}
.tsub{font-size:13px;color:var(--muted);margin-top:4px} .tsub small{font-size:12px}
.mv{font-size:13.5px;margin-top:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:500}
.badge2{font-size:11px;font-weight:600;color:var(--amber);border:1px solid var(--amber);border-radius:4px;padding:0 4px;margin-left:4px}
h2{font-size:15px;font-weight:600;margin:0}
.sec{margin:40px 0 14px}

/* ---- summary */
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}
.tile,.opp,.panel{background:var(--surface);border:1px solid var(--line);border-radius:12px}
.tile{padding:16px 20px}
.tl{font-size:13px;color:var(--muted)}
.tv{font-size:28px;font-weight:600;letter-spacing:-.02em;margin-top:4px} .tv small{font-size:15px;color:var(--muted);font-weight:500}

/* ---- opportunity cards */
.opps{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}
.opp{padding:16px 16px 10px}
.runner-up{border-style:dashed}
.head2{display:flex;gap:14px;align-items:flex-start}
.head2r{flex:1;min-width:0;display:flex;flex-direction:column;gap:3px}
.opp h3{font-size:15px;font-weight:600;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ver{font-size:13px;color:var(--muted)}
.px{font-size:26px;font-weight:600;letter-spacing:-.02em;margin-top:6px;line-height:1.15} .px small{font-size:14px;color:var(--muted);font-weight:500}
.chg{font-size:14px;margin-bottom:4px}
.imgframe{flex:none;cursor:zoom-in;border-radius:5px;overflow:hidden}
.cardimg{width:78px;aspect-ratio:488/680;display:block;background:var(--neutral-bg)}
.cardimg.empty{display:flex;align-items:center;justify-content:center;font-size:12px;color:var(--muted)}
.runner{display:inline-block;font-size:13px;font-weight:500;color:var(--muted);border:1px dashed var(--line);border-radius:999px;padding:2px 10px}
.warn{color:var(--amber);font-size:13px;cursor:help}
.chartbox{position:relative;margin-top:10px}

/* ---- signal pills */
.seal{display:inline-flex;align-items:center;gap:6px;font-size:13px;font-weight:600;padding:2px 10px;border-radius:999px;white-space:nowrap}
.seal i{font-style:normal;font-size:10px}
.seal.strong{background:var(--up);color:#fff} .seal.good{background:var(--up-bg);color:var(--up)}
.seal.neutral{background:var(--neutral-bg);color:var(--fg2)} .seal.bad{background:var(--down-bg);color:var(--down)}
.seal.falling{background:var(--amber-bg);color:var(--amber)} .seal.none{background:var(--neutral-bg);color:var(--muted);font-weight:500}
@media (prefers-color-scheme:dark){.seal.strong{color:#06210f}}

/* ---- charts */
.chart{width:100%;height:auto;display:block;overflow:visible}
.chart .ln{fill:none;stroke:var(--accent);stroke-width:1.8;stroke-linejoin:round;stroke-linecap:round}
.chart .ln.adj{stroke-opacity:.45;stroke-dasharray:4 3}
.chart .ga{stop-color:var(--accent);stop-opacity:.12} .chart .gb{stop-color:var(--accent);stop-opacity:0}
.chart .ax{fill:var(--muted);font-size:11px}
.chart .med{stroke:var(--muted);stroke-dasharray:2 4;stroke-opacity:.7}
.chart .dot,.chart .hd{fill:var(--accent);stroke:var(--surface);stroke-width:2} .chart .xh{stroke:var(--muted);stroke-opacity:.4}
.tip{position:absolute;background:var(--surface);color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:4px 10px;font-size:13px;
 pointer-events:none;white-space:nowrap;box-shadow:0 4px 16px rgba(0,0,0,.14);z-index:3;font-variant-numeric:tabular-nums}

/* ---- table */
.ph{display:flex;align-items:center;justify-content:space-between;padding:12px 16px}
.q{background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:6px 12px;width:200px;font:inherit}
.q:focus{outline:2px solid var(--accent);outline-offset:-1px}
.tw{overflow-x:auto}
table{width:100%;border-collapse:collapse}
th{background:var(--head);color:var(--muted);font-size:12px;font-weight:500;text-align:left;padding:9px 12px;
 border-top:1px solid var(--line);border-bottom:1px solid var(--line);cursor:pointer;white-space:nowrap;user-select:none}
th:hover{color:var(--fg)} th.nosort{cursor:default} th.n{text-align:right}
th[aria-sort=ascending]::after{content:" ↑"} th[aria-sort=descending]::after{content:" ↓"}
td{padding:11px 12px;border-bottom:1px solid var(--line2);vertical-align:middle;white-space:nowrap}
tbody tr:last-child td{border-bottom:0}
tbody tr:hover{background:var(--head)}
td.n{text-align:right} td small{display:block;font-size:12.5px;color:var(--muted);margin-top:1px;font-weight:400}
td.nm{font-weight:500}
.rng{position:relative;width:90px;height:4px;border-radius:2px;background:var(--line)}
.rmed{position:absolute;top:-3px;width:2px;height:10px;border-radius:1px;background:var(--muted);transform:translateX(-1px)}
.rcur{position:absolute;top:-4px;width:12px;height:12px;border-radius:50%;background:var(--accent);border:2px solid var(--surface);transform:translateX(-6px)}
.spark{width:80px;height:22px;display:block} .spark path{fill:none;stroke-width:1.4}
.spark.up path{stroke:var(--up)} .spark.down path{stroke:var(--down)} .spark.flat path{stroke:var(--muted)}
.cheap{margin-top:12px} .cheap summary{padding:12px 16px;cursor:pointer;color:var(--muted);font-size:13px} .cheap summary b{color:var(--fg2);font-weight:500}

/* ---- card image popup (real card size) */
#cardpop{position:fixed;z-index:20;width:63mm;height:88mm;border-radius:3.5mm;pointer-events:none;display:none;
 box-shadow:0 12px 32px rgba(0,0,0,.35)}
#rowtip{position:fixed;z-index:21;display:none;pointer-events:none;max-width:340px;white-space:pre-line;
 background:var(--surface);color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:8px 10px;
 font-size:12px;line-height:1.5;box-shadow:0 4px 16px rgba(0,0,0,.14);font-variant-numeric:tabular-nums}

/* ---- notes */
.notes{margin-top:24px;font-size:13px;color:var(--fg2)}
.notes summary{cursor:pointer;color:var(--muted)}
.notes-body{margin-top:12px;display:grid;grid-template-columns:1fr 1fr;gap:4px 32px;line-height:1.6}
.notes p{margin:0 0 8px} .notes b{color:var(--fg);font-weight:600}
.notes code{font-size:12px;background:var(--neutral-bg);padding:1px 5px;border-radius:4px}
.credit{font-size:12px;color:var(--muted);margin-top:28px;text-align:center} .credit a{color:inherit}

@media (max-width:1100px){.opps,.tiles.t4,.tiles.t5{grid-template-columns:repeat(2,1fr)}.notes-body{grid-template-columns:1fr}}
@media (max-width:680px){.tiles,.opps{grid-template-columns:1fr}}
"""

JS = """
// card image popup at real card size (63 x 88 mm) when hovering a table row or an opportunity image
// the row/card details (its title) move to a custom tooltip on the OTHER side of the cursor:
// a native title tooltip would be drawn on top of the card image
const pop=document.getElementById("cardpop");
const tip=document.createElement("div");tip.id="rowtip";document.body.appendChild(tip);
const hoverCard=(el,url)=>{ if(!url)return;
 const text=el.getAttribute("title")||"";el.removeAttribute("title");
 el.addEventListener("mouseenter",()=>{pop.src=url.replace("/normal/","/large/");pop.style.display="block";
  tip.textContent=text;tip.style.display=text?"block":"none"});
 el.addEventListener("mouseleave",()=>{pop.style.display="none";tip.style.display="none"});
 el.addEventListener("mousemove",e=>{const w=pop.offsetWidth,h=pop.offsetHeight,x=e.clientX+28,y=e.clientY-h/2;
  const right=x+w<=innerWidth;  // card to the right of the cursor -> tooltip to the left, and vice versa
  pop.style.left=(right?x:e.clientX-w-28)+"px";pop.style.top=Math.max(8,Math.min(y,innerHeight-h-8))+"px";
  if(!text)return;
  const tw=tip.offsetWidth,th=tip.offsetHeight,ty=Math.max(8,Math.min(e.clientY-th/2,innerHeight-th-8));
  tip.style.left=Math.max(8,right?e.clientX-tw-20:e.clientX+20)+"px";tip.style.top=ty+"px"});
};
document.querySelectorAll("td.nm[data-img]").forEach(td=>hoverCard(td.parentElement,td.dataset.img));
// whole opportunity card, like the table rows (its title would otherwise cover the image)
document.querySelectorAll(".imgframe[data-img]").forEach(el=>hoverCard(el.closest("article")||el,el.dataset.img));
// chart crosshair + tooltip
const MONTHS=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
document.querySelectorAll("svg.chart").forEach(svg=>{
 const pts=JSON.parse(svg.dataset.pts),[l,r,t,b,lo,hi]=JSON.parse(svg.dataset.geo),vb=svg.viewBox.baseVal;
 const hv=svg.querySelector(".hv"),xh=svg.querySelector(".xh"),hd=svg.querySelector(".hd"),box=svg.parentElement,tip=box.querySelector(".tip");
 const X=i=>l+(vb.width-l-r)*(pts.length>1?i/(pts.length-1):.5),Y=v=>t+(vb.height-t-b)*(1-(v-lo)/(hi-lo));
 const fmt=v=>v.toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});
 const fd=d=>MONTHS[+d.slice(5,7)-1]+" "+(+d.slice(8,10))+", "+d.slice(0,4);
 svg.addEventListener("mousemove",e=>{
  const bx=svg.getBoundingClientRect(),sx=(e.clientX-bx.left)*vb.width/bx.width;
  const i=Math.max(0,Math.min(pts.length-1,Math.round((sx-l)/(vb.width-l-r)*(pts.length-1)))),x=X(i),y=Y(pts[i][1]);
  xh.setAttribute("x1",x);xh.setAttribute("x2",x);hd.setAttribute("cx",x);hd.setAttribute("cy",y);hv.setAttribute("visibility","visible");
  tip.hidden=false;tip.innerHTML=fd(pts[i][0])+" &middot; <b>"+fmt(pts[i][1])+"</b> Tix"+(i<+svg.dataset.k?" <i class='muted'>(adjusted GoatBots)</i>":"");
  const cb=box.getBoundingClientRect(),px=bx.left-cb.left+x*bx.width/vb.width,py=bx.top-cb.top+y*bx.height/vb.height;
  tip.style.left=Math.max(0,Math.min(px-tip.offsetWidth/2,cb.width-tip.offsetWidth))+"px";tip.style.top=(py-36)+"px"});
 svg.addEventListener("mouseleave",()=>{hv.setAttribute("visibility","hidden");tip.hidden=true});
});
// sortable columns + search (every table.sortable; a search box points to its table with data-for)
document.querySelectorAll("table.sortable").forEach(tbl=>{const tb=tbl.tBodies[0],ths=tbl.querySelectorAll("th");
 ths.forEach((th,i)=>{ if(th.classList.contains("nosort"))return;
  th.addEventListener("click",()=>{const asc=th.getAttribute("aria-sort")!=="ascending";
   ths.forEach(h=>h.removeAttribute("aria-sort"));th.setAttribute("aria-sort",asc?"ascending":"descending");
   const val=tr=>{const td=tr.cells[i];if(!td)return "";const v=td.dataset.v??td.textContent;const n=parseFloat(v);return v===""?(asc?Infinity:-Infinity):isNaN(n)?v.toLowerCase():n};
   [...tb.rows].sort((a,b)=>{const x=val(a),y=val(b);return (x>y?1:x<y?-1:0)*(asc?1:-1)}).forEach(r=>tb.appendChild(r))})})});
document.querySelectorAll("input[data-for]").forEach(inp=>inp.addEventListener("input",e=>{const q=e.target.value.toLowerCase();
 [...document.getElementById(inp.dataset.for).tBodies[0].rows].forEach(r=>r.hidden=!r.cells[0].textContent.toLowerCase().includes(q))}));
// tabs: #wishlist / #portfolio (the hash keeps the tab on reload and makes it linkable)
const showTab=()=>{const id=(location.hash.slice(1)||"wishlist");const ok=document.getElementById("tab-"+id)?id:"wishlist";
 document.querySelectorAll(".tab").forEach(t=>t.hidden=t.id!=="tab-"+ok);
 document.querySelectorAll(".tabs a").forEach(a=>a.setAttribute("aria-current",a.hash==="#"+ok?"page":"false"))};
addEventListener("hashchange",showTab);showTab();
"""


NOTES = """<details class="notes"><summary>How to read</summary><div class="notes-body">
<p><b>Prices.</b> These are the stores' sell prices (what you pay), in Tix. Cards below 0.25 Tix are not monitored.</p>
<p><b>Signal</b>, in this order: <b>↘ Still dropping</b> = below the 30-day average with the average dropping, or more than
15% below it (wait, even if cheap) · <b>▲ Expensive</b> = RSI ≥ 70 or among the 25% most expensive days of the year ·
<b>▼▼ Great price</b> = among the 25% cheapest days of the year · <b>▼ Good price</b> = up to 45% · <b>● Fair price</b> = everything else.</p>
<p><b>Indicators.</b> 12m range = the year's low and high (circle = today, tick = median) · Trend = price against the 30-day
moving average · RSI(14) = relative strength (≤ 30 oversold, ≥ 70 overbought) · Volat. = annualized volatility of 90 days of
daily returns · From high = drop since the year's high. Hover the ⚠ tags for details.</p>
<p><b>Printing.</b> Each card is analyzed on one printing (shown under its name), the same one across stores and the whole
history: the cheapest today among printings with a reasonable history.</p>
<p><b>History.</b> Actual Cardhoarder price on the days it exists; before that, GoatBots adjusted by the typical gap between
the stores (dashed segment). Sources: GoatBots (files from their site), Cardhoarder via MTGJSON, and Scryfall.
What the bots pay for your cards (buy price) is not included.</p>
</div></details>"""


def render(cards, top, meta, pf=None):
    cheap = [c for c in cards if not c["no_data"] and not c["monitored"]]
    cards = [c for c in cards if c["no_data"] or c["monitored"]]
    opps = "".join(opp_card(c, i + 1) for i, c in enumerate(top)) or \
        '<p class="muted">No card has a good price today.</p>'
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>MTGO Market</title>
{FONTS}<style>{CSS}</style></head><body>
<main>
<header class="top"><div class="logo">MTGO <b>Market</b></div>
<nav class="tabs"><a href="#wishlist">Wishlist</a><a href="#portfolio">Portfolio</a></nav>
<span class="meta">Updated {meta['generated']}</span></header>
<div class="tab" id="tab-wishlist">
{tiles(cards, meta, cheap)}
<h2 class="sec">Opportunities</h2>
<div class="opps">{opps}</div>
<h2 class="sec">All cards</h2>
{table(cards)}
{cheap_html(cheap)}
{NOTES}
</div>
<div class="tab" id="tab-portfolio" hidden>
{portfolio_html(pf)}
</div>
<img id="cardpop" alt="">
<p class="credit">Price data: <a href="https://www.goatbots.com" target="_blank" rel="noopener">GoatBots</a> ·
<a href="https://www.cardhoarder.com" target="_blank" rel="noopener">Cardhoarder</a> via
<a href="https://scryfall.com" target="_blank" rel="noopener">Scryfall</a> and
<a href="https://mtgjson.com" target="_blank" rel="noopener">MTGJSON</a> · Card images via
<a href="https://scryfall.com" target="_blank" rel="noopener">Scryfall</a><br>
Magic: The Gathering © Wizards of the Coast · Not affiliated with Wizards of the Coast or any of the sources above</p>
</main><script>{JS}</script></body></html>"""
