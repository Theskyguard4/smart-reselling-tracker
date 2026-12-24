"""Local inventory for the unified laptop app (finder + tracker).

One JSON store on the laptop. The Discord 'I bought these' button creates an
item (SKU RT-0001 upward). Never writes secrets. Does not buy or message sellers.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
STORE = DATA / "tracker.json"
PURCHASES = DATA / "purchases.jsonl"
LONDON = ZoneInfo("Europe/London")
SKU_RE = re.compile(r"^RT-(\d+)$", re.I)

STAGES = (
    "bought", "awaiting_dispatch", "in_transit", "ready_to_collect", "collected",
    "to_list", "listed", "sold", "to_send", "posted", "completed", "issue",
    "cancelled", "voided",
)
STAGE_LABELS = {
    "bought": "Bought",
    "awaiting_dispatch": "Awaiting dispatch",
    "in_transit": "Shipped",
    "ready_to_collect": "Ready to collect",
    "collected": "Arrived",
    "to_list": "To list",
    "listed": "Listed",
    "sold": "Sold",
    "to_send": "To post",
    "posted": "Posted",
    "completed": "Completed",
    "issue": "Issues",
    "cancelled": "Cancelled",
    "voided": "Cancelled",
}
CANCELLED_STAGES = {"cancelled", "voided"}
INBOUND_STAGES = {"bought", "awaiting_dispatch", "in_transit"}
TODO_PRICE_DROP_DAYS = 14
TODO_CHASE_DAYS = 3
UPDATABLE = (
    "title", "model", "size", "condition", "colour", "brand", "category", "url",
    "photo", "paid_all_in", "price", "expected_profit", "list_price", "min_accept",
    "sold_price", "net_profit", "stage", "shelf", "notes", "source",
    "description", "listing_title", "next_action", "buy_date", "sold_date",
    "sheet_status", "sourcing_costs",
    "shipped_ts", "expected_from", "expected_to", "delivered_ts",
    "ready_ts", "collected_ts", "pickup_location", "price_dropped_ts",
    "collect_code", "collect_location", "collect_by",
    "listed_ts", "listed_url", "listed_id", "list_platform",
    "style_code",
)


def _now_iso() -> str:
    return datetime.now(LONDON).isoformat(timespec="seconds")


def _atomic_write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _empty() -> dict[str, Any]:
    return {"version": 1, "next_sku": 1, "items": []}


def load() -> dict[str, Any]:
    try:
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if not isinstance(d, dict) or not isinstance(d.get("items"), list):
            return _empty()
        d.setdefault("next_sku", 1)
        return d
    except (OSError, ValueError):
        return _empty()


def save(store: dict[str, Any]) -> None:
    _atomic_write(STORE, store)


def _next_sku(store: dict[str, Any]) -> str:
    n = int(store.get("next_sku") or 1)
    used = set()
    for it in store.get("items") or []:
        m = SKU_RE.match(str(it.get("sku") or ""))
        if m:
            used.add(int(m.group(1)))
            n = max(n, int(m.group(1)) + 1)
    while n in used:
        n += 1
    store["next_sku"] = n + 1
    return f"RT-{n:04d}"


def get(sku: str) -> dict[str, Any] | None:
    sku = str(sku or "").strip()
    for it in load().get("items") or []:
        if str(it.get("sku")) == sku:
            return dict(it)
    return None


def find_by_listing(listing_id: str) -> dict[str, Any] | None:
    lid = str(listing_id or "").strip()
    if not lid:
        return None
    for it in load().get("items") or []:
        if str(it.get("listing_id") or "") == lid and it.get("stage") != "voided":
            return dict(it)
    return None


def _money(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def add_from_purchase(info: dict[str, Any], who: str = "") -> str:
    """Create a tracker item from a finder bought event. Returns the SKU.

    If this listing is already on the tracker (and not voided), that SKU is
    returned and the row is not duplicated.
    """
    info = info or {}
    lid = str(info.get("item_id") or info.get("listing_id") or "").strip()
    existing = find_by_listing(lid) if lid else None
    if existing:
        return str(existing["sku"])
    store = load()
    sku = _next_sku(store)
    url = str(info.get("url") or "")
    if not url and lid.isdigit():
        url = f"https://www.vinted.co.uk/items/{lid}"
    item = {
        "sku": sku,
        "listing_id": lid,
        "title": str(info.get("title") or info.get("model") or "Vinted buy").strip() or "Vinted buy",
        "model": str(info.get("model") or ""),
        "size": str(info.get("size") or ""),
        "condition": str(info.get("condition") or ""),
        "colour": str(info.get("colour") or ""),
        "brand": str(info.get("brand") or ""),
        "category": str(info.get("category") or "shoes"),
        "url": url,
        "photo": str(info.get("photo") or ""),
        "paid_all_in": _money(info.get("paid_all_in") if info.get("paid_all_in") not in (None, "") else info.get("price")),
        "price": _money(info.get("price")),
        "expected_profit": _money(info.get("expected_profit")),
        "list_price": _money(info.get("list_price")),
        "min_accept": _money(info.get("min_accept")),
        "sold_price": None,
        "stage": "awaiting_dispatch",
        "shelf": "",
        "notes": "",
        "source": str(info.get("source") or "vinted"),
        "bought_ts": info.get("bought_ts") or _now_iso(),
        "listed_ts": None,
        "sold_ts": None,
        "updated_ts": _now_iso(),
        "who": str(who or info.get("who") or ""),
    }
    store["items"].append(item)
    save(store)
    return sku


def void_listing(listing_id: str, who: str = "") -> str | None:
    """Mark the item for this listing voided (undo bought). Returns SKU or None."""
    lid = str(listing_id or "").strip()
    if not lid:
        return None
    store = load()
    found = None
    for it in store.get("items") or []:
        if str(it.get("listing_id") or "") == lid and it.get("stage") != "voided":
            it["stage"] = "voided"
            it["updated_ts"] = _now_iso()
            if who:
                it["notes"] = ((it.get("notes") or "") + f"\nVoided by {who}").strip()
            found = str(it.get("sku"))
            break
    if found:
        save(store)
    return found


def upsert(fields: dict[str, Any], sku: str | None = None) -> dict[str, Any]:
    store = load()
    item = None
    if sku:
        for it in store.get("items") or []:
            if str(it.get("sku")) == str(sku):
                item = it
                break
        if item is None:
            raise KeyError(f"unknown sku {sku}")
    else:
        lid = str(fields.get("listing_id") or "").strip()
        if lid:
            existing = find_by_listing(lid)
            if existing:
                return upsert(fields, existing["sku"])
        sku = _next_sku(store)
        item = {
            "sku": sku, "listing_id": lid, "title": "New item", "model": "", "size": "",
            "condition": "", "colour": "", "brand": "", "category": "shoes", "url": "",
            "photo": "", "paid_all_in": None, "price": None, "expected_profit": None,
            "list_price": None, "min_accept": None, "sold_price": None, "stage": "in_transit",
            "shelf": "", "notes": "", "source": "manual", "bought_ts": _now_iso(),
            "listed_ts": None, "sold_ts": None, "updated_ts": _now_iso(), "who": "",
        }
        store["items"].append(item)
    for k in UPDATABLE:
        if k not in fields:
            continue
        v = fields[k]
        if k in {"paid_all_in", "price", "expected_profit", "list_price", "min_accept", "sold_price", "net_profit", "sourcing_costs"}:
            item[k] = _money(v)
        elif k == "stage":
            st = str(v or "").strip().lower().replace(" ", "_")
            aliases = STAGE_ALIASES
            st = aliases.get(str(v or "").strip().lower(), st)
            if st not in STAGES:
                continue
            item[k] = st
            _touch_stage_timestamps(item, st)
        else:
            item[k] = v if v is not None else ""
    if fields.get("listing_id"):
        item["listing_id"] = str(fields["listing_id"]).strip()
    item["updated_ts"] = _now_iso()
    save(store)
    return dict(item)


def items(include_voided: bool = False) -> list[dict[str, Any]]:
    rows = [dict(it) for it in load().get("items") or [] if isinstance(it, dict)]
    if not include_voided:
        rows = [it for it in rows if not is_cancelled(it.get("stage"))]
    def _sku_n(r):
        m = SKU_RE.match(str(r.get("sku") or ""))
        return int(m.group(1)) if m else 0
    rows.sort(key=lambda r: (_sku_n(r), str(r.get("updated_ts") or r.get("bought_ts") or "")), reverse=True)
    return rows


def stats() -> dict[str, Any]:
    rows = items(include_voided=False)
    now = datetime.now(LONDON)
    week = now - timedelta(days=7)

    def _parse(ts: str | None) -> datetime | None:
        if not ts:
            return None
        try:
            dt = datetime.fromisoformat(str(ts))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=LONDON)
            return dt.astimezone(LONDON)
        except Exception:
            return None

    def _sum(key: str, subset: list[dict[str, Any]]) -> float:
        return round(sum(_money(r.get(key)) or 0 for r in subset), 2)

    by_stage: dict[str, int] = {s: 0 for s in STAGES if s not in CANCELLED_STAGES}
    for r in rows:
        st = str(r.get("stage") or "in_transit")
        if st in by_stage:
            by_stage[st] += 1
    bought_week = [r for r in rows if (lambda d: d and d >= week)(_parse(r.get("bought_ts")))]
    sold_week = [r for r in rows if r.get("stage") == "sold" and (lambda d: d and d >= week)(_parse(r.get("sold_ts")))]
    active = [r for r in rows if r.get("stage") not in {"sold", "posted", "completed"} | CANCELLED_STAGES]
    return {
        "counts": by_stage,
        "total_open": len(active),
        "open_cost": _sum("paid_all_in", active),
        "open_expected_profit": _sum("expected_profit", [r for r in active if r.get("stage") != "issue"]),
        "week_buys": len(bought_week),
        "week_spend": _sum("paid_all_in", bought_week),
        "week_expected_profit": _sum("expected_profit", bought_week),
        "week_sales": len(sold_week),
        "week_sold_total": _sum("sold_price", sold_week),
        "as_of": _now_iso(),
    }


def seed_from_purchases() -> int:
    """On first run, import existing finder bought events. Idempotent."""
    if not PURCHASES.exists():
        return 0
    # Only seed if the store is empty (don't fight later edits).
    store = load()
    if store.get("items"):
        return 0
    added = 0
    active: dict[str, dict[str, Any]] = {}
    try:
        lines = PURCHASES.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        lid = str(rec.get("item_id") or "")
        ev = str(rec.get("event") or "").lower()
        if ev == "bought" and lid:
            active[lid] = rec
        elif ev == "unbought" and lid:
            active.pop(lid, None)
    for rec in active.values():
        add_from_purchase(rec, who=str(rec.get("who") or ""))
        added += 1
    return added


def listing_skus(listing_ids: list[str]) -> dict[str, str]:
    want = {str(x) for x in listing_ids if x}
    out: dict[str, str] = {}
    for it in items(include_voided=False):
        lid = str(it.get("listing_id") or "")
        if lid in want:
            out[lid] = str(it.get("sku"))
    return out


def stage_from_sheet(status: str = "", location: str = "") -> str:
    """Map Inventory tab Status (col I) and Location / stage (col X) to a tracker stage."""
    st = str(status or "").strip().lower()
    loc = str(location or "").strip().lower()
    aliases = {
        "in transit": "in_transit", "to list": "to_list", "to send": "to_send",
        "listed": "listed", "sold": "sold", "issue": "issue", "issues": "issue",
        "cancelled": "voided", "cancelled/refunded": "voided", "refunded": "voided",
        "voided": "voided",
    }
    if st in {"cancelled", "cancelled/refunded", "refunded"} or loc in {"cancelled", "cancelled/refunded", "refunded"}:
        return "voided"
    if st == "sold" or loc == "sold":
        return "sold"
    if st in {"listed", "active"} or loc == "listed":
        return "listed"
    if loc in aliases:
        return aliases[loc]
    if st in aliases:
        return aliases[st]
    return "in_transit"


def _listing_id_from(text: str) -> tuple[str, str]:
    url = ""
    lid = ""
    m = re.search(r"https://www\.vinted\.co\.uk/items/(\d+)", str(text or ""), re.I)
    if m:
        url = m.group(0)
        lid = m.group(1)
    return lid, url


def import_sheet_rows(
    rows: list[dict[str, Any]],
    existing: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Replace/upsert Inventory tab rows by SKU and keep unmatched local buys.

    Sheet rows are the source of truth for RT-0001…N. Local items that share a
    listing id or URL with a sheet row are merged into that SKU (not duplicated).
    Local items that are not on the sheet keep their data and get the next free SKU
    if their current SKU collides with a sheet row.
    """
    existing = list(existing if existing is not None else items(include_voided=True))
    imported: list[dict[str, Any]] = []
    used_listings: set[str] = set()
    max_n = 0
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        sku = str(raw.get("sku") or "").strip().upper()
        m = SKU_RE.match(sku)
        if not m:
            continue
        max_n = max(max_n, int(m.group(1)))
        lid = str(raw.get("listing_id") or "").strip()
        url = str(raw.get("url") or "")
        if not lid or not url:
            e_lid, e_url = _listing_id_from(
                " ".join(str(raw.get(k) or "") for k in ("url", "description", "notes"))
            )
            lid = lid or e_lid
            url = url or e_url
        item = {
            "sku": sku,
            "listing_id": lid,
            "title": str(raw.get("title") or raw.get("model") or sku).strip() or sku,
            "model": str(raw.get("model") or ""),
            "size": str(raw.get("size") or ""),
            "condition": str(raw.get("condition") or ""),
            "colour": str(raw.get("colour") or raw.get("color") or ""),
            "brand": str(raw.get("brand") or ""),
            "category": str(raw.get("category") or "shoes"),
            "url": url,
            "photo": str(raw.get("photo") or ""),
            "paid_all_in": _money(raw.get("paid_all_in") if raw.get("paid_all_in") not in (None, "") else raw.get("price")),
            "price": _money(raw.get("price")),
            "sourcing_costs": _money(raw.get("sourcing_costs")) or 0,
            "expected_profit": _money(raw.get("expected_profit")),
            "list_price": _money(raw.get("list_price")),
            "min_accept": _money(raw.get("min_accept")),
            "sold_price": _money(raw.get("sold_price")),
            "net_profit": _money(raw.get("net_profit")),
            "sold_date": raw.get("sold_date") or None,
            "sheet_status": str(raw.get("sheet_status") or raw.get("status") or ""),
            "stage": raw.get("stage") or stage_from_sheet(str(raw.get("sheet_status") or raw.get("status") or ""), str(raw.get("location") or raw.get("shelf") or "")),
            "shelf": str(raw.get("shelf") or ""),
            "notes": str(raw.get("notes") or ""),
            "description": str(raw.get("description") or ""),
            "listing_title": str(raw.get("listing_title") or ""),
            "next_action": str(raw.get("next_action") or ""),
            "source": str(raw.get("source") or "sheet"),
            "buy_date": raw.get("buy_date") or None,
            "bought_ts": raw.get("bought_ts") or _now_iso(),
            "listed_ts": raw.get("listed_ts"),
            "sold_ts": raw.get("sold_ts"),
            "updated_ts": _now_iso(),
            "who": str(raw.get("who") or ""),
        }
        if lid:
            used_listings.add(lid)
        imported.append(item)

    sheet_skus = {it["sku"] for it in imported}

    def _match_existing(ex: dict[str, Any]) -> dict[str, Any] | None:
        elid = str(ex.get("listing_id") or "").strip()
        eurl = str(ex.get("url") or "")
        if elid:
            for it in imported:
                if it.get("listing_id") == elid:
                    return it
        if eurl:
            for it in imported:
                if it.get("url") and it.get("url") == eurl:
                    return it
        return None

    leftovers: list[dict[str, Any]] = []
    for ex in existing:
        hit = _match_existing(ex)
        if hit:
            # Keep finder listing id/url/photo when the sheet row is missing them.
            for k in ("listing_id", "url", "photo", "who"):
                if ex.get(k) and not hit.get(k):
                    hit[k] = ex[k]
            if hit.get("listing_id"):
                used_listings.add(str(hit["listing_id"]))
            continue
        leftovers.append(dict(ex))

    n = max_n
    for ex in leftovers:
        m = SKU_RE.match(str(ex.get("sku") or ""))
        sku = str(ex.get("sku") or "")
        if sku in sheet_skus or (m and int(m.group(1)) <= max_n):
            n += 1
            sku = f"RT-{n:04d}"
            ex["sku"] = sku
        else:
            if m:
                n = max(n, int(m.group(1)))
        lid = str(ex.get("listing_id") or "").strip()
        if lid and lid in used_listings:
            continue
        if lid:
            used_listings.add(lid)
        ex["updated_ts"] = _now_iso()
        imported.append(ex)
        sheet_skus.add(sku)

    store = load()
    store["items"] = imported
    store["next_sku"] = n + 1
    save(store)
    open_ = [it for it in imported if it.get("stage") != "voided"]
    voided = [it for it in imported if it.get("stage") == "voided"]
    return {
        "ok": True,
        "imported": len(rows),
        "total": len(imported),
        "open": len(open_),
        "voided": len(voided),
        "extra_kept": len(imported) - len(rows),
        "next_sku": store["next_sku"],
    }


STAGE_ALIASES = {
    "in transit": "in_transit", "shipped": "in_transit", "shipped/in transit": "in_transit",
    "to list": "to_list", "to send": "to_send", "to post": "to_send",
    "issues": "issue", "cancelled": "cancelled", "cancelled/refunded": "cancelled",
    "refunded": "cancelled", "voided": "voided",
    "bought": "bought", "awaiting dispatch": "awaiting_dispatch", "not sent": "awaiting_dispatch",
    "ready to collect": "ready_to_collect", "ready for collection": "ready_to_collect",
    "collected": "collected", "arrived": "collected", "collected/arrived": "collected",
    "listed": "listed", "sold": "sold", "posted": "posted", "completed": "completed",
}


def is_cancelled(stage: Any) -> bool:
    return str(stage or "") in CANCELLED_STAGES


def normalize_stage(value: Any) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    key = raw.lower().replace("_", " ")
    st = STAGE_ALIASES.get(key, raw.lower().replace(" ", "_"))
    if st not in STAGES:
        return None
    return st


def _touch_stage_timestamps(item: dict[str, Any], st: str) -> None:
    now = _now_iso()
    if st == "listed" and not item.get("listed_ts"):
        item["listed_ts"] = now
    if st in {"to_send", "sold"} and not item.get("sold_ts"):
        item["sold_ts"] = now
    if st == "in_transit" and not item.get("shipped_ts"):
        item["shipped_ts"] = now
    if st == "ready_to_collect" and not item.get("ready_ts"):
        item["ready_ts"] = now
    if st in {"collected", "to_list"} and not item.get("collected_ts") and not item.get("delivered_ts"):
        item["collected_ts"] = now
    if st == "posted" and not item.get("posted_ts"):
        item["posted_ts"] = now


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip()
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            dt = parse_uk_date(s)
            if dt is None:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LONDON)
    return dt.astimezone(LONDON)


def parse_uk_date(text: str, default_year: int | None = None) -> datetime | None:
    """Parse a UK date like 18/11 or 02/12/2026. Year defaults to the current London year."""
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", str(text or ""))
    if not m:
        return None
    year = default_year or datetime.now(LONDON).year
    if m.group(3):
        year = int(m.group(3))
        if year < 100:
            year += 2000
    try:
        return datetime(year, int(m.group(2)), int(m.group(1)), tzinfo=LONDON)
    except ValueError:
        return None


_MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH_NAME_RE = (
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
)


def _month_num(name: str | None) -> int | None:
    if not name:
        return None
    return _MONTH_NAMES.get(name.strip().lower().rstrip("."))


def parse_uk_range(text: str, default_year: int | None = None) -> tuple[datetime | None, datetime | None]:
    """Parse '18–20/11', '02–04/12', '18/11–20/11', 'Dec 03 - Dec 07', or '3–7 Dec'."""
    raw = str(text or "")
    year = default_year or datetime.now(LONDON).year

    def _build(y: int, sm: int, sd: int, em: int, ed: int):
        try:
            return (
                datetime(y, sm, sd, tzinfo=LONDON),
                datetime(y, em, ed, tzinfo=LONDON),
            )
        except ValueError:
            return None, None

    # Vinted order mail: "Dec 03 - Dec 07", "Nov 19 - Nov 23", "Dec 03-07".
    # Avoid a [to] character class; it also matches letters inside Oct/Nov.
    m = re.search(
        r"\b(" + _MONTH_NAME_RE + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
        r"\s*(?:[–−-]|\bto\b)\s*"
        r"(?:(" + _MONTH_NAME_RE + r")\.?\s+)?(\d{1,2})(?:st|nd|rd|th)?\b",
        raw, re.I,
    )
    if m:
        sm = _month_num(m.group(1))
        em = _month_num(m.group(3) or m.group(1))
        if sm and em:
            a, b = _build(year, sm, int(m.group(2)), em, int(m.group(4)))
            if a:
                return a, b

    # "3–7 Dec" / "03-07 December"
    m = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s*(?:[–−-]|\bto\b)\s*(\d{1,2})(?:st|nd|rd|th)?\s+("
        + _MONTH_NAME_RE + r")\.?\b",
        raw, re.I,
    )
    if m:
        mon = _month_num(m.group(3))
        if mon:
            a, b = _build(year, mon, int(m.group(1)), mon, int(m.group(2)))
            if a:
                return a, b

    m = re.search(
        r"\b(\d{1,2})(?:/(\d{1,2}))?\s*[–\-to]+\s*(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b",
        raw, re.I,
    )
    if not m:
        return None, None
    if m.group(5):
        year = int(m.group(5))
        if year < 100:
            year += 2000
    end_d, end_m = int(m.group(3)), int(m.group(4))
    start_d = int(m.group(1))
    start_m = int(m.group(2) or end_m)
    return _build(year, start_m, start_d, end_m, end_d)



def fmt_day(dt: datetime | None) -> str:
    if not dt:
        return ""
    return dt.strftime("%-d %b") if dt.day != 0 else dt.strftime("%d %b")


# Linux uses %-d; Windows %#d. Fall back if needed.
def _fmt_day(dt: datetime | None) -> str:
    if not dt:
        return ""
    try:
        return dt.strftime("%-d %b")
    except ValueError:
        return dt.strftime("%d %b").lstrip("0")


_SHIPPED_RE = re.compile(r"\bshipped\s+(\d{1,2}/\d{1,2}(?:/\d{2,4})?)", re.I)
_DELIVERED_RE = re.compile(r"\bdelivered\s+(\d{1,2}/\d{1,2}(?:/\d{2,4})?)", re.I)
_EST_RE = re.compile(r"\b(?:est\.?\s*delivery|expected(?:\s*delivery)?|delivery expected|estimated delivery(?:\s+is)?)\s*:?\s*(.+?)(?=\s*\||$)", re.I)
_NOT_SENT_RE = re.compile(r"\bnot yet (?:sent|shipped)\b", re.I)
_READY_RE = re.compile(r"\bready (?:to collect|for collection)\b", re.I)
_ON_WAY_RE = re.compile(r"\border sent and on its way\b", re.I)
_LOC_RE = re.compile(
    r"(?:ready (?:to collect|for collection)\s+(?:at|from)\s+|"
    r"(?:inpost\s+)?(?:locker|pickup point|parcelshop|parcel shop|collection point)\s*(?:at|:|-)?\s*)"
    r"([^|\n.,;]{3,60})",
    re.I,
)


def parse_shipping_notes(*parts: Any) -> dict[str, Any]:
    """Read shipped / expected / delivered / locker cues from sheet notes or emails."""
    text = " | ".join(str(p or "") for p in parts)
    out: dict[str, Any] = {
        "shipped_ts": None, "expected_from": None, "expected_to": None,
        "delivered_ts": None, "ready": False, "not_sent": False, "on_the_way": False,
        "pickup_location": "",
    }
    if not text.strip():
        return out
    sm = _SHIPPED_RE.search(text)
    if sm:
        dt = parse_uk_date(sm.group(1))
        if dt:
            out["shipped_ts"] = dt.isoformat(timespec="seconds")
    dm = _DELIVERED_RE.search(text)
    if dm:
        dt = parse_uk_date(dm.group(1))
        if dt:
            out["delivered_ts"] = dt.isoformat(timespec="seconds")
    em = _EST_RE.search(text)
    if em:
        a, b = parse_uk_range(em.group(1))
        if not a:
            a = parse_uk_date(em.group(1))
            b = a
        if a:
            out["expected_from"] = a.isoformat(timespec="seconds")
        if b:
            out["expected_to"] = b.isoformat(timespec="seconds")
    out["ready"] = bool(_READY_RE.search(text))
    out["not_sent"] = bool(_NOT_SENT_RE.search(text))
    out["on_the_way"] = bool(_ON_WAY_RE.search(text))
    lm = _LOC_RE.search(text)
    if lm:
        out["pickup_location"] = re.sub(r"\s+", " ", lm.group(1)).strip(" -")
    return out


def inferred_stage(item: dict[str, Any], parsed: dict[str, Any] | None = None) -> str:
    """Best stage from notes when the item is still in the inbound purchase pipeline."""
    st = str(item.get("stage") or "awaiting_dispatch")
    if is_cancelled(st) or st in {"listed", "sold", "to_send", "posted", "completed", "issue"}:
        return "cancelled" if is_cancelled(st) else st
    parsed = parsed if parsed is not None else parse_shipping_notes(
        item.get("notes"), item.get("description"), item.get("sheet_status"),
    )
    if parsed.get("ready") and not parsed.get("delivered_ts"):
        return "ready_to_collect"
    if parsed.get("delivered_ts"):
        return "to_list"
    if parsed.get("shipped_ts") or parsed.get("on_the_way"):
        return "in_transit"
    if parsed.get("not_sent") or st in {"bought", "awaiting_dispatch", "in_transit", ""}:
        # 'not yet shipped' later followed by 'Shipped DD/MM' is already handled above.
        if not parsed.get("shipped_ts") and not parsed.get("delivered_ts"):
            return "awaiting_dispatch"
    return st if st in STAGES else "awaiting_dispatch"


def _days_since(value: Any, now: datetime | None = None) -> int | None:
    dt = _parse_dt(value)
    if not dt:
        return None
    now = now or datetime.now(LONDON)
    return max(0, (now.date() - dt.astimezone(LONDON).date()).days)


def _item_bought_ts(item: dict[str, Any]) -> str | None:
    return item.get("bought_ts") or item.get("buy_date") or None


def refresh_from_notes(persist: bool = True) -> int:
    """Fill shipping dates from notes and move inbound items to the inferred stage."""
    store = load()
    changed = 0
    for it in store.get("items") or []:
        if not isinstance(it, dict) or is_cancelled(it.get("stage")):
            continue
        parsed = parse_shipping_notes(it.get("notes"), it.get("description"), it.get("sheet_status"))
        before = {k: it.get(k) for k in ("stage", "shipped_ts", "expected_from", "expected_to",
                                         "delivered_ts", "pickup_location")}
        for k in ("shipped_ts", "expected_from", "expected_to", "delivered_ts"):
            if parsed.get(k) and not it.get(k):
                it[k] = parsed[k]
        if parsed.get("pickup_location") and not it.get("pickup_location"):
            it["pickup_location"] = parsed["pickup_location"]
        if str(it.get("stage") or "") in INBOUND_STAGES or not it.get("stage"):
            new_st = inferred_stage(it, parsed)
            cur = str(it.get("stage") or "")
            # Never undo an email/API update: if the current stage is backed by an
            # event (timestamp or who=email), notes may only move it forward.
            evidenced = (str(it.get("who") or "") == "email"
                         or (cur == "in_transit" and it.get("shipped_ts")))
            if (evidenced and cur in STAGES and new_st in STAGES
                    and STAGES.index(new_st) <= STAGES.index(cur)):
                new_st = cur
            if new_st and new_st != it.get("stage"):
                it["stage"] = new_st
                _touch_stage_timestamps(it, new_st)
                # Prefer the date from the notes over "now".
                if new_st == "in_transit" and parsed.get("shipped_ts"):
                    it["shipped_ts"] = parsed["shipped_ts"]
                if new_st == "to_list" and parsed.get("delivered_ts"):
                    it["delivered_ts"] = parsed["delivered_ts"]
                    it["collected_ts"] = parsed["delivered_ts"]
                if new_st == "ready_to_collect" and not it.get("ready_ts"):
                    it["ready_ts"] = parsed.get("delivered_ts") or _now_iso()
        after = {k: it.get(k) for k in before}
        if after != before:
            it["updated_ts"] = _now_iso()
            changed += 1
    if persist and changed:
        save(store)
    return changed


def _todo_item(it: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    row = {
        "sku": it.get("sku"),
        "title": it.get("title") or it.get("model") or it.get("sku"),
        "model": it.get("model") or "",
        "size": it.get("size") or "",
        "photo": it.get("photo") or "",
        "listing_id": it.get("listing_id") or "",
        "stage": it.get("stage"),
        "stage_label": STAGE_LABELS.get(str(it.get("stage") or ""), str(it.get("stage") or "")),
        "paid_all_in": it.get("paid_all_in"),
        "list_price": it.get("list_price"),
        "url": it.get("url") or "",
        "pickup_location": it.get("pickup_location") or "",
    }
    if extra:
        row.update(extra)
    return row


def _advance_spec(kind: str, item: dict[str, Any] | None = None) -> dict[str, str]:
    specs = {
        "awaiting_dispatch": {"action": "shipped", "label": "Mark shipped"},
        "in_transit": {"action": "collected", "label": "Mark collected"},
        "ready_to_collect": {"action": "collected", "label": "I've collected it"},
        "collected": {"action": "listed", "label": "Mark listed"},
        "to_list": {"action": "listed", "label": "Mark listed"},
        "sold": {"action": "posted", "label": "Mark posted"},
        "to_send": {"action": "posted", "label": "Mark posted"},
        "posted": {"action": "completed", "label": "Mark complete"},
        "price_drop": {"action": "price_dropped", "label": "Price dropped"},
    }
    return dict(specs.get(kind) or {})


def todos(refresh: bool = True) -> dict[str, Any]:
    """Grouped 'to do' lists for the Tracker tab and the email routine."""
    if refresh:
        try:
            refresh_from_notes(persist=True)
        except Exception:
            pass
    now = datetime.now(LONDON)
    rows = items(include_voided=False)

    ready, not_sent, arriving, to_list, to_post, price_drop = [], [], [], [], [], []

    for it in rows:
        st = str(it.get("stage") or "")
        if st == "ready_to_collect":
            wait = _days_since(it.get("ready_ts") or it.get("delivered_ts") or _item_bought_ts(it), now)
            ready.append(_todo_item(it, {
                "wait_days": wait,
                "pickup_location": it.get("collect_location") or it.get("pickup_location") or "Location unknown",
                "collect_code": it.get("collect_code") or "",
                "collect_location": it.get("collect_location") or it.get("pickup_location") or "",
                "collect_by": it.get("collect_by") or "",
                "advance": _advance_spec("ready_to_collect"),
            }))
        elif st in {"bought", "awaiting_dispatch"}:
            wait = _days_since(_item_bought_ts(it), now)
            not_sent.append(_todo_item(it, {
                "wait_days": wait,
                "flag": bool(wait is not None and wait > TODO_CHASE_DAYS),
                "advance": _advance_spec("awaiting_dispatch"),
            }))
        elif st == "in_transit":
            exp_from = _parse_dt(it.get("expected_from"))
            exp_to = _parse_dt(it.get("expected_to")) or exp_from
            overdue = bool(exp_to and exp_to.date() < now.date())
            if exp_from or exp_to:
                if exp_from and exp_to and exp_from.date() != exp_to.date():
                    expected = f"{_fmt_day(exp_from)}–{_fmt_day(exp_to)}"
                else:
                    expected = _fmt_day(exp_to or exp_from)
            else:
                expected = ""
            arriving.append(_todo_item(it, {
                "expected": expected,
                "expected_from": it.get("expected_from"),
                "expected_to": it.get("expected_to"),
                "overdue": overdue,
                "shipped_ts": it.get("shipped_ts"),
                "advance": _advance_spec("in_transit"),
            }))
        elif st in {"to_list", "collected"}:
            wait = _days_since(it.get("collected_ts") or it.get("delivered_ts"), now)
            to_list.append(_todo_item(it, {
                "wait_days": wait,
                "advance": _advance_spec("to_list"),
            }))
        elif st in {"sold", "to_send"}:
            wait = _days_since(it.get("sold_ts") or it.get("sold_date"), now)
            to_post.append(_todo_item(it, {
                "wait_days": wait,
                "sold_price": it.get("sold_price"),
                "advance": _advance_spec("sold"),
            }))
        elif st == "listed":
            start = it.get("price_dropped_ts") or it.get("listed_ts") or it.get("listed_date")
            wait = _days_since(start, now)
            if wait is not None and wait > TODO_PRICE_DROP_DAYS:
                price_drop.append(_todo_item(it, {
                    "wait_days": wait,
                    "list_price": it.get("list_price"),
                    "advance": _advance_spec("price_drop"),
                }))

    def _by_wait(seq, key="wait_days", reverse=True):
        return sorted(seq, key=lambda r: (r.get(key) is None, -(r.get(key) or 0) if reverse else (r.get(key) or 0)))

    ready = _by_wait(ready)
    not_sent = _by_wait(not_sent)
    arriving.sort(key=lambda r: str(r.get("expected_to") or r.get("expected_from") or "9999"))
    to_list = _by_wait(to_list)
    to_post = _by_wait(to_post)
    price_drop = _by_wait(price_drop)

    # Group ready-to-collect by locker / pickup point; oldest wait first in each group.
    by_loc_map: dict[str, list[dict[str, Any]]] = {}
    for it in ready:
        loc = it.get("collect_location") or it.get("pickup_location") or "Location unknown"
        by_loc_map.setdefault(loc, []).append(it)
    by_location = []
    for loc, group in by_loc_map.items():
        group = _by_wait(group)
        waits = [g.get("wait_days") for g in group if g.get("wait_days") is not None]
        by_location.append({
            "location": loc,
            "count": len(group),
            "oldest_wait_days": max(waits) if waits else 0,
            "items": group,
        })
    by_location.sort(key=lambda g: (-(g["oldest_wait_days"] or 0), -g["count"], g["location"]))
    ready_waits = [i.get("wait_days") for i in ready if i.get("wait_days") is not None]

    return {
        "as_of": _now_iso(),
        "ready_to_collect": {
            "count": len(ready),
            "oldest_wait_days": max(ready_waits) if ready_waits else 0,
            "by_location": by_location,
            "items": ready,
        },
        "not_sent": {"count": len(not_sent), "chase_after_days": TODO_CHASE_DAYS, "items": not_sent},
        "arriving": {"count": len(arriving), "items": arriving},
        "to_list": {"count": len(to_list), "items": to_list},
        "to_post": {"count": len(to_post), "items": to_post},
        "price_drop": {"count": len(price_drop), "after_days": TODO_PRICE_DROP_DAYS, "items": price_drop},
    }


def advance(sku: str, action: str | None = None, who: str = "") -> dict[str, Any]:
    """One-tap status move. `action` defaults to the next step for the current stage."""
    store = load()
    item = None
    for it in store.get("items") or []:
        if str(it.get("sku")) == str(sku):
            item = it
            break
    if item is None:
        raise KeyError(f"unknown sku {sku}")
    st = str(item.get("stage") or "")
    act = (action or (_advance_spec(st).get("action") if st != "listed" else "") or "").strip().lower()
    if st == "listed" and not act:
        act = "price_dropped"
    now = _now_iso()
    if act in {"shipped", "in_transit"}:
        item["stage"] = "in_transit"
        item["shipped_ts"] = item.get("shipped_ts") or now
    elif act in {"ready_to_collect", "ready"}:
        item["stage"] = "ready_to_collect"
        item["ready_ts"] = item.get("ready_ts") or now
    elif act in {"collected", "delivered", "to_list", "arrived"}:
        item["stage"] = "to_list"
        item["collected_ts"] = item.get("collected_ts") or now
        if act == "delivered":
            item["delivered_ts"] = item.get("delivered_ts") or now
        _clear_collect_code(item)
    elif act == "listed":
        item["stage"] = "listed"
        item["listed_ts"] = item.get("listed_ts") or now
    elif act == "sold":
        item["stage"] = "sold"
        item["sold_ts"] = item.get("sold_ts") or now
    elif act in {"posted", "to_send"}:
        item["stage"] = "posted"
        item["posted_ts"] = item.get("posted_ts") or now
    elif act == "completed":
        item["stage"] = "completed"
    elif act in {"price_dropped", "price_drop"}:
        item["price_dropped_ts"] = now
    elif act in {"cancelled", "voided"}:
        item["stage"] = "cancelled"
    else:
        raise ValueError(f"unknown action {act or '(empty)'}")
    _touch_stage_timestamps(item, str(item.get("stage") or ""))
    if who:
        item["who"] = who
    item["updated_ts"] = now
    save(store)
    return dict(item)


def find_for_event(body: dict[str, Any]) -> dict[str, Any] | None:
    """Match an email-routine event to a tracker item (SKU, listing id, URL, then title)."""
    sku = str(body.get("sku") or "").strip()
    if sku:
        found = get(sku)
        if found:
            return found
    lid = str(body.get("listing_id") or body.get("item_id") or body.get("id") or "").strip()
    if not lid:
        url = str(body.get("url") or "")
        m = re.search(r"/items/(\d+)", url)
        lid = m.group(1) if m else ""
    if lid:
        found = find_by_listing(lid)
        if found:
            return found
        # also check voided
        for it in items(include_voided=True):
            if str(it.get("listing_id") or "") == lid:
                return it
    title = str(body.get("title") or "").strip().lower()
    if title:
        hits = [it for it in items(include_voided=False)
                if title == str(it.get("title") or "").strip().lower()
                or title in str(it.get("title") or "").strip().lower()
                or str(it.get("title") or "").strip().lower() in title]
        if len(hits) == 1:
            return hits[0]
    return None


def _set_collect_fields(item: dict[str, Any], *, code: str = "", location: str = "", collect_by: str = "") -> None:
    """Store locker collection details on an item that is ready to collect."""
    if code:
        item["collect_code"] = str(code).strip()[:24]
    if location:
        item["collect_location"] = location[:160]
        item["pickup_location"] = item.get("pickup_location") or location[:160]
    if collect_by:
        item["collect_by"] = str(collect_by).strip()[:80]


def _clear_collect_code(item: dict[str, Any]) -> None:
    """Hide the locker code once the parcel has been collected."""
    item["collect_code"] = ""
    item["collect_by"] = ""


def apply_event(body: dict[str, Any], who: str = "email") -> dict[str, Any]:
    """Apply a shipping/sale event from the daily email-check routine."""
    event = str(body.get("event") or body.get("status") or body.get("action") or "").strip().lower()
    event = event.replace(" ", "_").replace("-", "_")
    aliases = {
        "ready": "ready_to_collect", "ready_for_collection": "ready_to_collect",
        "collection": "ready_to_collect", "inpost_ready": "ready_to_collect",
        "ship": "shipped", "dispatched": "shipped", "in_transit": "shipped",
        "arrived": "delivered", "home_delivery": "delivered",
        "picked_up": "collected", "parcel_collected": "collected", "collected_from_locker": "collected",
        "sale": "sold", "sold_on_vinted": "sold",
        "sent": "posted", "you_sent": "posted", "dropped_off": "posted", "drop_off": "posted",
        "shipped_by_you": "posted", "sent_to_buyer": "posted", "post": "posted",
        "you_listed": "listed", "item_is_listed": "listed", "has_been_listed": "listed",
        "listing_live": "listed", "item_uploaded": "listed", "is_live": "listed",
        "listing_confirmation": "listed", "listed_on": "listed",
    }
    event = aliases.get(event, event)
    if event not in {"ready_to_collect", "shipped", "delivered", "collected", "sold", "posted", "listed"}:
        raise ValueError("event must be ready_to_collect, shipped, delivered, collected, sold, posted or listed.")
    item = find_for_event(body or {})
    if not item:
        raise KeyError("No matching tracker item.")
    store = load()
    rec = None
    for it in store.get("items") or []:
        if str(it.get("sku")) == str(item["sku"]):
            rec = it
            break
    if rec is None:
        raise KeyError("No matching tracker item.")
    now = _now_iso()
    when = body.get("date") or body.get("ts") or now
    dt = _parse_dt(when)
    when_iso = dt.isoformat(timespec="seconds") if dt else now
    loc = str(body.get("location") or body.get("pickup_location") or body.get("locker") or body.get("collect_location") or "").strip()
    code = str(body.get("code") or body.get("collect_code") or body.get("collection_code") or "").strip()
    collect_by = str(body.get("collect_by") or body.get("collect_before") or body.get("deadline") or "").strip()
    note = str(body.get("notes") or body.get("note") or "").strip()
    if event == "shipped":
        rec["stage"] = "in_transit"
        rec["shipped_ts"] = when_iso
        exp = body.get("expected") or body.get("expected_to") or body.get("delivery") or ""
        a, b = parse_uk_range(str(exp)) if exp else (None, None)
        if not a and exp:
            a = _parse_dt(exp)
            b = a
        if body.get("expected_from"):
            a = _parse_dt(body.get("expected_from")) or a
        if body.get("expected_to"):
            b = _parse_dt(body.get("expected_to")) or b
        if a:
            rec["expected_from"] = a.isoformat(timespec="seconds")
        if b:
            rec["expected_to"] = b.isoformat(timespec="seconds")
    elif event == "ready_to_collect":
        rec["stage"] = "ready_to_collect"
        rec["ready_ts"] = when_iso
        _set_collect_fields(rec, code=code, location=loc, collect_by=collect_by)
    elif event in {"delivered", "collected"}:
        # Home delivery, or collected from a locker: it is here and needs listing.
        rec["stage"] = "to_list"
        rec["delivered_ts"] = when_iso
        rec["collected_ts"] = rec.get("collected_ts") or when_iso
        if loc and not rec.get("pickup_location"):
            rec["pickup_location"] = loc
        _clear_collect_code(rec)
    elif event == "sold":
        rec["stage"] = "sold"
        rec["sold_ts"] = when_iso
        rec["sold_date"] = when_iso[:10]
        if body.get("sold_price") not in (None, ""):
            rec["sold_price"] = _money(body.get("sold_price"))
    elif event == "posted":
        # The seller sent it to the buyer: it is sold and posted.
        rec["stage"] = "posted"
        rec["posted_ts"] = when_iso
        if not rec.get("sold_ts"):
            rec["sold_ts"] = when_iso
            rec["sold_date"] = rec.get("sold_date") or when_iso[:10]
        if body.get("sold_price") not in (None, ""):
            rec["sold_price"] = _money(body.get("sold_price"))
        if body.get("tracking"):
            rec["out_tracking"] = str(body.get("tracking"))[:80]
        if body.get("platform"):
            rec["sold_platform"] = str(body.get("platform"))[:20]
    elif event == "listed":
        # The user listed the item for sale. Never overwrite the original purchase URL,
        # and never move a sold/posted (or cancelled) item backwards.
        platform = str(body.get("platform") or body.get("list_platform") or "").strip().lower()
        if platform in {"ebay", "vinted", "facebook", "fb", "facebook_marketplace"}:
            rec["list_platform"] = "facebook" if platform in {"fb", "facebook_marketplace"} else platform
        listed_url = str(
            body.get("listed_url") or body.get("listing_url") or body.get("url") or ""
        ).strip()
        listed_id = str(
            body.get("listed_id") or body.get("sale_listing_id") or ""
        ).strip()
        if not listed_id:
            # Do not use body listing_id when it is the original purchase id.
            cand = str(body.get("listing_id") or body.get("item_id") or "").strip()
            if listed_url:
                m = re.search(r"/itm/(\d+)", listed_url) or re.search(r"/items/(\d+)", listed_url) or re.search(r"(\d{10,})", listed_url)
                listed_id = m.group(1) if m else cand
            elif cand and cand != str(rec.get("listing_id") or ""):
                listed_id = cand
        if listed_url:
            rec["listed_url"] = listed_url[:400]
        if listed_id:
            rec["listed_id"] = listed_id[:80]
        price = body.get("list_price") if body.get("list_price") not in (None, "") else body.get("price")
        if price not in (None, ""):
            rec["list_price"] = _money(price)
        when_listed = body.get("listed_ts") or when_iso
        dt_listed = _parse_dt(when_listed)
        listed_iso = dt_listed.isoformat(timespec="seconds") if dt_listed else when_iso
        protected = {"sold", "to_send", "posted", "completed", "cancelled", "voided"}
        cur = str(rec.get("stage") or "")
        if not rec.get("listed_ts"):
            rec["listed_ts"] = listed_iso
        # Only to_list / collected (or already listed) may change stage.
        # Sold / posted / cancelled stay put; earlier inbound stages are left for the report.
        if cur in {"to_list", "collected", "listed", ""}:
            rec["stage"] = "listed"
    if note:
        rec["notes"] = ((rec.get("notes") or "") + f"\n{note}").strip()
    rec["who"] = who or rec.get("who") or "email"
    rec["updated_ts"] = now
    save(store)
    return dict(rec)
