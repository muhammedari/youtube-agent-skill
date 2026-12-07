#!/usr/bin/env python3
"""Offline test: builds a raw/ cache shaped exactly like the live APIs (shapes checked against
the real endpoints on 2026-12-07; the ASML financial figures are the real filed ones), replays it
with --offline, and checks the fact sheet. No network needed.

    python3 test_research.py
"""
import datetime as dt, json, math, os, subprocess, sys, tempfile
import research as R

HERE = os.path.dirname(os.path.abspath(__file__))


def put(raw, url, body):
    os.makedirs(raw, exist_ok=True)
    idx_path = os.path.join(raw, "index.json")
    idx = json.load(open(idx_path)) if os.path.exists(idx_path) else {}
    key = R.Fetcher._key(None, url)
    open(os.path.join(raw, key), "wb").write(body if isinstance(body, bytes) else json.dumps(body).encode())
    idx[key] = {"url": url, "retrieved": "2026-12-07T20:00:00+00:00", "what": "fixture"}
    json.dump(idx, open(idx_path, "w"))


def fixtures(raw):
    # prices: 5 years of weekdays, a smooth rise with one crash, last close 1222.6 EUR
    start = dt.datetime(2021, 12, 7, tzinfo=dt.timezone.utc)
    ts, close = [], []
    d = start
    while d.date() <= dt.date(2026, 12, 4):
        if d.weekday() < 5:
            ts.append(int(d.timestamp()))
            i = len(ts)
            close.append(round(700 + i * 0.4 + 60 * math.sin(i / 40) - (150 if 900 < i < 960 else 0), 2))
        d += dt.timedelta(days=1)
    close[-1] = 1222.6
    put(raw, "https://query1.finance.yahoo.com/v8/finance/chart/ASML.AS?range=5y&interval=1d"
             "&includeAdjustedClose=true&events=div,split",
        {"chart": {"result": [{"meta": {"currency": "EUR", "fullExchangeName": "Amsterdam",
                                         "longName": "ASML Holding N.V."},
                                "timestamp": ts,
                                "indicators": {"quote": [{"close": close, "volume": [1] * len(ts)}],
                                               "adjclose": [{"adjclose": close}]}}]}})
    put(raw, "https://www.sec.gov/files/company_tickers.json",
        {"0": {"cik_str": 937966, "ticker": "ASML", "title": "ASML HOLDING NV"},
         "1": {"cik_str": 821130, "ticker": "AD", "title": "ARRAY DIGITAL INFRASTRUCTURE, INC."},
         "2": {"cik_str": 313216, "ticker": "PHG", "title": "KONINKLIJKE PHILIPS NV"}})
    put(raw, "https://data.sec.gov/submissions/CIK0000937966.json",
        {"name": "ASML HOLDING NV", "sicDescription": "Special Industry Machinery, NEC", "fiscalYearEnd": "1231",
         "addresses": {"business": {"stateOrCountryDescription": "Netherlands"}},
         "filings": {"recent": {"form": ["S-8 POS", "6-K", "20-F"], "filingDate": ["2026-10-15", "2026-10-14", "2026-02-25"],
                                "reportDate": ["", "2026-09-27", "2025-12-31"],
                                "accessionNumber": ["0001628280-26-065952", "0001628280-26-065813", "0001628280-26-011378"],
                                "primaryDocument": ["a.htm", "form6-kquarterlyfilings.htm", "asml-20251231.htm"],
                                "primaryDocDescription": ["S-8 POS", "6-K", "20-F"]}}})
    def fy(vals, flow=True):
        out = []
        for end, val, accn, filed in vals:
            row = {"end": end, "val": val, "accn": accn, "fy": int(end[:4]), "fp": "FY", "form": "20-F", "filed": filed}
            if flow:
                row["start"] = end[:4] + "-01-01"
            out.append(row)
        # a quarterly fact that must be ignored
        out.append({"start": "2025-07-01", "end": "2025-09-30", "val": 1, "fp": "Q3", "form": "6-K", "filed": "2025-10-15"})
        return out
    A24, A25 = ("0000937966-25-000009", "2025-03-05"), ("0001628280-26-011378", "2026-02-25")
    put(raw, "https://data.sec.gov/api/xbrl/companyfacts/CIK0000937966.json", {"facts": {"us-gaap": {
        "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"EUR": fy([("2024-12-31", 28262900000, *A24), ("2025-12-31", 32667300000, *A25)])}},
        "Revenues": {"units": {"EUR": fy([("2017-12-31", 9052800000, "x", "2018-02-01")])}},   # stale concept: must lose
        "NetIncomeLoss": {"units": {"EUR": fy([("2024-12-31", 7571600000, *A24), ("2025-12-31", 9609400000, *A25)])}},
        "EarningsPerShareDiluted": {"units": {"EUR/shares": fy([("2024-12-31", 19.24, *A24), ("2025-12-31", 24.71, *A25)])}},
        "Assets": {"units": {"EUR": fy([("2024-12-31", 48589600000, *A24), ("2025-12-31", 50566600000, *A25)], flow=False)}},
    }}})
    rss = ("<rss><channel>"
           "<item><title>Zorgen ASML over Europa zijn toegenomen - bnr.nl</title><link>https://news.google.com/rss/articles/x1</link>"
           "<pubDate>Fri, 27 Nov 2026 04:31:00 GMT</pubDate><source url='https://bnr.nl'>bnr.nl</source></item>"
           "<item><title>ASML wint terrein - NOS</title><link>https://news.google.com/rss/articles/x2</link>"
           "<pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate><source url='https://nos.nl'>NOS</source></item>"
           "</channel></rss>").encode()
    put(raw, "https://news.google.com/rss/search?q=ASML+when%3A90d&hl=nl&gl=NL&ceid=NL%3Anl", rss)
    # GDELT deliberately missing: it rate-limits hard, and a missing source must become a gap, not a crash


def main():
    out = tempfile.mkdtemp()
    fixtures(os.path.join(out, "raw"))
    rc = R.main(["run", "ASML.AS", "--offline", "--out", out])
    assert rc == 0
    sheet = open(os.path.join(out, "factsheet.md")).read()
    checks = {
        "name from price meta": "# Fact sheet: ASML Holding N.V. (ASML.AS)" in sheet,
        "last close": "Last close: 1,222.60 EUR" in sheet,
        "real revenue, newest concept wins": "32.67 bn" in sheet and "9.05 bn" not in sheet,
        "EPS kept as per-share": "24.71" in sheet,
        "quarterly fact ignored": "| Revenue (EUR) | 28.26 bn | 32.67 bn |" in sheet,
        "filing link": "https://www.sec.gov/Archives/edgar/data/937966/000162828026011378/asml-20251231.htm" in sheet,
        "news publisher stripped from title": "bnr.nl: [Zorgen ASML over Europa zijn toegenomen]" in sheet,
        "missing GDELT is a gap": "GDELT" in sheet.split("## Gaps")[1],
        "derived tags": "[DERIVED S" in sheet,
    }
    # wrong-company guard: AD.AS must not become Array Digital, Philips found by name
    f = R.Fetcher(os.path.join(out, "raw"), offline=True)
    checks["AD.AS not matched to AD"] = R.sec_lookup(f, "AD.AS", "Koninklijke Ahold Delhaize N.V.")[0] is None
    checks["Philips found by name"] = R.sec_lookup(f, "PHIA.AS", "Koninklijke Philips N.V.")[0] == 313216
    checks["check passes on the sheet"] = R.main(["check", os.path.join(out, "factsheet.md")]) == 0
    bad = os.path.join(out, "bad.md")
    open(bad, "w").write("## Analyst notes\n\nRevenue grew 15% last year.\nMargin is 30% [GUESS]\n")
    checks["check catches an untagged number"] = R.main(["check", bad]) == 1
    for k, v in checks.items():
        print(("ok   " if v else "FAIL ") + k)
    if not all(checks.values()):
        print("\n" + sheet)
        return 1
    print(f"\nall {len(checks)} checks passed. Sheet: {out}/factsheet.md")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    sys.exit(main())
