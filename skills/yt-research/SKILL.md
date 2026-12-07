---
name: yt-research
description: >-
  Research one listed company before a video about it: share price history,
  SEC filings and annual financials, and recent news, written into a fact
  sheet where every number carries its source. Use for "research ASML",
  "make a fact sheet on Ahold", "what's the story with this stock", any
  company or ticker the user wants a video or Short about, and always
  before /yt-script writes about a company.
---

# yt-research

A fact sheet with a source on every number, so the script can't make one up.

One tool lives in this folder. It runs on a plain Python 3 and needs no key.

```bash
python3 research.py resolve "Ahold"                          # which ticker do they mean?
python3 research.py run AD.AS --name "Ahold Delhaize"        # fetch it all, write the sheet
python3 research.py run AAPL --lang en                       # US company, English news
python3 research.py check research/ad-as-<date>/factsheet.md # any numbers without a source?
```

`run` writes `research/<ticker>-<date>/` with `factsheet.md`, `facts.json`, `prices.csv` and
`raw/`, a copy of every download. `--offline` replays `raw/` without fetching anything.

## Before you run it

1. **Pin the ticker.** If the user gave a name, run `resolve` and pick the listing on the home
   exchange (`.AS` for Amsterdam, `.DE`, `.PA`, `.L`, none for the US). If two look plausible, ask.
   The wrong listing means the wrong currency and prices.
2. **SEC_USER_AGENT.** The SEC asks every client to say who it is. If the variable isn't set,
   ask the user once for a name and email to put in it. Never use their email without asking.
3. Defaults are Dutch news (`--lang nl`) over 90 days. Use `--lang en` for a US company or an
   English-speaking audience.

## What it gets, and from where

| part | source | caveat |
| --- | --- | --- |
| prices | Yahoo Finance chart endpoint, Stooq as fallback | unofficial, breaks now and then |
| filings, financials | SEC EDGAR + XBRL company facts | only companies that file with the SEC |
| news | Google News RSS + GDELT | headlines only; GDELT rate-limits hard |

Most European companies **don't file with the SEC**. ASML, Philips and ING do. Ahold,
Adyen and Heineken don't. When there are no SEC filings the sheet says so under Gaps. Fill
the financials from the annual report on the company's investor relations site, and add that
URL as a new source.

The tool matches a European ticker to an SEC filer only when the company name agrees, so
`AD.AS` (Ahold) is never confused with `AD` (an unrelated US company). A match found by
name alone is tagged `[GUESS]` in the sheet. Confirm it, or pass `--cik`.

## The tags

- `[S3]`: fetched from source 3 in the Sources list.
- `[DERIVED S1]`: arithmetic the tool did on source 1 (returns, drawdown, best and worst day).
- `[GUESS]`: your judgement or the user's. It is not a fact, and a script must never say it as one.

## After it runs

1. Read the Gaps section first and tell the user what's missing. Don't paper over it.
2. Open the two or three news items that matter and read the article, not the headline. Add
   each article to Sources as a new `[S#]` before you cite it.
3. Write **Analyst notes**: three to five story angles, each one line, each ending in its tags.
   Good angles come from the numbers: the deepest fall and what happened that week, the
   biggest day, revenue against share price, a filing that changed something.
4. Run `check` on the sheet. Every number has a tag before you hand it over.

## What to hand back

- the path to `factsheet.md`, plus the five numbers a viewer would remember, with their tags
- the gaps, in one line each
- the three best story angles, each marked with whether it rests on facts or on a `[GUESS]`
- then: **ready for /yt-script, or dig further?**

## The gate

This is research, not advice. The sheet states what was filed, traded and reported. It never
says buy, sell or hold, and neither does any script built on it. Nothing here publishes.
