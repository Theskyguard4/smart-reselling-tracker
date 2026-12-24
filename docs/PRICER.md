# Shoe Pricer

A separate module (`pricer/`) built into the Reselling app. It prices every shoe you are selling from **real eBay UK sold prices** for the **exact model, colourway and size**, and advises on buyer offers. **Advice only:** it never lists anything, never replies to buyers, never contacts sellers and never buys.

## Where it lives

| What | Where |
|---|---|
| Code | `pricer/identity.py` (exact pair ID), `pricer/ebay.py` (polite fetch, parse, cache, back-off), `pricer/engine.py` (comps, stats, prices, offers), `pricer/__main__.py` (CLI) |
| App | **Pricer** tab (between Dashboard and Finder). Routes: `GET /api/pricer/report`, `POST /api/pricer/run`, `POST /api/pricer/offer`. Same PIN session as the tracker. |
| Settings | `data/pricer.json` (optional; any key overrides the defaults below) |
| Output | `data/pricer_report.json`, `data/pricer_report.csv`, offer log `data/pricer_offers.jsonl` |
| Cache / back-off | `data/pricer_cache/` (24 h), `data/pricer_backoff.json` |
| Tests | `test_pricer.py` (no network) |

## Never guesses

A pair is priced only when it has:

- a **style code** (the best key, for example `BD7632` or `DZ5485-106`), typed into the new **Style code** box on the item, or present in the title, **or**
- a confirmed model **plus a named colourway** (a word that is not just a basic colour, such as Royal Toe, Panda, Psychic Blue or Pure Platinum),

**and** a UK size.

Anything else is **CHECK**, with what to send: the style code from the tongue label or box, or a photo of the label, and the size. Unsure models show the finder's top candidate marked "check model". Basic colours alone, such as "light blue Spezial" or "Blue/Grey/Cream 9060", are never enough.

A sold listing only counts as a comp when:

- **Model:** it is the same model.
- **Colourway:** it has the same style code in the title (weight 1). A listing that came from the code search but has no code in its title counts only if every colour word matches (weight 0.7).
- **Size:** it is the exact UK size. ±0.5 counts at weight 0.5 and ±1 at weight 0.25, and both are labelled NEARBY.

Excluded: fake or replica listings, lots and bundles, box-only, laces-only and parts, damaged or "read description" listings, kids or adult mismatches, new pairs when yours is used, price ranges, titles with no size or several sizes, a different style code, and outliers outside 1.5×IQR.

Too few comps (fewer than 3 exact, or effective n under 4) gives **Insufficient data**. No price is made up.

## What you get per pair

- **Comps:** count (exact, nearby, effective) and sold date range.
- **Sold prices:** median and IQR.
- **Trend:** last 30 days against days 31–120, when there are enough dated sales.
- **Condition adjustment:** an *estimate*. Very good ×1.00, Good ×0.93, Satisfactory ×0.82, unknown ×0.93.
- **Vinted list price:** about 15% above target, rounded up to whole pounds, so Vinted's 10–20% offers and suggested discounts land on target.
- **Target sale:** the condition-adjusted median.
- **Min accept:** the quick-sale price (adjusted p25), raised to cost + £5 when the comps allow it. If they don't, it says so.
- **Max value:** the adjusted p75.
- **eBay equivalents:**
  - BIN + Best Offer list price, auto-accept and auto-decline prices, worked out so each one nets the same as the Vinted price.
  - Business-seller fees: 11.9% (7% at £100 or more) + 0.35% + 30p/40p per order, from the eBay UK business fee page, 1 Dec 2026.
  - Postage of £3.50 in and £3.50 out is an *estimate*. Change it in `data/pricer.json` (`"ebay": {"postage_charged": …, "postage_cost": …}`), or set `"seller_type": "private"` for no fees.
- **Profit:** net and profit against cost at every price.
- **Staleness:** under 7 days, hold. From 7 days, a small drop. From 14, drop to target. From 21, drop to quick-sale or delete and re-upload. The current list price is flagged when it sits outside the comps.
- **Sheet note:** a one-line note (`sheet_note`) the routine may put in AH Notes. The pricer never writes the sheet itself.

## Data sources

- **eBay UK sold + completed** (primary). UK sellers only. Pre-owned for used pairs, new for new pairs.
  - Requests go one at a time, at least 8 s apart plus jitter, capped at 30 per run.
  - Results are cached for 24 h.
  - A **403 or 429 stops the run with no retry.** It then backs off for 6 h after a 403 or 1 h after a 429.
  - eBay has its own request budget and session, completely separate from the finder's Vinted polling.
- **Browser-collected comps.** `python -m pricer queries --json` prints the exact sold URLs as a template. Fill in `{title, price, sold_date, url, condition}` and run `python -m pricer import-comps FILE`.
- **Sweep pool** (`data/pricer_pool.json`, from the 2 Dec browser sweeps). These are real sold prices but without dates, judged by the same strict filter.
- **Vinted:** it publishes no sold prices, so it is **never** used as sold data. Active Vinted listings are not fetched, so the finder's Vinted budget is untouched.

## CLI

Run from the app folder (the repository root):

```
python -m pricer price                       # all pairs being sold (to list / arrived / listed), cache only
python -m pricer price --fetch               # allow polite eBay requests
python -m pricer price --sku RT-0030 --fetch
python -m pricer price --incoming            # include pairs still on the way
python -m pricer price --sheet-csv inv.csv   # merge an Inventory tab CSV over tracker.json
python -m pricer offer --item RT-0030 --amount 17 --list 23 [--cost 11.39] [--title "<listing title>"] [--json]
python -m pricer queries [--json] [--title "<listing title>"]
python -m pricer import-comps FILE
python -m pricer status                      # back-off and cache
```

## Offer advisor (for the email-sync routine)

```
python3 -m pricer offer --item <SKU> --amount <offer> --list <list price from email> --cost <buy+sourcing from sheet> --title "<listing title from email>" --json
```

- When no SKU matches, leave out `--item` and keep `--title`. The style code and size in the title are used.
- The output is JSON: `verdict` (ACCEPT / COUNTER / DECLINE / CHECK), `counter`, `reason`, `line` (one line for the sheet note) and `profit_at_offer`.
- Without verified comps, the reason says "no verified sold comps … based on list price and cost only" and asks for the style code or size.
- Exit code 2 means an unknown SKU with no title given.
- Advice only. Never reply to the buyer.

How offers are judged:

- **With comps:**
  - At or above target: ACCEPT.
  - Between min and target: COUNTER halfway, or ACCEPT once listed 14+ days.
  - From 85% of min up to min: COUNTER at min or above.
  - Below that, or at cost: DECLINE.
  - If your list price is already under the market min, it never counters above your list.
- **Without comps:**
  - At or above max(90% of list, cost + £5): ACCEPT.
  - At cost + £1 or less: DECLINE.
  - Otherwise: COUNTER at max(92% of list, cost + £5).
