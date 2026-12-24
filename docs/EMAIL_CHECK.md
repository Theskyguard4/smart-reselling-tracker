# Daily email check (tracker)

Read-only on Gmail: never send, reply, archive, trash, or label mail. Never print PINs, session cookies, webhooks, or tokens.

The laptop tracker API is `http://127.0.0.1:8765`. Call **localhost on the laptop**, not the phone tunnel. Auth is the same as [TRACKER_APP.md](TRACKER_APP.md): if a PIN is set, `POST /api/auth/login` then send the `rs_session` cookie with each `POST /api/tracker/event`.

Helper (pure classify + match, no Gmail side effects): `email_check.py` in the finder repo.

```bash
python email_check.py --emails emails.json --items tracker.json --out plan.json
```

Apply only the `plan.apply` payloads, each as `POST /api/tracker/event`. Leave `plan.unmatched` in the report — never guess a SKU.

## Inboxes

Search the Gmail account that receives your Vinted and eBay mail.
Use `includeSpamTrash: true`. Do not filter with `subject:` only so slightly different wording still appears; then classify with the helper so marketing is dropped.

## Searches (Gmail grammar)

Run each, follow `nextPageToken` for a second page if needed. Prefer a recent window for the daily run (e.g. `newer_than:14d`); a first wiring run may go back to the current inventory (mid-November 2026).

Listing (new):

- `from:ebay ("has been listed" OR "is live!" OR "Your item has been listed")`
- `from:vinted ("item uploaded" OR "you've listed" OR "you listed" OR "listing is live" OR "your item is now" OR "successfully uploaded" OR "item was published")`

Existing types:

- Ready to collect: `from:(vinted OR inpost) ("ready to collect" OR "ready for collection" OR "your order is ready at")`
- Collected (the seller picked up): `from:(vinted OR inpost) ("Parcels over" OR "in your hands" OR "Confirmation needed" OR "marked as delivered" OR "Leave feedback for the seller")`
- Shipped / in transit: `from:vinted ("on its way" OR "Parcel loading" OR "Estimated delivery")`
- Sold: `from:vinted ("You've sold an item" OR "This order is completed")`
- Posted by the seller: `from:(vinted OR inpost OR ebay) ("locker-ed up" OR "heading their way" OR "you sent" OR "you shipped" OR "dropped off" OR "It's been collected")`

Ignore: offer declined, new offer, favourite price drops, eBay “is listed by an experienced eBay seller”, “List again”, “saved sellers listed”, Steam Community Market, bank/promo mail.

## Subject lines the helper recognises

**Listed (eBay)** — real subjects from the seller’s inboxes:

- `{title}... has been listed` (2026 body: `the seller, your listing is live`, fuller title, `Item price: £…`, link `ebay.co.uk/itm/{id}`)
- `{title}... has been listed and is covered by Authenticity Guarantee`
- Older (2020): `✅ {title}... is live!` with body `Your item has been listed!` and `Item #: {id}`, `Price: £…`

**Listed (Vinted)** — phrases to match (none of this form were present when this was first wired; Vinted may not always email on upload):

- `item uploaded` / `you've listed` / `your item is now live|online|available|visible` / `listing is live`

**Also recognised:** Vinted/InPost ready-to-collect, “Parcels over & out”, “Confirmation needed”, “Order update … on its way”, “You’ve sold an item on Vinted”, InPost “locker-ed up” / “heading their way”.

## Matching

Match to tracker items by SKU if present, otherwise by title / brand / model / size / colour. A hit is applied only when **exactly one** open item matches. Ambiguous titles (several “Adidas Spezial” or “Nike Dunk”) go in the unmatched report. A `listed` event is only applied when the item is `to_list`, `collected`, or already `listed`, and matching prefers that pool so inbound buys of the same model are ignored. It must not move `sold` / `posted` / `completed` backwards. The sale listing URL is stored as `listed_url` / `listed_id` and must not overwrite the original purchase `url` / `listing_id`.

An untitled InPost “Parcels over & out” matches only when exactly one item is `ready_to_collect`; otherwise wait for the Vinted “Confirmation needed” / “Leave feedback” mail from the same minute.

## After applying

`GET /api/tracker/todo` and report: items marked listed (SKU, platform, price), unmatched listing emails, and the new **To list** count.


## Collection codes

For `ready_to_collect`, always pass the locker code when the email has one:

- Vinted “Order update for X”: body `Your order is ready at {locker}. Use code {code} to collect it.`
- InPost: `COLLECTION CODE {code}` (the InPost-forwarded mail often has no item title — match it to the Vinted “Order update” sent the same minute).

Payload fields: `code` (or `collect_code`), `location` (or `collect_location`), and `collect_by` when a deadline is given. A later `collected` event (InPost “Parcels over & out”, Vinted “Confirmation needed” / “Leave feedback for the seller”) **must** be used instead of leaving the item as ready, and it clears the code so it no longer shows on the shoe card.

The daily routine is silent: write these events to the tracker (or to `pending_events.jsonl` if the laptop is offline). Do not message the seller in chat about them.


## eBay listing emails (2026 format)

Current eBay seller confirmation looks like this:

- Subject: `{truncated title}... has been listed`
- Body: `the seller, your listing is live`, then the fuller title, then `Item price: £…`, then a `https://www.ebay.co.uk/itm/{id}` link.

The helper must use the body title (the subject is truncated), the `Item price:`, and the `/itm/` URL — not the first marketing link in the same email. After this is parsed, a `listed` event is matched only among items already in `to_list` / `collected` / `listed`, so a new inbound buy of the same model is not a candidate. If several listable items share a model, drop ones whose recorded colour does not share a distinctive colour from the listing title. An item whose size is still TBC may still uniquely match a listing that names a size. Do not guess a specific model (e.g. “New Balance 9060 UK 4.5”) onto two “New Balance trainers (model TBC)” rows — leave it unmatched.

Vinted still may not email on upload, and Facebook Marketplace has no listing confirmation emails. Those listings need a “Mark listed” tap in the app, or the seller saying e.g. `listed RT-0005 at £32`.

Only add a message id to `email_sync_state.json` `processedIds` after the event was applied on the laptop, or after it was written to `unmatched_emails.jsonl`. On 1 Dec 2026 three eBay “has been listed” emails were classified but not applied (truncated titles were ambiguous under the old matcher) and were marked processed without an unmatched record, so Listed never updated.

## Collected emails

Search also includes Vinted “Leave feedback for the seller” (body names the purchase). InPost “Parcels over & out” often has **no item title**. Pair it with the Vinted “Confirmation needed” / “Leave feedback” sent the same minute. If there is still no title and **exactly one** tracker item is `ready_to_collect`, that is the unique match; if two or more parcels are waiting, leave it unmatched rather than guessing. Royal Mail redelivery mail is not a collected event. Non-tracker parcels (e.g. ASOS InPost) stay in the unmatched report and must not be given a locker code in chat.

## Expected delivery dates

Vinted “on its way” mail uses `Estimated delivery is Dec 03 - Dec 07` (month name, day). `tracker.parse_uk_range` must accept that form, as well as `3–7 Dec` and the older note form `03-07/12`. Applying a shipped event with the Vinted wording used to store **12 Jul–3 Jul** (a `12-03/07`-style month/day swap), which then showed as overdue in Arriving soon. If Arriving dates look like the wrong month, re-parse the source email and overwrite `expected_from` / `expected_to`. Notes in the form `est. delivery 19–23/11` already parsed correctly.

The collected search should also pick up older “Confirmation needed” / “Leave feedback” mail that was never applied (items can sit in Arriving soon as overdue when they were actually collected weeks ago).
