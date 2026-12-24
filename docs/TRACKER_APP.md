# Tracker app API (laptop)

The unified Reselling app on the laptop serves the tracker at `http://127.0.0.1:8765`. Finder modules are separate; this document is only for the tracker and the daily email-check routine.

The store is local JSON: `data/tracker.json`. SKUs are `RT-0001` upward. The Inventory sheet is the historical source; the laptop app is what you update day to day.

## Auth

All `/api/tracker/*` routes require a signed-in session when a PIN is set. On the laptop itself, if no PIN is set yet, localhost is allowed without a cookie.

When a PIN is set (recommended before any phone link):

1. From the same machine, `POST /api/auth/login` with `{"pin":"<PIN>"}`.
2. The response sets an `HttpOnly` cookie named `rs_session` (30 days).
3. Send that cookie on later requests (`credentials: "include"` or a `Cookie` header).

Remote (Cloudflare phone link) traffic is never treated as local. The routine should call **localhost on the laptop**, not the phone tunnel. Do not start the tunnel just to run the email check.

Login is throttled (8 attempts / minute).

## Statuses

| Stage key | Label | Meaning |
|---|---|---|
| `bought` | Bought | Just logged, not yet waiting on the seller |
| `awaiting_dispatch` | Awaiting dispatch | Bought, seller has not shipped |
| `in_transit` | Shipped | Seller shipped / in transit |
| `ready_to_collect` | Ready to collect | At a locker or pickup point, not collected |
| `collected` | Arrived | Collected / arrived (usually then `to_list`) |
| `to_list` | To list | Here, not listed yet |
| `listed` | Listed | Live on Vinted (or another platform) |
| `sold` | Sold | Sold, not yet posted (`to_send` is the same job) |
| `to_send` | To post | Alias of “sold, needs posting” |
| `posted` | Posted | Parcel sent to the buyer |
| `completed` | Completed | Done |
| `cancelled` / `voided` | Cancelled | Cancelled or refunded |

New buys default to `awaiting_dispatch`. Notes on the Inventory sheet are parsed on startup: “Shipped DD/MM, est. delivery …”, “Delivered DD/MM – needs shelf spot”, “not yet sent/shipped”, and “ready for collection at …” are mapped into these statuses and date fields.

## To do lists

`GET /api/tracker/todo` returns the same groups the Tracker tab shows. **Ready to collect is first**, with a total count, the oldest wait in days, and items grouped by locker / pickup location.

```json
{
  "ok": true,
  "as_of": "2026-11-30T14:55:00+00:00",
  "ready_to_collect": {
    "count": 2,
    "oldest_wait_days": 3,
    "by_location": [
      {
        "location": "InPost locker, Tesco Anytown",
        "count": 2,
        "oldest_wait_days": 3,
        "items": [
          {
            "sku": "RT-0029",
            "title": "Nike Dunks, UK 5.5",
            "wait_days": 3,
            "pickup_location": "InPost locker, Tesco Anytown",
            "advance": { "action": "collected", "label": "I've collected it" }
          }
        ]
      }
    ],
    "items": []
  },
  "not_sent": { "count": 0, "chase_after_days": 3, "items": [] },
  "arriving": { "count": 0, "items": [] },
  "to_list": { "count": 0, "items": [] },
  "to_post": { "count": 0, "items": [] },
  "price_drop": { "count": 0, "after_days": 14, "items": [] }
}
```

- **Not sent yet** — bought but the seller has not shipped. `flag: true` when waiting more than 3 days (chase or cancel on Vinted).
- **Arriving soon** — shipped, with `expected` (from “est. delivery DD–DD/MM”). `overdue: true` if that window has passed.
- **To list** — collected / delivered and not listed.
- **Sold, needs posting** — sold, not posted.
- **Listed over 14 days** — suggest a price drop. The one-tap action is `price_dropped` (it does not change stage; it resets the 14-day clock).

`GET /api/tracker/items` and `GET /api/tracker/stats` still return the full inventory and totals.

## Email-check routine: `POST /api/tracker/event`

This is the hook for the daily email check. It is authenticated like the other tracker APIs. Never buy, message a seller, or click Pay from this API.

Body (JSON):

| Field | Required | Notes |
|---|---|---|
| `event` | yes | `ready_to_collect`, `shipped`, `delivered`, `collected`, `sold`, `posted`, or `listed` |
| `sku` | one of these | Preferred. Example `RT-0029` |
| `listing_id` or `item_id` or `url` | one of these | Vinted item id, or a `/items/123` URL |
| `title` | fallback | Used only when it matches **exactly one** open item |
| `date` | no | When it happened (`YYYY-MM-DD` or ISO). Default: now (Europe/London) |
| `location` or `pickup_location` or `locker` or `collect_location` | no | Locker / pickup name, from the email when known |
| `code` or `collect_code` | no | For `ready_to_collect`: locker collection code (shown big on the shoe card and To-do row; tap to copy) |
| `collect_by` | no | For `ready_to_collect`: collect-by time/date from the email, when present |
| `expected` or `expected_to` | no | For `shipped`: `"02–04/12"` or `2026-12-04` |
| `expected_from` | no | Start of the delivery window |
| `sold_price` | no | For `sold` |
| `platform` | no | For `listed` or `posted`: `ebay`, `vinted`, or `facebook` |
| `listed_url` / `listing_url` / `url` | no | For `listed`: your new sale listing URL. Stored as `listed_url`. Does **not** overwrite the original purchase `url` / `listing_id`. |
| `listed_id` | no | For `listed`: eBay item number or Vinted item id of the sale listing (also parsed from the URL). |
| `list_price` or `price` | no | For `listed`: asking price |
| `listed_ts` | no | When it was listed. Defaults to `date` or now. |
| `notes` | no | Appended to the item notes |
| `who` | no | Default `email` |

Event meanings:

- **`ready_to_collect`** — Vinted or InPost “ready for collection” / “ready to collect” email. Sets stage `ready_to_collect`, `ready_ts`, `collect_location` / `pickup_location` (To do groups by locker), and `collect_code` / `collect_by` when the email has them. The app shows the code large and tappable-to-copy on the item card and on each Ready to collect row.
- **`shipped`** — the seller shipped (tracking / “your order is on its way”). Sets `in_transit`, `shipped_ts`, and the expected window when given.
- **`delivered`** — arrived at home, or collected from a locker. Sets `to_list` (ready to photograph / list). If the email is “delivered to locker, waiting for collection”, use `ready_to_collect` instead.
- **`sold`** — your listing sold. Sets `sold` (appears under “Sold, needs posting”).

- **`collected`** — Vinted/InPost/Evri “parcel collected” / “you picked up your parcel”. Same effect as `delivered` (stage `to_list`, `delivered_ts`, `collected_ts`) and clears it from Ready to collect. Also clears `collect_code` and `collect_by` so the code is hidden. Never use `ready_to_collect` for these.
- **`listed`** — you listed the item (eBay “{title}… has been listed” / “is live!”, or a Vinted “item uploaded” / “listing is live” email). Moves `to_list` (or `collected`) to `listed`, and stores `list_platform`, `listed_url`, `listed_id`, `list_price`, `listed_ts`. If the item is already `sold`, `posted`, or `completed`, the listing link/price may be stored but the **stage is not moved backwards**. Incoming purchase `url` / `listing_id` are left alone.

- **`posted`** — you sent an item to a buyer (Vinted “you sent” / drop-off confirmation, eBay “you shipped” / shipped-by-you). Sets stage `posted`, `posted_ts`, and `sold_ts`/`sold_date` if missing (sold + posted in one step). Optional: `sold_price`, `tracking` (→ `out_tracking`), `platform` (`vinted`/`ebay` → `sold_platform`).

Aliases accepted: `ready`, `ready_for_collection`, `inpost_ready`, `dispatched`, `in_transit`, `arrived`, `picked_up`, `parcel_collected`, `sale`, `sent`, `you_sent`, `dropped_off`, `drop_off`, `shipped_by_you`, `sent_to_buyer`, `you_listed`, `has_been_listed`, `item_uploaded`, `listing_live`, `is_live`.


Example listed event:

```json
{"event":"listed","sku":"RT-0004","platform":"ebay","listed_url":"https://www.ebay.co.uk/itm/35600111222","list_price":28.50,"listed_ts":"2026-12-01T10:00:00"}
```

Example posted event:

```json
{"event":"posted","title":"Adidas Spezial burgundy UK 8","platform":"vinted","date":"2026-11-29","tracking":"H01ABC..."}
```

Response: `{ "ok": true, "sku": "RT-0029", "item": {…}, "todo": {…} }`. `404` if no item matches, `400` if `event` is missing or invalid, `401` if a PIN is set and there is no session.

Examples:

```http
POST /api/tracker/event
Content-Type: application/json

{"event":"ready_to_collect","sku":"RT-0029","location":"InPost Locker - Tesco Express, 1 Example Street, Anytown","code":"121296","date":"2026-11-30T14:44:00"}
```

```http
POST /api/tracker/event
Content-Type: application/json

{"event":"shipped","listing_id":"10957586652","expected":"02–04/12","date":"2026-11-28"}
```

```http
POST /api/tracker/event
Content-Type: application/json

{"event":"delivered","title":"Women's Adidas Gazelle, UK 7, white","date":"2026-11-20"}
```

```http
POST /api/tracker/event
Content-Type: application/json

{"event":"sold","sku":"RT-0001","sold_price":35,"date":"2026-11-30"}
```

## One-tap advance from the app

`POST /api/tracker/item/{sku}/advance` with optional `{"action":"collected"}` (or `shipped`, `listed`, `posted`, `completed`, `price_dropped`, `ready_to_collect`). If `action` is omitted, the next step for the current stage is used.

Typical path: awaiting dispatch → shipped → (ready to collect, from email) → collected (to list) → listed → sold → posted → completed.

## Other tracker routes

- `GET /api/tracker/items` — all items, including cancelled.
- `POST /api/tracker/items` — create.
- `GET` / `PATCH /api/tracker/item/{sku}` — read / update fields (`stage`, `notes`, `list_price`, …).
- `POST /api/tracker/from-find` — create from a finder card.
- `GET /api/tracker/stats` — open counts and week totals.

Times in payloads are Europe/London. Do not log or return secrets, cookies, or webhook URLs.

## Which email → which event (Vinted Gmail)

| Email (sender / subject or text) | Event |
|---|---|
| Vinted "Order update for X" — "Your order is on its way! Estimated delivery is …" | `shipped` (+ `expected`) |
| Vinted "Order update for X" — "Your order is ready at <locker>. Use code …" / InPost via Vinted "Your parcel is ready to collect" | `ready_to_collect` (+ `location`, `code`, `collect_by` when known) |
| InPost via Vinted "Parcels over & out" / "Thanks for stopping by … now in your hands"; Vinted "X - Confirmation needed" (marked as delivered); "Leave feedback for the seller" | `collected` |
| eBay "{title}... has been listed" (or older "✅ {title}... is live!"); Vinted "item uploaded" / "listing is live" / "your item is now visible" | `listed` |
| Vinted "You've sold an item on Vinted" | `sold` |
| InPost "Your parcel is locker-ed up" (thanks for dropping off) / "heading their way" (to your buyer); Vinted/eBay "you sent"/"you shipped" | `posted` |
| InPost "It's ready for them to collect" / "It's been collected" (by your buyer) | already `posted`; no change needed |
| Vinted "Your order has been cancelled … refunded" | not an event. Set stage `cancelled` via `POST /api/tracker/item/{sku}` |

The InPost "ready to collect" email does not name the item. Match it with the Vinted "Order update … ready at" email sent the same minute (that one has the title). Match by SKU when known, otherwise by `title` plus seller. Ambiguous titles (several "Adidas Spezial") return 404 `No matching tracker item.`, so report those to the user rather than guessing.

Notes-based inference (`refresh_from_notes`) never moves an item backwards once an email event has set its stage.

## Shoe pricer

The Pricer tab and `python -m pricer` give eBay UK sold-comp prices (exact style code + size) and ACCEPT / COUNTER / DECLINE advice for buyer offers. Routes: `GET /api/pricer/report`, `POST /api/pricer/run` (`{"fetch": true}`), `POST /api/pricer/offer` (`{"sku":"RT-0030","amount":17,"list_price":23}`). Items accept a new `style_code` field via `PATCH /api/tracker/item/{sku}`. Advice only. See `docs/PRICER.md`.
