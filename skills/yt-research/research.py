#!/usr/bin/env python3
"""research.py - a sourced fact sheet for one listed company, before anybody writes a script.

Every number this writes carries a source tag that points at a URL and the time it was fetched.
Anything the tool works out itself (a return, a drawdown) is tagged as DERIVED from the source it
came from. Nothing is ever guessed here: guesses are a human or Claude job, and they go in the
fact sheet tagged [GUESS] so the script skill can never say them as fact.

    python3 research.py resolve "ASML"                       # which ticker do you mean?
    python3 research.py run ASML.AS --name "ASML Holding"    # fetch everything, write the sheet
    python3 research.py run AAPL --lang en --news 20         # US company, English news
    python3 research.py check research/asml-2026-12-07/factsheet.md   # any untagged numbers?

Sources, all free, none needs a key:
  prices   Yahoo Finance chart endpoint (unofficial; it breaks now and then), Stooq as fallback
  filings  SEC EDGAR submissions + XBRL company facts (only companies that file with the SEC,
           which includes many big non-US names via 20-F / 40-F). Set SEC_USER_AGENT to
           "Your Name your@email" - the SEC asks every client to identify itself.
  news     Google News RSS and GDELT. Headlines only: open the article before you quote it.

Every raw response is kept under <out>/raw/, so a run can be replayed with --offline and
anyone can check a number against exactly what was downloaded.
"""
import argparse, csv, datetime as dt, email.utils, hashlib, json, math, os, re, sys
import urllib.parse, urllib.request, xml.etree.ElementTree as ET

UA_DEFAULT = "youtube-agent-skill yt-research (set SEC_USER_AGENT to 'name email')"
WEB_UA = "Mozilla/5.0 (compatible; yt-research/1.0)"   # Yahoo rate-limits bare script agents
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


# --------------------------------------------------------------------------- fetching + sources

class Fetcher:
    """Downloads through a cache in <out>/raw, and records every URL as a numbered source."""

    def __init__(self, raw_dir, offline=False):
        self.raw_dir, self.offline = raw_dir, offline
        os.makedirs(raw_dir, exist_ok=True)
        self.index_path = os.path.join(raw_dir, "index.json")
        self.index = json.load(open(self.index_path)) if os.path.exists(self.index_path) else {}
        self.sources = []          # [{id, name, url, retrieved}]
        self.errors = []           # [(what, url, error)]

    def _key(self, url):
        return hashlib.sha1(url.encode()).hexdigest()[:16]

    def get(self, url, what, headers=None):
        key = self._key(url)
        path = os.path.join(self.raw_dir, key)
        if self.offline or (key in self.index and os.path.exists(path)):
            if not os.path.exists(path):
                self.errors.append((what, url, "not in cache (offline)"))
                return None
            retrieved = self.index.get(key, {}).get("retrieved", "unknown")
            return open(path, "rb").read(), retrieved
        req = urllib.request.Request(url, headers={"User-Agent": WEB_UA, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
        except Exception as e:  # network, 4xx, 5xx: recorded as a gap, never fatal
            self.errors.append((what, url, str(e)[:160]))
            return None
        retrieved = NOW.isoformat()
        open(path, "wb").write(body)
        self.index[key] = {"url": url, "retrieved": retrieved, "what": what}
        json.dump(self.index, open(self.index_path, "w"), indent=1)
        return body, retrieved

    def json(self, url, what, headers=None):
        got = self.get(url, what, headers)
        if not got:
            return None, None
        try:
            return json.loads(got[0]), self.cite(what, url, got[1])
        except ValueError:
            self.errors.append((what, url, "response was not JSON"))
            return None, None

    def cite(self, name, url, retrieved):
        for s in self.sources:
            if s["url"] == url:
                return s["id"]
        sid = f"S{len(self.sources) + 1}"
        self.sources.append({"id": sid, "name": name, "url": url, "retrieved": retrieved})
        return sid


def sec_headers():
    return {"User-Agent": os.environ.get("SEC_USER_AGENT", UA_DEFAULT)}


# --------------------------------------------------------------------------- resolve

def yahoo_search(f, query):
    url = "https://query2.finance.yahoo.com/v1/finance/search?" + urllib.parse.urlencode(
        {"q": query, "quotesCount": 10, "newsCount": 0})
    data, sid = f.json(url, "Yahoo Finance symbol search")
    if not data:
        return [], None
    out = [{"symbol": q.get("symbol"), "name": q.get("longname") or q.get("shortname"),
            "exchange": q.get("exchDisp") or q.get("exchange"), "type": q.get("quoteType")}
           for q in data.get("quotes", []) if q.get("symbol")]
    return out, sid


STOP = {"holding", "holdings", "inc", "group", "groep", "corp", "corporation", "the", "koninklijke",
        "company", "plc", "ltd", "limited", "and"}


def name_words(s):
    return set(re.findall(r"[a-z]{3,}", (s or "").lower())) - STOP


def sec_lookup(f, ticker, name, cik=None):
    """Find the SEC CIK. Tries the ticker's base symbol first, and only accepts it when the
    company name agrees, because ASML.AS -> ASML is right but AD.AS (Ahold) -> AD is an unrelated
    US company. Then tries the name alone (Philips trades as PHIA.AS but files as PHG)."""
    if cik:
        return int(cik), None, "given with --cik"
    data, sid = f.json("https://www.sec.gov/files/company_tickers.json",
                       "SEC company ticker list", sec_headers())
    if not data:
        return None, None, "SEC ticker list unavailable"
    base, want = ticker.split(".")[0].upper(), name_words(name)
    rejected = None
    for row in data.values():
        if row.get("ticker", "").upper() != base:
            continue
        title = row.get("title", "")
        if "." not in ticker or not want or want & name_words(title):
            return int(row["cik_str"]), sid, f"SEC ticker {base} = {title}"
        rejected = f"SEC ticker {base} is '{title}', not '{name}'"
        break
    if want:
        hits = {int(r["cik_str"]): r["title"] for r in data.values() if want <= name_words(r.get("title"))}
        if len(hits) == 1:
            c, title = next(iter(hits.items()))
            return c, sid, f"matched by name: {title} [GUESS: check this is the same company]"
        if len(hits) > 1:
            return None, sid, (f"{len(hits)} SEC filers match the name ({', '.join(list(hits.values())[:4])}); "
                               "pick one with --cik")
    return None, sid, (rejected or f"no SEC filer with ticker {base}") + \
        " (most European companies do not file with the SEC)"


# --------------------------------------------------------------------------- prices

def yahoo_prices(f, ticker):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?"
           "range=5y&interval=1d&includeAdjustedClose=true&events=div,split")
    data, sid = f.json(url, f"Yahoo Finance daily prices {ticker}")
    try:
        res = data["chart"]["result"][0]
    except (TypeError, KeyError, IndexError):
        return None
    ts = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or q["close"]
    rows = []
    for i, t in enumerate(ts):
        if q["close"][i] is None:
            continue
        rows.append({"date": dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(),
                     "close": q["close"][i], "adjclose": adj[i] if adj[i] is not None else q["close"][i],
                     "volume": (q.get("volume") or [None] * len(ts))[i]})
    meta = res.get("meta", {})
    return {"rows": rows, "sid": sid, "currency": meta.get("currency"),
            "exchange": meta.get("fullExchangeName") or meta.get("exchangeName"),
            "name": meta.get("longName") or meta.get("shortName"), "source": "Yahoo Finance"}


def stooq_symbol(ticker):
    base, _, suffix = ticker.lower().partition(".")
    return {"": f"{base}.us", "as": f"{base}.nl", "de": f"{base}.de", "l": f"{base}.uk",
            "pa": f"{base}.fr"}.get(suffix, ticker.lower())


def stooq_prices(f, ticker):
    url = f"https://stooq.com/q/d/l/?s={stooq_symbol(ticker)}&i=d"
    got = f.get(url, f"Stooq daily prices {ticker}")
    if not got or not got[0].startswith(b"Date"):
        return None
    sid = f.cite(f"Stooq daily prices {ticker}", url, got[1])
    rows = [{"date": r["Date"], "close": float(r["Close"]), "adjclose": float(r["Close"]),
             "volume": r.get("Volume")} for r in csv.DictReader(got[0].decode().splitlines())]
    cutoff = (NOW.date() - dt.timedelta(days=5 * 366)).isoformat()
    return {"rows": [r for r in rows if r["date"] >= cutoff], "sid": sid, "currency": None,
            "exchange": None, "name": None, "source": "Stooq"}


def price_stats(rows):
    """Plain arithmetic on adjusted closes. Every result is DERIVED from the price source."""
    if len(rows) < 2:
        return {}
    last = rows[-1]
    d_last = dt.date.fromisoformat(last["date"])

    def back(days):
        target = (d_last - dt.timedelta(days=days)).isoformat()
        older = [r for r in rows if r["date"] <= target]
        return older[-1] if older else None

    s = {"last_close": (last["close"], last["date"])}
    for label, days in (("1m", 30), ("6m", 182), ("1y", 365), ("5y", 5 * 365 - 5)):
        b = back(days)
        if b:
            s[f"chg_{label}"] = (last["adjclose"] / b["adjclose"] - 1, b["date"])
    yr = [r for r in rows if r["date"] > (d_last - dt.timedelta(days=365)).isoformat()]
    hi = max(yr, key=lambda r: r["close"]); lo = min(yr, key=lambda r: r["close"])
    s["high_52w"] = (hi["close"], hi["date"]); s["low_52w"] = (lo["close"], lo["date"])
    peak, peak_d, worst = rows[0]["adjclose"], rows[0]["date"], (0, None, None)
    for r in rows:
        if r["adjclose"] > peak:
            peak, peak_d = r["adjclose"], r["date"]
        dd = r["adjclose"] / peak - 1
        if dd < worst[0]:
            worst = (dd, peak_d, r["date"])
    if worst[1]:
        s["max_drawdown"] = worst
    moves = [(yr[i]["adjclose"] / yr[i - 1]["adjclose"] - 1, yr[i]["date"]) for i in range(1, len(yr))]
    if moves:
        s["best_day_1y"] = max(moves); s["worst_day_1y"] = min(moves)
    return s


# --------------------------------------------------------------------------- filings

FORMS = {"10-K", "10-Q", "8-K", "20-F", "6-K", "40-F", "DEF 14A", "S-1", "F-1", "10-K/A", "20-F/A"}

# (label, kind, candidate concepts in order of preference). kind "flow" = a full-year figure,
# kind "stock" = a balance on the year-end date.
CONCEPTS = [
    ("Revenue", "flow", ["us-gaap:Revenues", "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
                         "us-gaap:SalesRevenueNet", "ifrs-full:Revenue"]),
    ("Operating income", "flow", ["us-gaap:OperatingIncomeLoss", "ifrs-full:ProfitLossFromOperatingActivities"]),
    ("Net income", "flow", ["us-gaap:NetIncomeLoss", "ifrs-full:ProfitLossAttributableToOwnersOfParent",
                            "ifrs-full:ProfitLoss"]),
    ("Diluted EPS", "flow", ["us-gaap:EarningsPerShareDiluted", "ifrs-full:DilutedEarningsLossPerShare"]),
    ("Cash", "stock", ["us-gaap:CashAndCashEquivalentsAtCarryingValue", "ifrs-full:CashAndCashEquivalents"]),
    ("Total assets", "stock", ["us-gaap:Assets", "ifrs-full:Assets"]),
    ("Equity", "stock", ["us-gaap:StockholdersEquity", "ifrs-full:EquityAttributableToOwnersOfParent",
                         "ifrs-full:Equity"]),
]
ANNUAL_FORMS = {"10-K", "20-F", "40-F", "10-K/A", "20-F/A"}


def sec_filings(f, cik, limit):
    url = f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
    data, sid = f.json(url, "SEC EDGAR filing index", sec_headers())
    if not data:
        return None
    r = data.get("filings", {}).get("recent", {})
    out = []
    for i, form in enumerate(r.get("form", [])):
        if form not in FORMS:
            continue
        acc = r["accessionNumber"][i]
        doc = r["primaryDocument"][i]
        link = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"
        out.append({"form": form, "filed": r["filingDate"][i], "period": (r.get("reportDate") or [""] * len(r["form"]))[i],
                    "description": (r.get("primaryDocDescription") or [""] * len(r["form"]))[i],
                    "url": link})
        if len(out) >= limit:
            break
    return {"name": data.get("name"), "sic": data.get("sicDescription"), "fy_end": data.get("fiscalYearEnd"),
            "country": (data.get("addresses", {}).get("business") or {}).get("stateOrCountryDescription"),
            "filings": out, "sid": sid}


def sec_financials(f, cik, years=5):
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    data, sid = f.json(url, "SEC XBRL company facts", sec_headers())
    if not data:
        return None
    facts = data.get("facts", {})
    table = {}   # label -> {fy_end: (value, unit, concept, accn, form)}
    for label, kind, concepts in CONCEPTS:
        for c in concepts:
            tax, name = c.split(":")
            node = facts.get(tax, {}).get(name)
            if not node:
                continue
            got = {}
            for unit, vals in node.get("units", {}).items():
                for v in vals:
                    if v.get("form") not in ANNUAL_FORMS or v.get("fp") not in ("FY", None):
                        continue
                    if kind == "flow":
                        if not v.get("start"):
                            continue
                        days = (dt.date.fromisoformat(v["end"]) - dt.date.fromisoformat(v["start"])).days
                        if not 330 <= days <= 400:
                            continue
                    prev = got.get(v["end"])
                    if prev is None or v.get("filed", "") > prev[5]:
                        got[v["end"]] = (v["val"], unit, c, v.get("accn", ""), v.get("form"), v.get("filed", ""))
            if got and (label not in table or max(got) > max(table[label])):
                table[label] = {k: got[k] for k in sorted(got)[-years:]}
    return {"table": table, "sid": sid, "cik": cik}


# --------------------------------------------------------------------------- news

LANGS = {"nl": ("nl", "NL", "NL:nl"), "en": ("en-US", "US", "US:en"), "de": ("de", "DE", "DE:de"),
         "fr": ("fr", "FR", "FR:fr")}


def google_news(f, query, lang, days):
    hl, gl, ceid = LANGS.get(lang, LANGS["en"])
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": f"{query} when:{days}d", "hl": hl, "gl": gl, "ceid": ceid})
    got = f.get(url, f"Google News ({lang})")
    if not got:
        return []
    try:
        root = ET.fromstring(got[0])
    except ET.ParseError:
        f.errors.append(("Google News", url, "not valid RSS"))
        return []
    sid = f.cite(f"Google News search '{query}' ({lang})", url, got[1])
    out = []
    for it in root.iter("item"):
        when = it.findtext("pubDate")
        try:
            day = email.utils.parsedate_to_datetime(when).date().isoformat()
        except (TypeError, ValueError):
            day = ""
        src = it.find("source")
        title = (it.findtext("title") or "").strip()
        pub = src.text if src is not None else ""
        if pub and title.endswith(" - " + pub):
            title = title[: -len(pub) - 3]
        out.append({"date": day, "title": title, "publisher": pub, "url": it.findtext("link"), "via": sid})
    return out


def gdelt_news(f, query, days):
    url = "https://api.gdeltproject.org/api/v2/doc/doc?" + urllib.parse.urlencode(
        {"query": f'"{query}"', "mode": "artlist", "format": "json", "maxrecords": 50,
         "timespan": f"{days}d", "sort": "datedesc"})
    data, sid = f.json(url, f"GDELT news search '{query}'")
    out = []
    for a in (data or {}).get("articles", []):
        sd = a.get("seendate", "")
        out.append({"date": f"{sd[0:4]}-{sd[4:6]}-{sd[6:8]}" if len(sd) >= 8 else "",
                    "title": a.get("title", "").strip(), "publisher": a.get("domain", ""),
                    "url": a.get("url"), "via": sid})
    return out


LEGAL = {"nv", "inc", "corp", "corporation", "plc", "holding", "holdings", "se", "ag", "sa", "ltd",
         "co", "bv", "asa", "ab", "spa", "the"}


def news_query(name):
    """'ASML Holding N.V.' -> 'ASML'. Legal-form words make news searches miss."""
    kept = [w for w in name.replace(",", " ").split() if w.lower().replace(".", "") not in LEGAL]
    return " ".join(kept) or name


def merge_news(lists, n):
    seen, out = set(), []
    for item in sorted((x for l in lists for x in l), key=lambda x: x["date"], reverse=True):
        key = re.sub(r"\W+", " ", item["title"].lower()).strip()[:80]
        if key and key not in seen:
            seen.add(key); out.append(item)
    return out[:n]


# --------------------------------------------------------------------------- the fact sheet

def money(v, unit=""):
    if v is None:
        return "n/a"
    if unit.upper().endswith("/SHARES") or (isinstance(v, float) and abs(v) < 1000):
        return f"{v:,.2f}"
    for div, suf in ((1e9, " bn"), (1e6, " m")):
        if abs(v) >= div:
            return f"{v / div:,.2f}{suf}"
    return f"{v:,.0f}"


def pct(x):
    return f"{x * 100:+.1f}%"


def render(d):
    p, s, fin, fil = d.get("prices"), d.get("stats", {}), d.get("financials"), d.get("filings")
    cur = (p or {}).get("currency") or ""
    L = [f"# Fact sheet: {d['name']} ({d['ticker']})", "",
         f"Generated {NOW.date().isoformat()} by `research.py`. Every number has a source tag. "
         "`[S#]` is fetched from that source, `[DERIVED S#]` is arithmetic on it, `[GUESS]` is "
         "not a fact and must never be said as one.", "",
         "## Identity", ""]
    ident = [("Name", d["name"], None), ("Ticker", d["ticker"], None)]
    if p and p.get("exchange"):
        ident.append(("Exchange", p["exchange"], p["sid"]))
    if cur:
        ident.append(("Trading currency", cur, p["sid"]))
    if fil:
        ident += [("SEC registrant", fil["name"], fil["sid"]), ("Industry (SEC SIC)", fil.get("sic"), fil["sid"]),
                  ("Business address state or country (SEC)", fil.get("country"), fil["sid"]),
                  ("Fiscal year end (MMDD)", fil.get("fy_end"), fil["sid"]),
                  ("SEC match", d.get("sec_match"), None)]
    for k, v, sid in ident:
        if v:
            L.append(f"- {k}: {v}" + (f" [{sid}]" if sid else ""))
    L += ["", "## Share price", ""]
    if p and s:
        sid = p["sid"]
        c, day = s["last_close"]
        L.append(f"- Last close: {c:,.2f} {cur} on {day} [{sid}]")
        for k, label in (("chg_1m", "1 month"), ("chg_6m", "6 months"), ("chg_1y", "1 year"), ("chg_5y", "5 years")):
            if k in s:
                L.append(f"- Change over {label} (since {s[k][1]}, dividend-adjusted): {pct(s[k][0])} [DERIVED {sid}]")
        L.append(f"- 52-week high: {s['high_52w'][0]:,.2f} {cur} on {s['high_52w'][1]} [{sid}]")
        L.append(f"- 52-week low: {s['low_52w'][0]:,.2f} {cur} on {s['low_52w'][1]} [{sid}]")
        if "max_drawdown" in s:
            dd, a, b = s["max_drawdown"]
            L.append(f"- Deepest fall in the window: {pct(dd)}, from the peak on {a} to the low on {b} [DERIVED {sid}]")
        if "best_day_1y" in s:
            L.append(f"- Best day in the last year: {pct(s['best_day_1y'][0])} on {s['best_day_1y'][1]} [DERIVED {sid}]")
            L.append(f"- Worst day in the last year: {pct(s['worst_day_1y'][0])} on {s['worst_day_1y'][1]} [DERIVED {sid}]")
        L.append(f"- Full daily series: `prices.csv` ({len(p['rows'])} trading days, from {p['rows'][0]['date']}) [{sid}]")
    else:
        L.append("- No price data. See Gaps.")
    L += ["", "## Financials (annual, as filed with the SEC)", ""]
    if fin and fin["table"]:
        ends = sorted({e for col in fin["table"].values() for e in col})[-5:]
        L.append("| | " + " | ".join(f"FY ending {e}" for e in ends) + " |")
        L.append("|---|" + "---|" * len(ends))
        for label, col in fin["table"].items():
            unit = next(iter(col.values()))[1]
            cells = [money(col[e][0], unit) if e in col else "n/a" for e in ends]
            L.append(f"| {label} ({unit}) | " + " | ".join(cells) + " |")
        L += ["", f"All figures [{fin['sid']}]. Concepts used: " + "; ".join(
            f"{lab} = `{next(iter(col.values()))[2]}`" for lab, col in fin["table"].items()) + ".",
              "Check a figure before it goes on screen: XBRL tags can be restated, and IFRS and US GAAP "
              "definitions differ."]
    else:
        L.append("- No SEC financials. See Gaps. Get the annual report from the company's investor "
                 "relations site and tag each figure you add with its URL.")
    L += ["", "## Recent filings", ""]
    if fil and fil["filings"]:
        for x in fil["filings"]:
            per = f", period {x['period']}" if x.get("period") else ""
            L.append(f"- {x['filed']} {x['form']}{per}: [{x.get('description') or 'document'}]({x['url']}) [{fil['sid']}]")
    else:
        L.append("- None found. See Gaps.")
    L += ["", "## News (headlines only, newest first)", "",
          "A headline is not a fact. Open the article and cite the article itself before a script uses it.", ""]
    for n in d.get("news", []):
        L.append(f"- {n['date']} {n['publisher']}: [{n['title']}]({n['url']}) [{n['via']}]")
    if not d.get("news"):
        L.append("- No news fetched. See Gaps.")
    L += ["", "## Gaps", ""]
    L += [f"- {g}" for g in d.get("gaps", [])] or ["- None."]
    L += ["", "## Analyst notes", "",
          "Story angles and context go here. Every line ends in a source tag or `[GUESS]`. "
          "Add a new source to the list below before you cite it.", "",
          "## Sources", ""]
    for x in d["sources"]:
        L.append(f"- [{x['id']}] {x['name']}: {x['url']} (retrieved {x['retrieved']})")
    return "\n".join(L) + "\n"


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def cmd_run(a):
    out = a.out or os.path.join("research", f"{slug(a.ticker)}-{NOW.date().isoformat()}")
    f = Fetcher(os.path.join(out, "raw"), offline=a.offline)
    gaps = []

    p = yahoo_prices(f, a.ticker) or stooq_prices(f, a.ticker)
    if not p or not p["rows"]:
        gaps.append(f"No prices for {a.ticker} from Yahoo or Stooq. Check the ticker with `resolve`.")
        p = None
    name = a.name or (p or {}).get("name") or a.ticker

    fil = fin = None
    cik, _, why = sec_lookup(f, a.ticker, name, a.cik)
    if cik:
        fil = sec_filings(f, cik, a.filings)
        fin = sec_financials(f, cik)
        if not fil:
            gaps.append(f"SEC filing index for CIK {cik} could not be fetched.")
        if not fin or not fin["table"]:
            gaps.append(f"No annual XBRL financials for CIK {cik}.")
    else:
        gaps.append(f"No SEC filings: {why}. Use the annual report from investor relations "
                    "(or the AFM / national register) and cite it.")

    query = a.query or news_query(name)
    news = merge_news([google_news(f, query, a.lang, a.days), gdelt_news(f, query, a.days)], a.news)

    for what, url, err in f.errors:
        gaps.append(f"{what} failed ({err}): {url}")

    d = {"ticker": a.ticker, "name": name, "sec_match": why, "generated": NOW.isoformat(), "prices": p,
         "stats": price_stats(p["rows"]) if p else {}, "filings": fil, "financials": fin,
         "news": news, "gaps": gaps, "sources": f.sources}
    os.makedirs(out, exist_ok=True)
    if p:
        with open(os.path.join(out, "prices.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["date", "close", "adjclose", "volume"])
            w.writeheader(); w.writerows(p["rows"])
    slim = dict(d, prices={k: v for k, v in (p or {}).items() if k != "rows"} or None)
    json.dump(slim, open(os.path.join(out, "facts.json"), "w"), indent=1, default=str)
    open(os.path.join(out, "factsheet.md"), "w").write(render(d))
    print(f"wrote {out}/factsheet.md  ({len(f.sources)} sources, {len(news)} headlines, {len(gaps)} gaps)")
    for g in gaps:
        print("  gap:", g)
    return 0


def cmd_resolve(a):
    f = Fetcher(os.path.join(a.out or "research", "_resolve", "raw"))
    hits, _ = yahoo_search(f, a.query)
    if not hits:
        print("no matches" + (f" ({f.errors[-1][2]})" if f.errors else ""))
        return 1
    for h in hits:
        print(f"{h['symbol']:<12} {h['type'] or '':<8} {h['exchange'] or '':<14} {h['name'] or ''}")
    return 0


TAG = re.compile(r"\[(?:DERIVED )?S\d+\]|\[GUESS\]")
NUMBER = re.compile(r"(?<![\w/#-])[-+]?\d[\d,.]*\s?(%|bn|m|k)?(?![\w/-])")


def cmd_check(a):
    """Flags lines that state a number but carry no source tag. Ignores headings, tables whose
    caption carries the tag, link targets, dates and the Sources list."""
    bad, section = [], ""
    for i, line in enumerate(open(a.path, encoding="utf-8"), 1):
        line = line.rstrip("\n")
        if line.startswith("#"):
            section = line.lstrip("# ").lower(); continue
        if section.startswith(("sources", "gaps")) or not line.strip():
            continue
        if line.startswith("|"):
            continue  # table rows: the line under the table carries the tag; checked below
        text = re.sub(r"\]\([^)]*\)", "]", line)                 # drop link targets
        text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", text)        # dates are not claims
        text = re.sub(r"`[^`]*`", "", text)
        if NUMBER.search(text) and not TAG.search(line):
            bad.append((i, line.strip()))
    for i, line in bad:
        print(f"line {i}: untagged number: {line[:110]}")
    print(f"{len(bad)} untagged line(s)" if bad else "every number is tagged")
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("resolve", help="find the ticker for a company name")
    r.add_argument("query"); r.add_argument("--out")
    r.set_defaults(fn=cmd_resolve)
    u = sub.add_parser("run", help="fetch everything and write the fact sheet")
    u.add_argument("ticker", help="Yahoo-style ticker: ASML.AS, AD.AS, AAPL, SAP.DE")
    u.add_argument("--name", help="company name, used for news search and SEC matching")
    u.add_argument("--query", help="news search text if the name is ambiguous")
    u.add_argument("--cik", help="SEC CIK, if the ticker match is wrong or missing")
    u.add_argument("--lang", default="nl", choices=sorted(LANGS), help="news language (default nl)")
    u.add_argument("--days", type=int, default=90, help="news window in days (default 90)")
    u.add_argument("--news", type=int, default=15, help="headlines to keep (default 15)")
    u.add_argument("--filings", type=int, default=12, help="filings to list (default 12)")
    u.add_argument("--out", help="output folder (default research/<ticker>-<date>)")
    u.add_argument("--offline", action="store_true", help="replay the raw/ cache, fetch nothing")
    u.set_defaults(fn=cmd_run)
    c = sub.add_parser("check", help="flag numbers in a fact sheet or script that have no source tag")
    c.add_argument("path"); c.set_defaults(fn=cmd_check)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
