"""Comps -> stats -> list / target / min-accept -> offer verdicts.

Every number here comes from real sold comps or from the user's own config
(data/pricer.json). Adjustments that are judgement calls (condition factor,
offer headroom, relist steps) are labelled "estimate" in the output.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import statistics
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import ebay, identity

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CONFIG_PATH = DATA / "pricer.json"
REPORT_JSON = DATA / "pricer_report.json"
REPORT_CSV = DATA / "pricer_report.csv"
OFFER_LOG = DATA / "pricer_offers.jsonl"
LONDON = ZoneInfo("Europe/London")

DEFAULTS: dict[str, Any] = {
    "min_profit": 5.0,            # default floor per pair (GBP)
    "min_exact_comps": 3,         # exact size + exact colourway
    "min_effective_comps": 4.0,   # exact = 1, title-lacks-code = 0.7, +-0.5 size = 0.5, +-1 size = 0.25
    "packaging": 0.0,             # per parcel, GBP (set yours)
    "vinted": {"seller_fee_pct": 0.0, "offer_headroom_pct": 15.0},
    "ebay": {
        "seller_type": "business",     # "business" (11.9% / 7% >= £100, +0.35%, +30p/40p) or "private" (no fee)
        "fvf_pct": 11.9, "fvf_pct_100_plus": 7.0, "reg_fee_pct": 0.35,
        "per_order_upto_10": 0.30, "per_order_over_10": 0.40,
        "postage_charged": 3.50,        # ESTIMATE: what the buyer pays you for postage
        "postage_cost": 3.50,           # ESTIMATE: what you pay to post
    },
    # ESTIMATE multipliers on used eBay sold prices by your pair's condition.
    "condition_factor": {"new": 1.0, "very good": 1.0, "good": 0.93, "satisfactory": 0.82, "unknown": 0.93},
    "stale_days": {"nudge": 7, "drop": 14, "relist": 21},
    "fetch": {"min_delay_s": 8, "max_per_run": 30, "cache_ttl_h": 24, "backoff_403_h": 6, "backoff_429_h": 1},
    "selling_stages": ["to_list", "collected", "listed"],
    "incoming_stages": ["ready_to_collect", "in_transit", "awaiting_dispatch", "bought"],
}

EXCLUDE_RES: list[tuple[str, re.Pattern]] = [
    ("fake / replica", re.compile(r"\b(fake|replica|reps?|inspired|unauthori[sz]ed|ua\b|1:1|copy)\b", re.I)),
    ("lot / bundle", re.compile(r"\b(job\s*lot|joblot|lot of|bundle|x\s?2\b|2x\b|two pairs|\d+\s*pairs)\b", re.I)),
    ("box / parts only", re.compile(r"\b(box only|empty box|no shoes|laces only|insoles? only|shoe box|spares|parts only|for parts|repair)\b", re.I)),
    ("damaged", re.compile(r"\b(damaged|faulty|broken|ripped|torn|holes?|split|worn out|heavily worn|well worn|sole (?:worn|coming)|peeling|stain(?:ed|s)?|read desc(?:ription)?|see desc(?:ription)? for (?:flaws|damage)|defects?)\b", re.I)),
    ("not shoes", re.compile(r"\b(t-?shirt|hoodie|jacket|socks|keyring|poster|figure|bag)\b", re.I)),
]
NEW_RE = re.compile(r"\b(bnib|bnwt|brand new|new in box|new with box|deadstock|\bds\b|unworn)\b", re.I)


def load_config() -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    except Exception:
        pass
    return cfg


def now_london() -> datetime:
    return datetime.now(LONDON)


def money(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return round(float(str(v).replace("£", "").replace(",", "").strip()), 2)
    except ValueError:
        return None


def r50(x: float) -> float:
    """Round to the nearest 50p."""
    return round(round(x * 2) / 2, 2)


def nice_up(x: float) -> float:
    """List prices end in .00 — round up to the next whole pound."""
    return float(math.ceil(x - 0.01))


def wquantile(vals: list[tuple[float, float]], q: float) -> float:
    vs = sorted(vals)
    tot = sum(w for _, w in vs)
    if tot <= 0:
        return float("nan")
    acc = 0.0
    for i, (v, w) in enumerate(vs):
        acc += w
        if acc >= q * tot - 1e-9:
            if abs(acc - q * tot) < 1e-9 and i + 1 < len(vs):
                return (v + vs[i + 1][0]) / 2
            return v
    return vs[-1][0]


# --------------------------------------------------------------------------- queries

def queries_for(ident: dict[str, Any], item: dict[str, Any]) -> list[dict[str, Any]]:
    if ident["status"] != "OK":
        return []
    used = not _is_new(item)
    if ident["basis"] == "style_code":
        q = ident["style_code"]
    else:
        words = ident.get("nickname") or identity.colour_tokens(ident.get("colour_query"))
        q = f"{ident['model']} {' '.join(words)}".strip()
        q = re.sub(r"\s+", " ", q)
    return [{"query": q, "url": ebay.sold_url(q, used_only=used), "used_only": used}]


def _is_new(item: dict[str, Any]) -> bool:
    return str(item.get("condition") or "").strip().lower() in {"new", "new with tags", "new with box", "new without tags", "brand new"}


# --------------------------------------------------------------------------- comp filter

def judge_comp(comp: dict[str, Any], ident: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Return comp + {use, weight, why, size, match}."""
    t = comp.get("title") or ""
    out = dict(comp)
    out.update({"use": False, "weight": 0.0, "why": "", "match": "", "comp_size": None})
    if comp.get("price_range"):
        out["why"] = "price range (variations)"
        return out
    for why, rx in EXCLUDE_RES:
        if rx.search(t):
            out["why"] = why
            return out
    for tok in ident.get("model_tokens") or []:
        if not re.search(tok, t, re.I):
            out["why"] = "different model"
            return out
    kids_t = bool(identity.KIDS_RE.search(t))
    if kids_t != bool(ident.get("kids")):
        out["why"] = "kids sizing" if kids_t else "adult pair (item is kids)"
        return out
    if not _is_new(item) and (NEW_RE.search(t) or (comp.get("condition") or "").lower().startswith(("brand new", "new"))):
        out["why"] = "new pair (yours is used)"
        return out
    colours = [c for c in identity.colour_tokens(item.get("colour") or ident.get("colour_query")) if c not in identity.NOISE_WORDS and c not in {"suede", "leather", "and"}]
    tl = t.lower()
    if ident["basis"] == "style_code":
        if identity.code_in_text(ident["style_code"], t):
            w, match = 1.0, "exact style code"
        elif colours and all(re.search(r"\b" + re.escape(c) + r"\b", tl) for c in colours):
            w, match = 0.7, "style-code search; title lacks code but colours match"
        else:
            out["why"] = "colourway not confirmed in title"
            return out
        other = [c for c in identity.extract_codes(t) if c.upper() != ident["style_code"].upper()]
        if other and not identity.code_in_text(ident["style_code"], t):
            out["why"] = f"different style code ({other[0]})"
            return out
    else:
        need = list(ident.get("nickname") or []) or list(dict.fromkeys(ident["colour_words"] + colours))
        if not need or not all(re.search(r"\b" + re.escape(c) + r"\b", tl) for c in need):
            out["why"] = "colourway words missing"
            return out
        w, match = 1.0, "named colourway words"
    sizes = identity.all_uk_sizes(t)
    if not sizes:
        out["why"] = "size not stated"
        return out
    if len(sizes) > 1:
        out["why"] = "several sizes"
        return out
    s = next(iter(sizes))
    out["comp_size"] = s
    diff = abs(s - float(ident["size"]))
    if diff == 0:
        pass
    elif diff <= 0.5:
        w *= 0.5
        match += f"; NEARBY size UK {s:g} (down-weighted)"
    elif diff <= 1.0:
        w *= 0.25
        match += f"; NEARBY size UK {s:g} (down-weighted)"
    else:
        out["why"] = f"different size (UK {s:g})"
        return out
    out.update({"use": True, "weight": round(w, 3), "match": match, "exact_size": diff == 0})
    return out


def stats_for(comps: list[dict[str, Any]], cfg: dict[str, Any], today: datetime | None = None) -> dict[str, Any]:
    used = [c for c in comps if c.get("use")]
    if not used:
        return {"enough": False, "n": 0, "n_exact": 0, "effective_n": 0.0}
    prices = sorted(c["price"] for c in used)
    if len(prices) >= 4:
        q1 = statistics.quantiles(prices, n=4)[0]
        q3 = statistics.quantiles(prices, n=4)[2]
        lo, hi = q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)
        for c in used:
            if not (lo <= c["price"] <= hi):
                c["use"] = False
                c["why"] = "outlier (outside 1.5x IQR)"
        used = [c for c in used if c.get("use")]
    vals = [(c["price"], c["weight"]) for c in used]
    n_exact = sum(1 for c in used if c.get("exact_size") and c["weight"] >= 0.7)
    eff = round(sum(w for _, w in vals), 2)
    dates = sorted(c["sold_date"] for c in used if c.get("sold_date"))
    today = today or now_london().replace(tzinfo=None)
    trend = {"label": "unknown (sold dates missing)"}
    if dates:
        recent = [c["price"] for c in used if c.get("sold_date") and (today - datetime.strptime(c["sold_date"], "%Y-%m-%d")).days <= 30]
        older = [c["price"] for c in used if c.get("sold_date") and 30 < (today - datetime.strptime(c["sold_date"], "%Y-%m-%d")).days <= 120]
        if len(recent) >= 3 and len(older) >= 3:
            a, b = statistics.median(recent), statistics.median(older)
            pct = (a - b) / b * 100 if b else 0
            trend = {"label": "rising" if pct > 5 else "falling" if pct < -5 else "flat", "pct": round(pct, 1),
                     "recent_median": a, "recent_n": len(recent), "older_median": b, "older_n": len(older)}
        else:
            trend = {"label": f"not enough dated sales to call a trend ({len(recent)} in last 30 days, {len(older)} in 31–120 days)"}
    days_since_last = (today - datetime.strptime(dates[-1], "%Y-%m-%d")).days if dates else None
    enough = n_exact >= cfg["min_exact_comps"] and eff >= cfg["min_effective_comps"]
    return {
        "enough": enough, "n": len(used), "n_exact": n_exact, "effective_n": eff,
        "median": round(wquantile(vals, 0.5), 2), "p25": round(wquantile(vals, 0.25), 2),
        "p75": round(wquantile(vals, 0.75), 2), "iqr": round(wquantile(vals, 0.75) - wquantile(vals, 0.25), 2),
        "min": min(p for p, _ in vals), "max": max(p for p, _ in vals),
        "date_from": dates[0] if dates else "", "date_to": dates[-1] if dates else "",
        "dated": len(dates), "days_since_last_sale": days_since_last, "trend": trend,
    }


# --------------------------------------------------------------------------- money

def ebay_net(price: float, cfg: dict[str, Any]) -> float:
    e = cfg["ebay"]
    post_in, post_out = float(e["postage_charged"]), float(e["postage_cost"])
    total = price + post_in
    if e.get("seller_type") == "private":
        fees = 0.0
    else:
        pct = e["fvf_pct_100_plus"] if price >= 100 else e["fvf_pct"]
        fees = total * (pct + e["reg_fee_pct"]) / 100 + (e["per_order_over_10"] if total > 10 else e["per_order_upto_10"])
    return round(price + post_in - fees - post_out - float(cfg.get("packaging") or 0), 2)


def vinted_net(price: float, cfg: dict[str, Any]) -> float:
    fee = price * float(cfg["vinted"].get("seller_fee_pct") or 0) / 100
    return round(price - fee - float(cfg.get("packaging") or 0), 2)


def ebay_price_for_net(net: float, cfg: dict[str, Any]) -> float:
    p = max(1.0, net)
    for _ in range(200):
        if ebay_net(p, cfg) >= net:
            return r50(p) if ebay_net(r50(p), cfg) >= net else r50(p + 0.5)
        p += 0.25
    return r50(p)


def condition_key(item: dict[str, Any]) -> str:
    c = str(item.get("condition") or "").strip().lower()
    if c.startswith("new"):
        return "new"
    for k in ("very good", "good", "satisfactory"):
        if c.startswith(k):
            return k
    return "unknown"


def listed_days(item: dict[str, Any], today: datetime | None = None) -> int | None:
    today = today or now_london().replace(tzinfo=None)
    for k in ("listed_ts", "listed_date"):
        v = str(item.get(k) or "").strip()
        if not v:
            continue
        for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                d = datetime.strptime(v[:25] if "T" in v else v[:10], fmt)
                return max(0, (today - d.replace(tzinfo=None)).days)
            except ValueError:
                continue
        try:
            d = datetime.fromisoformat(v.replace("Z", "+00:00"))
            return max(0, (today - d.replace(tzinfo=None)).days)
        except ValueError:
            pass
    return None


def recommend(item: dict[str, Any], st: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    cost = round((money(item.get("paid_all_in")) or 0) + (money(item.get("sourcing_costs")) or 0), 2)
    ck = condition_key(item)
    f = float(cfg["condition_factor"].get(ck, cfg["condition_factor"]["unknown"]))
    med, p25, p75 = st["median"] * f, st["p25"] * f, st["p75"] * f
    target = r50(med)
    quick = r50(p25)
    maxv = r50(max(p75, med))
    head = float(cfg["vinted"]["offer_headroom_pct"]) / 100
    list_p = nice_up(min(target / (1 - head), max(maxv * 1.10, target + 1)))
    list_p = max(list_p, nice_up(target))
    floor = r50(cost + float(cfg["min_profit"]))
    notes: list[str] = []
    if floor <= target:
        min_accept = max(quick, floor)
    else:
        min_accept = max(quick, r50(cost + 1))
        notes.append(f"Comps can't give your £{cfg['min_profit']:.0f} profit floor: target £{target:.2f} is below cost + £{cfg['min_profit']:.0f} (£{floor:.2f}). Minimum shown is the realistic one.")
    if min_accept > target:
        min_accept = target
    days = listed_days(item)
    cur = money(item.get("list_price"))
    s = cfg["stale_days"]
    stale = {"days_listed": days, "action": "", "new_price": None}
    if days is not None and (item.get("stage") == "listed" or cur):
        if days >= s["relist"]:
            stale.update(action=f"Listed {days} days: drop to £{max(quick, min_accept):.2f} (quick-sale) or delete and re-upload so it shows as new again", new_price=max(quick, min_accept))
        elif days >= s["drop"]:
            stale.update(action=f"Listed {days} days: drop to £{nice_up(target):.2f} (target)", new_price=nice_up(target))
        elif days >= s["nudge"]:
            np = max(nice_up(target), nice_up((cur or list_p) * 0.92))
            stale.update(action=f"Listed {days} days: small drop to £{np:.2f}", new_price=np)
        else:
            stale.update(action=f"Listed {days} days: hold")
    if cur:
        if cur > maxv * 1.15:
            notes.append(f"Your list price £{cur:.2f} is above the top quarter of sold prices (£{maxv:.2f}) — it may sit.")
        elif cur < quick:
            notes.append(f"Your list price £{cur:.2f} is below the quick-sale price (£{quick:.2f}) — you could ask more.")
    ebay_target = ebay_price_for_net(vinted_net(target, cfg), cfg)
    ebay_min = ebay_price_for_net(vinted_net(min_accept, cfg), cfg)
    ebay_list = nice_up(max(ebay_price_for_net(vinted_net(maxv, cfg), cfg), ebay_target + 2))
    rows = []
    for label, p in (("Vinted list", list_p), ("Max value", maxv), ("Target sale", target), ("Min accept", min_accept), ("Quick sale", quick)):
        n = vinted_net(p, cfg)
        rows.append({"label": label, "platform": "vinted", "price": p, "net": n, "profit": round(n - cost, 2)})
    for label, p in (("eBay list (BIN + Best Offer)", ebay_list), ("eBay target / auto-accept", ebay_target), ("eBay auto-decline below", ebay_min)):
        n = ebay_net(p, cfg)
        rows.append({"label": label, "platform": "ebay", "price": p, "net": n, "profit": round(n - cost, 2)})
    return {
        "cost": cost, "condition": ck, "condition_factor": f,
        "condition_note": f"estimate: x{f:g} for '{ck}' condition vs typical pre-owned sold pairs",
        "vinted_list": list_p, "target": target, "min_accept": min_accept, "quick_sale": quick, "max_value": maxv,
        "ebay_list": ebay_list, "ebay_target": ebay_target, "ebay_min": ebay_min,
        "profit_rows": rows, "staleness": stale, "notes": notes,
        "estimate_labels": ["condition factor", "offer headroom", "eBay postage", "relist steps"],
    }


# --------------------------------------------------------------------------- items

SHOE_RE = re.compile(r"trainer|shoe|sneaker|spezial|samba|gazelle|jordan|dunk|air max|new balance|\bnb\b|9060|2002r|530|550|salomon|xt-6|asics|hoka|on cloud|campus|p-6000", re.I)


def _sheet_stage(status: str, loc: str) -> str:
    s, l = (status or "").strip().lower(), (loc or "").strip().lower()
    if "cancel" in s or "refund" in s:
        return "voided"
    if s in {"sold", "completed", "posted", "to post", "to send"}:
        return "sold"
    if s == "listed" or l == "listed":
        return "listed"
    if "ready" in s or "ready" in l:
        return "ready_to_collect"
    if "transit" in s or "transit" in l or "shipped" in l:
        return "in_transit"
    if s in {"unlisted", "to list"} or l in {"to list", "unlisted", "collected", "arrived"}:
        return "to_list"
    return "to_list" if s else ""


def items_from_sheet_csv(text: str) -> list[dict[str, Any]]:
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    h = [c.strip() for c in rows[0]]
    idx = {name: i for i, name in enumerate(h)}

    def g(r, name):
        i = idx.get(name)
        return r[i].strip() if i is not None and i < len(r) else ""
    out = []
    for r in rows[1:]:
        sku = g(r, "SKU")
        if not sku:
            continue
        out.append({
            "sku": sku, "title": g(r, "Item"), "paid_all_in": money(g(r, "Buy price (£)")),
            "sourcing_costs": money(g(r, "Sourcing costs (£)")), "list_price": money(g(r, "List price (£)")),
            "sheet_status": g(r, "Status"), "stage": _sheet_stage(g(r, "Status"), g(r, "Location / stage")),
            "category": g(r, "Category"), "brand": g(r, "Brand"), "model": g(r, "Model"), "size": g(r, "Size"),
            "colour": g(r, "Colour"), "condition": g(r, "Condition"), "listing_title": g(r, "Listing title"),
            "min_accept": money(g(r, "Min accept price (£)")), "listed_date": g(r, "Listed date"),
            "description": g(r, "Link / description"), "notes": g(r, "Notes"), "source_row": "sheet",
        })
    return out


def load_items(sheet_csv: str | None = None, include_incoming: bool = False, skus: list[str] | None = None) -> list[dict[str, Any]]:
    cfg = load_config()
    by: dict[str, dict[str, Any]] = {}
    try:
        import tracker
        for it in tracker.items(include_voided=False):
            by[str(it.get("sku"))] = dict(it)
    except Exception:
        pass
    if sheet_csv:
        for it in items_from_sheet_csv(Path(sheet_csv).read_text(encoding="utf-8")):
            base = by.get(it["sku"], {})
            merged = dict(base)
            for k, v in it.items():
                if v not in (None, ""):
                    merged[k] = v
            if base.get("style_code"):
                merged["style_code"] = base["style_code"]
            by[it["sku"]] = merged
    stages = set(cfg["selling_stages"]) | (set(cfg["incoming_stages"]) if include_incoming else set())
    out = []
    for sku, it in by.items():
        if skus and sku.upper() not in {s.upper() for s in skus}:
            continue
        if not skus and it.get("stage") not in stages:
            continue
        blob = " ".join(str(it.get(k) or "") for k in ("category", "title", "model", "brand"))
        if not SHOE_RE.search(blob):
            continue
        out.append(it)

    def _n(it):
        m = re.search(r"(\d+)", str(it.get("sku")))
        return int(m.group(1)) if m else 0
    return sorted(out, key=_n)


# --------------------------------------------------------------------------- pricing

def price_item(item: dict[str, Any], fetcher: ebay.Fetcher | None = None, allow_network: bool = False,
               cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    fetcher = fetcher or ebay.Fetcher(cfg)
    ident = identity.identify(item)
    res: dict[str, Any] = {
        "sku": item.get("sku") or "", "title": item.get("title") or "", "stage": item.get("stage") or "",
        "size": ident["size"], "model": ident["model"], "colour": item.get("colour") or "",
        "style_code": ident["style_code"], "identity": ident, "list_price": money(item.get("list_price")),
        "cost": round((money(item.get("paid_all_in")) or 0) + (money(item.get("sourcing_costs")) or 0), 2),
        "priced_at": now_london().isoformat(timespec="minutes"),
    }
    if ident["status"] != "OK":
        res.update(status="CHECK", headline="CHECK — " + "; ".join(ident["reasons"]),
                   ask="Send " + " and ".join(ident["ask"]) if ident["ask"] else "")
        return res
    qs = queries_for(ident, item)
    comps: list[dict[str, Any]] = []
    sources = []
    for q in qs:
        d = fetcher.get(q["url"], allow_network)
        sources.append({"query": q["query"], "url": q["url"], "ok": bool(d.get("ok")), "reason": d.get("reason", ""),
                        "fetched_at": d.get("fetched_at", ""), "from_cache": bool(d.get("from_cache")),
                        "stale": bool(d.get("stale")), "raw_results": len(d.get("items") or []),
                        "source": d.get("source", "ebay_uk_sold")})
        for c in d.get("items") or []:
            comps.append(judge_comp(c, ident, item))
    pool = ebay.load_pool()
    if pool:
        seen = {(c.get("title", "").lower(), c.get("price")) for c in comps}
        judged = [judge_comp(c, ident, item) for c in pool if (c.get("title", "").lower(), c.get("price")) not in seen]
        hits = [c for c in judged if c.get("use")]
        if hits:
            comps.extend(hits)
            sources.append({"query": "(pool)", "url": "", "ok": True, "reason": "", "fetched_at": "",
                            "from_cache": True, "stale": False, "raw_results": len(hits),
                            "source": sorted({c.get("source", "") for c in hits})[0]})
    res["sources"] = sources
    res["comps"] = comps   # trimmed below once stats are done
    if not any(s["raw_results"] for s in sources):
        why = "; ".join(sorted({s["reason"] for s in sources if s["reason"]})) or "no sold results"
        res.update(status="NO_DATA", headline=f"No sold data fetched ({why})")
        return res
    st = stats_for(comps, cfg)
    res["stats"] = st
    excluded: dict[str, int] = {}
    for c in comps:
        if not c.get("use"):
            excluded[c.get("why") or "excluded"] = excluded.get(c.get("why") or "excluded", 0) + 1
    res["excluded"] = excluded
    # Keep every comp that was used, plus a sample of exclusions (with reasons) so the report stays small.
    res["comps"] = [c for c in comps if c.get("use")] + [c for c in comps if not c.get("use")][:15]
    if not st.get("enough"):
        res.update(status="INSUFFICIENT", headline=(
            f"Insufficient data: {st.get('n_exact', 0)} exact comps (need {cfg['min_exact_comps']}), "
            f"effective {st.get('effective_n', 0)} (need {cfg['min_effective_comps']:g})"))
        return res
    rec = recommend(item, st, cfg)
    res.update(status="PRICED", rec=rec, headline=(
        f"List £{rec['vinted_list']:.0f} · target £{rec['target']:.2f} · min £{rec['min_accept']:.2f} "
        f"({st['n_exact']} exact comps, median £{st['median']:.2f})"))
    if ident["basis"] == "named_colourway":
        res.setdefault("warnings", []).append("Matched on colourway NAME, not style code — add the style code to make it exact.")
    res.setdefault("warnings", []).extend(ident["warnings"])
    res["sheet_note"] = (f"Pricer {now_london():%d/%m}: Vinted list £{rec['vinted_list']:.0f}, target £{rec['target']:.2f}, "
                         f"min accept £{rec['min_accept']:.2f}; eBay £{rec['ebay_list']:.0f} "
                         f"({st['n_exact']} exact eBay UK sold comps {st['date_from']}–{st['date_to']}, median £{st['median']:.2f}).")
    return res


def price_all(sheet_csv: str | None = None, allow_network: bool = False, include_incoming: bool = False,
              skus: list[str] | None = None, write: bool = True, out_dir: Path | None = None) -> dict[str, Any]:
    cfg = load_config()
    fetcher = ebay.Fetcher(cfg)
    results = [price_item(it, fetcher, allow_network, cfg) for it in load_items(sheet_csv, include_incoming, skus)]
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    rep = {
        "ok": True, "generated_at": now_london().isoformat(timespec="minutes"), "counts": counts,
        "network": allow_network, "ebay_requests": fetcher.requests, "blocked": fetcher.blocked,
        "backoff": {k: v for k, v in ebay.backoff_state().items() if k != "until_ts"},
        "sources_note": ("Sold data: eBay UK sold + completed, UK sellers, pre-owned (new for new pairs). "
                         "Vinted does not publish sold prices, so it is never used as sold data. "
                         "Active Vinted listings are not fetched (keeps the finder's Vinted budget untouched)."),
        "config": {k: cfg[k] for k in ("min_profit", "min_exact_comps", "min_effective_comps", "packaging", "vinted", "ebay", "condition_factor")},
        "items": results,
    }
    if write:
        d = out_dir or DATA
        d.mkdir(parents=True, exist_ok=True)
        (d / REPORT_JSON.name).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        write_csv(rep, d / REPORT_CSV.name)
    return rep


def write_csv(rep: dict[str, Any], path: Path) -> None:
    cols = ["sku", "title", "size", "style_code", "status", "headline", "n_exact", "effective_n", "date_from", "date_to",
            "median", "p25", "p75", "iqr", "trend", "condition_factor", "cost", "list_price", "vinted_list", "target",
            "min_accept", "quick_sale", "max_value", "profit_at_target", "profit_at_min", "ebay_list", "ebay_target",
            "ebay_min", "days_listed", "stale_action", "ask"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rep["items"]:
            st, rec = r.get("stats") or {}, r.get("rec") or {}
            pr = {x["label"]: x for x in rec.get("profit_rows", [])}
            w.writerow({
                "sku": r["sku"], "title": r["title"], "size": r.get("size"), "style_code": r.get("style_code"),
                "status": r["status"], "headline": r.get("headline"), "n_exact": st.get("n_exact"),
                "effective_n": st.get("effective_n"), "date_from": st.get("date_from"), "date_to": st.get("date_to"),
                "median": st.get("median"), "p25": st.get("p25"), "p75": st.get("p75"), "iqr": st.get("iqr"),
                "trend": (st.get("trend") or {}).get("label"), "condition_factor": rec.get("condition_factor"),
                "cost": r.get("cost"), "list_price": r.get("list_price"), "vinted_list": rec.get("vinted_list"),
                "target": rec.get("target"), "min_accept": rec.get("min_accept"), "quick_sale": rec.get("quick_sale"),
                "max_value": rec.get("max_value"), "profit_at_target": (pr.get("Target sale") or {}).get("profit"),
                "profit_at_min": (pr.get("Min accept") or {}).get("profit"), "ebay_list": rec.get("ebay_list"),
                "ebay_target": rec.get("ebay_target"), "ebay_min": rec.get("ebay_min"),
                "days_listed": (rec.get("staleness") or {}).get("days_listed"),
                "stale_action": (rec.get("staleness") or {}).get("action"), "ask": r.get("ask", ""),
            })


def load_report() -> dict[str, Any]:
    try:
        return json.loads(REPORT_JSON.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": True, "items": [], "generated_at": "", "counts": {}, "message": "No pricing run yet."}


# --------------------------------------------------------------------------- offers

def find_item(ref: str = "", title: str = "", listing_id: str = "", sheet_csv: str | None = None) -> dict[str, Any] | None:
    pool = load_items(sheet_csv, include_incoming=True, skus=[ref] if ref else None) if ref else load_items(sheet_csv, include_incoming=True)
    if ref:
        return pool[0] if pool else None
    if listing_id:
        for it in pool:
            if listing_id in {str(it.get("listed_id") or ""), str(it.get("listing_id") or "")} or listing_id in str(it.get("listed_url") or "") or listing_id in str(it.get("description") or ""):
                return it
    return None


def advise_offer(amount: float, item: dict[str, Any] | None = None, *, title: str = "", list_price: float | None = None,
                 cost: float | None = None, allow_network: bool = False, sheet_csv: str | None = None,
                 log: bool = True, sku: str = "") -> dict[str, Any]:
    """ACCEPT / COUNTER at £X / DECLINE with a one-line reason. Advice only — never messages anyone."""
    cfg = load_config()
    it = dict(item or {})
    if title and not it:
        it = {"sku": sku or "", "title": title, "stage": "listed"}
    elif title:
        it["listing_title"] = title   # the live listing title (from the offer email) helps identify the pair
    if list_price is not None:
        it["list_price"] = list_price
    if cost is not None:
        it["paid_all_in"] = cost
        it["sourcing_costs"] = 0
    priced = price_item(it, allow_network=allow_network, cfg=cfg)
    lp = money(it.get("list_price"))
    cst = priced["cost"] if (it.get("paid_all_in") not in (None, "")) else None
    amount = round(float(amount), 2)
    res = {"sku": it.get("sku", ""), "title": it.get("title", ""), "offer": amount, "list_price": lp, "cost": cst,
           "pricing_status": priced["status"], "pricing_headline": priced.get("headline", ""),
           "advice_only": True, "at": now_london().isoformat(timespec="minutes")}
    prof = (lambda p: round(vinted_net(p, cfg) - cst, 2)) if cst is not None else (lambda p: None)
    pt = lambda p: f", profit £{prof(p):.2f}" if prof(p) is not None else ""
    if priced["status"] == "PRICED":
        rec, st = priced["rec"], priced["stats"]
        target, mn = rec["target"], rec["min_accept"]
        ceiling = lp or rec["vinted_list"]
        days = rec["staleness"]["days_listed"]
        basis = f"{st['n_exact']} exact sold comps, median £{st['median']:.2f}"
        if ceiling <= mn:
            # Your list price is at/below the market minimum: never counter above what you listed at.
            if amount < max((cst or 0) + 1, 0.75 * ceiling):
                v, x, why = "DECLINE", None, f"£{amount:.2f} is far under your £{ceiling:.2f} list (already below the sold-comp min £{mn:.2f}; {basis})" + (f" — profit only £{prof(amount):.2f}" if prof(amount) is not None else "")
            elif amount >= ceiling - 1:
                v, x, why = "ACCEPT", None, f"£{amount:.2f} is within £1 of your £{ceiling:.2f} list, which is already under the sold-comp min £{mn:.2f} ({basis}){pt(amount)}"
            else:
                x = r50(ceiling)
                v, why = "COUNTER", f"your £{ceiling:.2f} list is already under the sold-comp min £{mn:.2f} ({basis}); counter at your list £{x:.2f}{pt(x)}"
        elif amount >= target:
            v, x, why = "ACCEPT", None, f"£{amount:.2f} is at/above the target sale £{target:.2f} ({basis}){pt(amount)}"
        elif amount >= mn:
            if (days is None or days < cfg["stale_days"]["drop"]) and ceiling - amount >= 3:
                x = r50(min(ceiling, max(mn, (amount + min(ceiling, target + 2)) / 2)))
                x = max(x, r50(amount + 1))
                v, why = "COUNTER", f"£{amount:.2f} is above your min £{mn:.2f} but under target £{target:.2f} ({basis}); counter £{x:.2f}{pt(x)} — £{amount:.2f} is still OK to accept{pt(amount)}"
            else:
                v, x, why = "ACCEPT", None, f"£{amount:.2f} clears your min £{mn:.2f}" + (f" and it has been listed {days} days" if days else "") + f" ({basis}){pt(amount)}"
        elif amount >= mn * 0.85 and (cst is None or amount > cst):
            x = r50(min(ceiling, max(mn, min(target + 2, (amount + ceiling) / 2))))
            v, why = "COUNTER", f"£{amount:.2f} is under your min £{mn:.2f} ({basis}); counter £{x:.2f}{pt(x)}"
        else:
            v, x, why = "DECLINE", None, f"£{amount:.2f} is well under your min £{mn:.2f} ({basis})" + (f" — profit only £{prof(amount):.2f}" if prof(amount) is not None else "")
    else:
        # No verified comps: decide from the user's own list price and cost only, and say so.
        floor = r50(cst + float(cfg["min_profit"])) if cst is not None else None
        base = lp
        tag = "no verified sold comps (" + priced["status"].lower().replace("_", " ") + ") — based on list price" + (" and cost" if cst is not None else "") + " only"
        if base is None and floor is None:
            v, x, why = "CHECK", None, "no list price, cost or comps — can't judge this offer"
        else:
            accept_at = max(x for x in (floor, r50((base or 0) * 0.9)) if x is not None)
            counter_at = max(x for x in (floor, r50((base or 0) * 0.92)) if x is not None)
            if base:
                counter_at = min(counter_at, base) if (floor is None or base >= floor) else counter_at
            if amount >= accept_at:
                v, x, why = "ACCEPT", None, f"£{amount:.2f} is ≥ 90% of list" + (f" and ≥ cost + £{cfg['min_profit']:.0f}" if floor else "") + f"{pt(amount)}; {tag}"
            elif cst is not None and amount <= cst + 1:
                v, x, why = "DECLINE", None, f"£{amount:.2f} barely covers your £{cst:.2f} cost{pt(amount)}; {tag}"
            else:
                x = max(counter_at, r50(amount + 1))
                v, why = "COUNTER", f"£{amount:.2f} is below " + (f"90% of the £{base:.2f} list" if base else "your floor") + f"; counter £{x:.2f}{pt(x)}; {tag}"
        if priced["status"] == "CHECK" and priced.get("ask"):
            a = priced["ask"]
            why += ". To price it properly: " + (a[:1].lower() + a[1:])
    if v == "COUNTER" and prof(amount) is not None:
        why += f" (taking £{amount:.2f} would make £{prof(amount):.2f})"
    if v == "COUNTER" and x is not None and x <= amount:
        v, x, why = "ACCEPT", None, why.split("; counter")[0] + f" — a counter wouldn't beat £{amount:.2f}, so take it"
    res.update(verdict=v, counter=x, reason=why, profit_at_offer=prof(amount),
               line=(f"{v}" + (f" at £{x:.2f}" if v == "COUNTER" else "") + f" — {why}"))
    if log:
        try:
            OFFER_LOG.parent.mkdir(parents=True, exist_ok=True)
            with OFFER_LOG.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({k: res[k] for k in ("at", "sku", "title", "offer", "list_price", "verdict", "counter", "reason")}, ensure_ascii=False) + "\n")
        except OSError:
            pass
    return res
