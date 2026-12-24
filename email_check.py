#!/usr/bin/env python3
"""Classify the seller's shipping / listing emails and match them to tracker items.

Read-only with respect to Gmail: this helper never sends, replies, or archives.
It never prints PINs, cookies, webhooks, or tokens.

The daily routine (see docs/EMAIL_CHECK.md) searches Gmail,
feeds envelopes in, then POSTs unique matches to http://127.0.0.1:8765/api/tracker/event.
"""
from __future__ import annotations

import json
import re
from typing import Any

# Real subject / body patterns seen in the seller's inbox.
# Marketing and buyer-side mail must not be classified as listed.

_EBAY_FROM = re.compile(r"ebay\.(com|co\.uk)", re.I)
_VINTED_FROM = re.compile(r"vinted\.(com|co\.uk)|relay\.vinted|inpost", re.I)

# eBay seller confirmation (2024–26): "Ford Fiesta MK7... has been listed"
# optional "and is covered by Authenticity Guarantee"
_EBAY_HAS_BEEN_LISTED = re.compile(
    r"has been listed(?:\s+and is covered by authenticity guarantee)?\s*$",
    re.I,
)
# eBay older style (2020): "✅ NIKE AIR JORDAN 1 HI... is live!"
_EBAY_IS_LIVE = re.compile(r"is live!?", re.I)
# Buyer/marketing to ignore
_EBAY_NOT_SELLER = re.compile(
    r"is listed by an experienced|saved sellers listed|list again|"
    r"long time, no list|start listing|start selling|sell for free|"
    r"it.?s not the same without you",
    re.I,
)

_VINTED_LISTED = re.compile(
    r"item uploaded|you(?:'ve| have) listed|your item is now (?:live|online|available|visible)|"
    r"listing is live|successfully uploaded|item was published|your listing is live|"
    r"your item is live|uploaded your item",
    re.I,
)

_READY = re.compile(
    r"ready to collect|ready for collection|your order is ready at|awaiting collection",
    re.I,
)
_COLLECTED = re.compile(
    r"parcels over\s*&\s*out|now in your hands|confirmation needed|"
    r"marked as delivered|you (?:picked up|collected)|parcel collected|"
    r"leave feedback for the seller",
    re.I,
)
# InPost seller-side: buyer collected the seller's parcel — already posted, not inbound collected
_BUYER_COLLECTED = re.compile(
    r"it'?s been collected|ready for them to collect|picked up by your buyer|"
    r"locker-ed up|heading their way|thanks for dropping off|you sent|you(?:'ve)? shipped",
    re.I,
)
_SHIPPED_IN = re.compile(
    r"on its way|parcel loading|estimated delivery|we.ll deliver your vinted parcel",
    re.I,
)
_SOLD = re.compile(r"you(?:'ve| have) sold an item|your sale is complete|this order is completed", re.I)
_POSTED = re.compile(
    r"locker-ed up|thanks for dropping off|heading their way|"
    r"you sent|you(?:'ve)? shipped|shipped by you|dropped off",
    re.I,
)

_PRICE_RE = re.compile(r"(?:price|starting price)\s*:\s*£?\s*([0-9]+(?:\.[0-9]+)?)", re.I)
_GBP_RE = re.compile(r"£\s*([0-9]+(?:\.[0-9]{1,2})?)")
_EBAY_ITM = re.compile(r"(?:item\s*#\s*:?|itm/|itemid=)\s*(\d{10,})", re.I)
_VINTED_ITM = re.compile(r"/items/(\d+)")
_URL_RE = re.compile(r"https?://[^\s>]+", re.I)
_SIZE_RE = re.compile(r"\buk\s*([0-9]{1,2}(?:\.[05])?)\b|\bsize\s*([0-9]{1,2}(?:\.[05])?)\b", re.I)


def _text(*parts: Any) -> str:
    return " ".join(str(p or "") for p in parts)


def _from_addr(msg: dict[str, Any]) -> str:
    return str(msg.get("from") or msg.get("sender") or "")


def classify(msg: dict[str, Any]) -> str | None:
    """Return an event key, or None if this email is not a tracker event.

    Steam / marketing / offer-declined / favourite-price emails return None.
    """
    frm = _from_addr(msg)
    sub = str(msg.get("subject") or "")
    body = _text(msg.get("snippet"), msg.get("body"), msg.get("text"))
    blob = f"{sub}\n{body}"
    low_sub = sub.lower()

    if re.search(r"steampowered|community market", frm + sub, re.I):
        return None
    if re.search(r"offer was declined|new offer for|don’t miss out|don't miss out|favourited", sub, re.I):
        return None

    if _EBAY_FROM.search(frm):
        if _EBAY_NOT_SELLER.search(sub) or _EBAY_NOT_SELLER.search(body[:400]):
            # "has been listed" seller mail does not use those marketing phrases
            if not _EBAY_HAS_BEEN_LISTED.search(sub.strip()):
                return None
        if _EBAY_HAS_BEEN_LISTED.search(sub.strip()) or (
            _EBAY_IS_LIVE.search(sub) and re.search(r"your item has been listed", body, re.I)
        ):
            return "listed"
        if re.search(r"you(?:'ve| have) shipped|shipped by you|you sent the item", blob, re.I):
            return "posted"
        if re.search(r"you(?:'ve| have) sold|your item sold", blob, re.I) and "coupon" not in low_sub:
            return "sold"

    if _VINTED_FROM.search(frm) or re.search(r"inpost", frm, re.I):
        if re.search(r"it'?s been collected|picked up by your buyer|ready for them to collect", blob, re.I):
            return "posted"
        if _POSTED.search(blob) and re.search(r"drop(?:-|\s)?off|locker-ed up|heading their way|you sent|you shipped", blob, re.I):
            if not _READY.search(blob):
                return "posted"
        if _VINTED_LISTED.search(blob):
            return "listed"
        if _SOLD.search(blob):
            if re.search(r"this order is completed|your sale is complete|you(?:'ve| have) sold", blob, re.I):
                return "sold" if "sale is complete" not in body.lower() or "you've sold" in blob.lower() or "you’ve sold" in blob.lower() else "sold"
        if re.search(r"you(?:'ve| have) sold an item", blob, re.I):
            return "sold"
        # Collected vs ready: "Confirmation needed" / "over & out" is collected.
        if re.search(r"parcels over\s*&\s*out|now in your hands|confirmation needed|"
                     r"order has been marked as delivered|leave feedback for the seller", blob, re.I):
            # Inbound only (the buyer picked up), not a sale-complete mail
            if not re.search(r"your sale is complete|you(?:'ve| have) sold", blob, re.I):
                return "collected"
        if _READY.search(blob) and not re.search(r"ready for them to collect", blob, re.I):
            return "ready_to_collect"
        if re.search(r"your order is on its way|parcel loading|estimated delivery is", blob, re.I):
            return "shipped"

    if _VINTED_LISTED.search(sub) or _EBAY_HAS_BEEN_LISTED.search(sub.strip()):
        return "listed"
    return None


def _title_from_listed_subject(subject: str, event: str) -> str:
    sub = str(subject or "").strip()
    if event != "listed":
        return ""
    sub = re.sub(r"^[^A-Za-z0-9]+", "", sub)
    sub = re.sub(r"\s+has been listed(?:\s+and is covered by authenticity guarantee)?\s*$", "", sub, flags=re.I)
    sub = re.sub(r"\s+is live!.*$", "", sub, flags=re.I)
    sub = re.sub(r"\s*🛎️.*$", "", sub)
    # eBay truncates titles with "..."
    return sub.replace("…", "").rstrip(".").strip()


def _title_from_listed_body(body: str) -> str:
    """Full(er) title from 2026 eBay seller mail: the line just before 'Item price:'."""
    text = body or ""
    m = re.search(r"Item price:", text, re.I)
    if not m:
        return ""
    for line in reversed(re.split(r"[\r\n]+", text[:m.start()])):
        line = re.sub(r"https?://\S+", " ", line)
        line = re.sub(r"&\w+;|&#\d+;", " ", line)
        line = re.sub(r"\(\s*\)", " ", line)
        line = re.sub(r"\s+", " ", line).strip(" .-")
        if len(line) < 8:
            continue
        if re.search(r"view listing|listing is live|manage listings|buyer protection|selling tips|check our", line, re.I):
            continue
        if re.fullmatch(r"[\W_]+", line):
            continue
        return re.sub(r"\s*(?:\.{3}|…)\s*$", "", line).strip()
    return ""


def extract(msg: dict[str, Any], event: str | None = None) -> dict[str, Any]:
    """Pull title, price, urls, platform, location from a classified email."""
    event = event or classify(msg)
    sub = str(msg.get("subject") or "")
    body = _text(msg.get("snippet"), msg.get("body"), msg.get("text"))
    blob = f"{sub}\n{body}"
    frm = _from_addr(msg)
    out: dict[str, Any] = {
        "event": event,
        "subject": sub,
        "date": msg.get("date") or msg.get("ts") or "",
        "from": frm,
        "id": msg.get("id") or msg.get("messageId") or "",
        "title": "",
        "platform": "",
        "list_price": None,
        "listed_url": "",
        "listed_id": "",
        "location": "",
        "expected": "",
        "code": "",
        "collect_by": "",
    }
    if event == "listed":
        if _EBAY_FROM.search(frm) or _EBAY_HAS_BEEN_LISTED.search(sub):
            out["platform"] = "ebay"
        elif _VINTED_FROM.search(frm) or _VINTED_LISTED.search(blob):
            out["platform"] = "vinted"
        out["title"] = _title_from_listed_subject(sub, "listed")
        # Prefer body title if the subject was truncated (2026 eBay mail uses Item price:)
        body_title = _title_from_listed_body(body)
        m = re.search(r"Selling\s+(.+?)(?:\s+Starting Price|\s+Price:|\s+Item #)", body, re.I | re.S)
        candidates = [body_title]
        if m:
            candidates.append(re.sub(r"\s+", " ", m.group(1)).strip())
        for full in candidates:
            if full and len(full) > len(out["title"]):
                out["title"] = full
                break
        pm = (
            re.search(r"item price\s*:\s*£?\s*([0-9]+(?:\.[0-9]+)?)", blob, re.I)
            or _PRICE_RE.search(blob)
            or _GBP_RE.search(blob)
        )
        if pm:
            try:
                out["list_price"] = round(float(pm.group(1)), 2)
            except ValueError:
                pass
        # Prefer the /itm/ link, not the first marketing URL in the same email.
        itm = re.search(r"https?://(?:www\.)?ebay\.(?:co\.uk|com)/itm/(\d+)", body, re.I)
        if itm:
            out["listed_id"] = itm.group(1)
            out["listed_url"] = f"https://www.ebay.co.uk/itm/{itm.group(1)}"
        else:
            um = _URL_RE.search(body)
            if um and ("ebay." in um.group(0) or "vinted." in um.group(0)):
                out["listed_url"] = um.group(0).rstrip(").,>")
            im = _EBAY_ITM.search(blob) or _VINTED_ITM.search(blob)
            if im:
                out["listed_id"] = im.group(1)
                if out["platform"] == "ebay" and out["listed_id"] and not out["listed_url"]:
                    out["listed_url"] = f"https://www.ebay.co.uk/itm/{out['listed_id']}"
    elif event in {"ready_to_collect", "collected", "shipped", "sold", "posted", "delivered"}:
        # "Order update for X" / "X - Confirmation needed" / "You've sold … Item name:"
        m = re.search(r"Order update for\s+(.+)$", sub, re.I)
        if m:
            out["title"] = m.group(1).strip()
        m = re.search(r"^(.+?)\s+-\s+Confirmation needed", sub, re.I)
        if m:
            out["title"] = m.group(1).strip()
        m = re.search(r"purchase\s+(.+?)\.\s", body, re.I)
        if m and not out["title"]:
            out["title"] = m.group(1).strip()
        m = re.search(r"Item name:\s*(.+)", body, re.I)
        if m:
            out["title"] = m.group(1).strip()
        m = re.search(r"your sale of\s+(.+?)\s+was completed", body, re.I)
        if m:
            out["title"] = m.group(1).strip()
        m = re.search(r"(has bought|bought)\s+(.+?)\.", body, re.I)
        if m and not out["title"]:
            out["title"] = m.group(2).strip()
        loc = re.search(r"ready at\s+([^.\n]+)", body, re.I)
        if loc:
            out["location"] = re.sub(r"\s+", " ", loc.group(1)).strip(" .")
        m = re.search(r"Use code\s+(\d{4,8})\s+to collect", body, re.I)
        if not m:
            m = re.search(r"COLLECTION CODE\s+(\d{4,8})", blob, re.I)
        if m:
            out["code"] = m.group(1)

        exp = re.search(r"Estimated delivery is\s+([^\n]+?)(?:\s+for\s|\.|$)", body, re.I)
        if exp:
            out["expected"] = exp.group(1).strip()
        if _EBAY_FROM.search(frm):
            out["platform"] = "ebay"
        elif _VINTED_FROM.search(frm):
            out["platform"] = "vinted"
    return out


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", str(value or "").lower()).strip()


def _size_tokens(text: str) -> set[str]:
    out: set[str] = set()
    for m in _SIZE_RE.finditer(text or ""):
        tok = m.group(1) or m.group(2)
        if tok:
            out.add(tok.lstrip("0") or tok)
    return out


def _tokens(text: str) -> set[str]:
    stop = {"uk", "the", "and", "for", "with", "size", "tbc", "from", "pair"}
    return {t for t in _norm(text).split() if t and t not in stop and len(t) > 1}


_COLOUR_RE = re.compile(
    r"\b(pink|velvet|rose|gold|cream|burgundy|navy|purple|orange|volt|panda|"
    r"silver|green|blue|grey|gray|black|white|red|yellow|brown|beige|gum|"
    r"teal|mint|lilac|maroon|khaki)\b",
    re.I,
)
_GENERIC_COLOURS = {"black", "white", "grey", "gray"}


def _colours(text: str) -> set[str]:
    return {m.group(1).lower() for m in _COLOUR_RE.finditer(text or "")}


def _colour_compatible(title: str, item: dict[str, Any]) -> bool:
    """If the email names a distinctive colour, drop items whose recorded colour does not share it."""
    item_col = " ".join(str(item.get(k) or "") for k in ("colour", "color"))
    if not item_col.strip():
        return True
    specific = _colours(title) - _GENERIC_COLOURS
    if not specific:
        return True
    return bool(specific & _colours(item_col))


def _hay(it: dict[str, Any]) -> str:
    return _norm(" ".join(str(it.get(k) or "") for k in (
        "title", "model", "brand", "size", "colour", "color", "description", "listing_title",
    )))


def _match_among(extracted: dict[str, Any], open_items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the unique matching item from a candidate list, or None (never guess)."""
    title = _norm(extracted.get("title") or "")
    if not title:
        return None

    exact = [it for it in open_items
             if _norm(it.get("title")) == title or (_norm(it.get("model")) and _norm(it.get("model")) == title)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None

    # Substring only when both sides are non-empty and reasonably specific.
    contained = []
    raw_title = str(extracted.get("title") or "")
    for it in open_items:
        if not _colour_compatible(raw_title, it):
            continue
        ht = _hay(it)
        nt = _norm(it.get("title"))
        nm = _norm(it.get("model"))
        if (title and ht and title in ht) or (nt and nt in title) or (nm and nm in title):
            contained.append(it)
    sizes = _size_tokens(raw_title + " " + str(extracted.get("size") or ""))
    if sizes:
        sized = [it for it in contained if _size_tokens(_hay(it)) & sizes]
        if len(sized) == 1:
            return sized[0]
        if len(sized) > 1:
            return None
        # Size in the email with no recorded match: allow a unique item whose size is still TBC.
        unspec = [it for it in contained if not _size_tokens(_hay(it))]
        if len(unspec) == 1:
            return unspec[0]
        if contained and not unspec:
            return None
        if len(unspec) > 1:
            contained = unspec
    if len(contained) == 1:
        return contained[0]

    # Unique best token overlap, only if clearly ahead of the runner-up.
    q = _tokens(title)
    if len(q) < 2:
        return None
    scored: list[tuple[int, dict[str, Any]]] = []
    for it in open_items:
        if not _colour_compatible(raw_title, it):
            continue
        overlap = len(q & _tokens(_hay(it)))
        if overlap:
            scored.append((overlap, it))
    if not scored:
        return None
    scored.sort(key=lambda x: -x[0])
    best, item = scored[0][0], scored[0][1]
    second = scored[1][0] if len(scored) > 1 else 0
    if best >= 3 and best > second:
        return item
    return None


def match_item(extracted: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the unique matching tracker item, or None (never guess)."""
    open_items = [it for it in items if str(it.get("stage") or "") not in {"cancelled", "voided"}]
    sku = str(extracted.get("sku") or "").strip()
    if sku:
        hits = [it for it in open_items if str(it.get("sku") or "") == sku]
        return hits[0] if len(hits) == 1 else None

    title = _norm(extracted.get("title") or "")
    event = str(extracted.get("event") or "")
    # InPost "Parcels over & out" often has no item title. If exactly one
    # parcel is waiting at a locker, that is the unique match.
    if not title:
        if event == "collected":
            ready = [it for it in open_items if str(it.get("stage") or "") == "ready_to_collect"]
            return ready[0] if len(ready) == 1 else None
        return None

    # A listed event can only land on an item already in hand and not yet sold.
    # Prefer that pool so a new inbound buy of the same model is not a candidate.
    if event == "listed":
        listable = [it for it in open_items if str(it.get("stage") or "") in {"to_list", "collected", "listed"}]
        return _match_among(extracted, listable or open_items)

    return _match_among(extracted, open_items)


def plan(messages: list[dict[str, Any]], items: list[dict[str, Any]]) -> dict[str, Any]:
    """Build apply / unmatched lists. Does not call the API."""
    apply: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    ignored = 0
    seen_keys: set[str] = set()
    for msg in messages:
        event = classify(msg)
        if not event:
            ignored += 1
            continue
        ext = extract(msg, event)
        item = match_item(ext, items)
        rec = {
            "event": event,
            "subject": ext.get("subject"),
            "date": ext.get("date"),
            "title": ext.get("title"),
            "platform": ext.get("platform"),
            "list_price": ext.get("list_price"),
            "listed_url": ext.get("listed_url"),
            "listed_id": ext.get("listed_id"),
            "location": ext.get("location"),
            "expected": ext.get("expected"),
            "code": ext.get("code"),
            "collect_by": ext.get("collect_by"),
            "from": ext.get("from"),
        }
        if not item:
            rec["reason"] = "no unique tracker match"
            unmatched.append(rec)
            continue
        rec["sku"] = item.get("sku")
        rec["item_title"] = item.get("title")
        rec["item_stage"] = item.get("stage")
        if event == "listed" and str(item.get("stage") or "") in {"sold", "to_send", "posted", "completed"}:
            rec["reason"] = f"would move {item.get('stage')} backwards; not applied"
            unmatched.append(rec)
            continue
        if event == "listed" and str(item.get("stage") or "") not in {"to_list", "collected", "listed"}:
            rec["reason"] = f"item is {item.get('stage')}, not yet to_list"
            unmatched.append(rec)
            continue
        key = f"{event}:{item.get('sku')}:{ext.get('date') or ext.get('subject')}"
        if key in seen_keys:
            continue
        seen_keys.add(key)
        rec["payload"] = _payload(ext, str(item["sku"]))
        apply.append(rec)
    return {"apply": apply, "unmatched": unmatched, "ignored": ignored}


def _payload(ext: dict[str, Any], sku: str) -> dict[str, Any]:
    body: dict[str, Any] = {"event": ext.get("event"), "sku": sku, "who": "email"}
    if ext.get("date"):
        body["date"] = ext["date"]
    if ext.get("event") == "listed":
        if ext.get("platform"):
            body["platform"] = ext["platform"]
        if ext.get("list_price") is not None:
            body["list_price"] = ext["list_price"]
        if ext.get("listed_url"):
            body["listed_url"] = ext["listed_url"]
        if ext.get("listed_id"):
            body["listed_id"] = ext["listed_id"]
        if ext.get("date"):
            body["listed_ts"] = ext["date"]
    if ext.get("location"):
        body["location"] = ext["location"]
    if ext.get("code"):
        body["code"] = ext["code"]
    if ext.get("collect_by"):
        body["collect_by"] = ext["collect_by"]
    if ext.get("expected"):
        body["expected"] = ext["expected"]
    if ext.get("title"):
        body["title"] = ext["title"]
    return body


# Subject lines the checker recognises (for docs / the report).
RECOGNISED_SUBJECTS = {
    "listed": [
        "eBay: '{title}... has been listed'",
        "eBay: '{title}... has been listed and is covered by Authenticity Guarantee'",
        "eBay (older): '✅ {title}... is live!' (body: 'Your item has been listed!')",
        "Vinted: 'item uploaded' / 'your item is now live|online|available|visible' / 'listing is live' / 'you've listed' (phrases to match; none of this form were in the inbox when first wired up)",
    ],
    "ready_to_collect": [
        "Vinted: 'Order update for {title}' — body 'Your order is ready at {locker}. Use code {code} to collect it.'",
        "InPost via Vinted: 'Your parcel is ready to collect'",
    ],
    "collected": [
        "InPost via Vinted: 'Parcels over & out'",
        "Vinted: '{title} - Confirmation needed' (marked as delivered)",
        "Vinted: 'Leave feedback for the seller'",
    ],
    "shipped": [
        "Vinted: 'Order update for {title}' — body 'Your order is on its way! Estimated delivery is …'",
        "InPost via Vinted: 'Parcel loading...'",
    ],
    "sold": [
        "Vinted: 'You’ve sold an item on Vinted'",
        "Vinted: 'This order is completed' (your sale of …)",
    ],
    "posted": [
        "InPost: 'Your parcel is locker-ed up' / 'Your parcel is heading their way'",
        "Vinted/eBay: 'you sent' / 'you shipped' / drop-off confirmation",
    ],
}


if __name__ == "__main__":
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="Classify email JSON and match to tracker items.")
    ap.add_argument("--emails", required=True, help="JSON file: a list of {from,subject,snippet,body,date}")
    ap.add_argument("--items", required=True, help="JSON file: tracker items list or a {items:[...]} store")
    ap.add_argument("--out", help="Write the plan JSON here")
    args = ap.parse_args()
    emails = json.loads(Path_read := __import__("pathlib").Path(args.emails).read_text(encoding="utf-8"))
    store = json.loads(__import__("pathlib").Path(args.items).read_text(encoding="utf-8"))
    items = store.get("items") if isinstance(store, dict) else store
    result = plan(emails, items or [])
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        __import__("pathlib").Path(args.out).write_text(text, encoding="utf-8")
    sys.stdout.write(text + "\n")
