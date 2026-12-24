"""eBay UK sold + completed listings: polite fetch, parse, cache, back off.

Own budget, own files (data/pricer_*). Never shares the finder's Vinted rate
log or cookies. One request at a time, >= min_delay_s apart, a per-run cap, a
24 h cache, and a hard back-off on 403 / 429 (no retry in the same run).
"""
from __future__ import annotations

import hashlib
import html as _html
import json
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE_DIR = DATA / "pricer_cache"
BACKOFF_PATH = DATA / "pricer_backoff.json"
POOL_PATH = DATA / "pricer_pool.json"   # extra real sold comps (browser sweeps), judged with the same strict filter
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def sold_url(query: str, used_only: bool = True, page: int = 1) -> str:
    url = ("https://www.ebay.co.uk/sch/i.html?_nkw=" + quote_plus(query)
           + "&LH_Sold=1&LH_Complete=1&LH_PrefLoc=1&_ipg=120&rt=nc")
    if used_only:
        url += "&LH_ItemCondition=3000"
    if page > 1:
        url += f"&_pgn={page}"
    return url


def _key(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:16]


def _load_json(p: Path, default: Any) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(p: Path, obj: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def backoff_state() -> dict[str, Any]:
    st = _load_json(BACKOFF_PATH, {})
    until = st.get("until_ts") or 0
    st["active"] = time.time() < float(until)
    return st


def _set_backoff(code: int, hours: float) -> None:
    _save_json(BACKOFF_PATH, {
        "code": code, "at": datetime.now().isoformat(timespec="seconds"),
        "until_ts": time.time() + hours * 3600,
        "until": (datetime.now() + timedelta(hours=hours)).isoformat(timespec="minutes"),
    })


def _strip(s: str) -> str:
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", _html.unescape(s)).strip()


def parse_sold_date(text: str, today: datetime | None = None) -> str:
    """'Sold 3 Dec 2026' / 'Sold  Dec 3, 2026' -> '2026-12-03' (or '')."""
    t = (text or "").lower()
    m = re.search(r"sold\s+(\d{1,2})\s+([a-z]{3})[a-z]*\s+(\d{4})", t)
    if m:
        d, mon, y = int(m.group(1)), MONTHS.get(m.group(2)), int(m.group(3))
    else:
        m = re.search(r"sold\s+([a-z]{3})[a-z]*\s+(\d{1,2}),?\s+(\d{4})", t)
        if not m:
            return ""
        mon, d, y = MONTHS.get(m.group(1)), int(m.group(2)), int(m.group(3))
    if not mon:
        return ""
    try:
        return datetime(y, mon, d).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _price(text: str) -> tuple[float | None, bool]:
    """First £ price; True if it is a range ('£20.00 to £30.00')."""
    t = text.replace(",", "")
    ps = re.findall(r"£\s?(\d+(?:\.\d{1,2})?)", t)
    if not ps:
        return None, False
    return float(ps[0]), (" to " in t and len(ps) > 1)


CARD_SPLIT = re.compile(r"<li\b[^>]*class=\"[^\"]*\b(?:s-item|s-card)\b[^\"]*\"[^>]*>", re.I)


def parse_results(html: str) -> list[dict[str, Any]]:
    """Parse eBay search HTML (old s-item and 2025+ s-card layouts)."""
    out: list[dict[str, Any]] = []
    parts = CARD_SPLIT.split(html or "")
    heads = CARD_SPLIT.findall(html or "")
    for head, chunk in zip(heads, parts[1:]):
        chunk = chunk[:20000]
        m = (re.search(r"class=\"[^\"]*(?:s-item__title|s-card__title)[^\"]*\"[^>]*>(.*?)</(?:div|h3|span|a)>\s*(?:</a>|</div>|<)", chunk, re.S)
             or re.search(r"<h3[^>]*>(.*?)</h3>", chunk, re.S))
        title = _strip(m.group(1)) if m else ""
        title = re.sub(r"^(New listing|Opens in a new window or tab)\s*", "", title, flags=re.I)
        title = re.sub(r"\s*Opens in a new window or tab$", "", title, flags=re.I)
        if not title or title.lower().startswith("shop on ebay"):
            continue
        pm = re.search(r"class=\"[^\"]*(?:s-item__price|s-card__price)[^\"]*\"[^>]*>(.*?)</span>\s*(?:</span>|</div>|<)", chunk, re.S)
        price, is_range = _price(_strip(pm.group(1))) if pm else (None, False)
        if price is None:
            continue
        text = _strip(chunk)
        sold = parse_sold_date(text)
        cond = ""
        cm = re.search(r"\b(Pre-owned|Brand new|New \(other\)|New with box|New without box|New with defects|Parts only|Opened – never used)\b", text, re.I)
        if cm:
            cond = cm.group(1)
        um = re.search(r"href=\"(https://www\.ebay\.co\.uk/itm/[^\"?]+)", chunk)
        lid = re.search(r"data-listingid=\"(\d+)\"", head)
        ship = re.search(r"\+\s?£\s?(\d+(?:\.\d{1,2})?)\s+(?:postage|delivery)", text, re.I)
        best_offer = bool(re.search(r"best offer accepted", text, re.I))
        out.append({
            "title": title, "price": price, "price_range": is_range, "sold_date": sold, "condition": cond,
            "url": um.group(1) if um else (f"https://www.ebay.co.uk/itm/{lid.group(1)}" if lid else ""),
            "postage": float(ship.group(1)) if ship else None,
            "best_offer_accepted": best_offer,
            "source": "ebay_uk_sold",
        })
    return out


def cached(url: str, ttl_h: float) -> dict[str, Any] | None:
    p = CACHE_DIR / f"{_key(url)}.json"
    d = _load_json(p, None)
    if not d:
        return None
    if ttl_h >= 0 and time.time() - float(d.get("fetched_ts") or 0) > ttl_h * 3600:
        return None
    return d


class Fetcher:
    """One polite session per run. Stops for the run on the first 403/429."""

    def __init__(self, cfg: dict[str, Any]):
        f = cfg.get("fetch", {})
        self.min_delay = float(f.get("min_delay_s", 8))
        self.max_requests = int(f.get("max_per_run", 30))
        self.ttl_h = float(f.get("cache_ttl_h", 24))
        self.b403 = float(f.get("backoff_403_h", 6))
        self.b429 = float(f.get("backoff_429_h", 1))
        self.requests = 0
        self.last = 0.0
        self.blocked = ""
        self.log: list[str] = []
        self._s = None

    def _session(self):
        if self._s is None:
            import requests
            self._s = requests.Session()
            self._s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9",
                                    "Accept": "text/html,application/xhtml+xml"})
        return self._s

    def get(self, url: str, allow_network: bool) -> dict[str, Any]:
        c = cached(url, self.ttl_h)
        if c is not None:
            c["from_cache"] = True
            return c
        stale = cached(url, -1)
        if not allow_network:
            if stale:
                stale["from_cache"] = True
                stale["stale"] = True
                return stale
            return {"ok": False, "reason": "not fetched (cache only)", "items": []}
        bo = backoff_state()
        if bo.get("active"):
            self.blocked = f"eBay back-off until {bo.get('until')} after HTTP {bo.get('code')}"
            return {**(stale or {}), "ok": bool(stale), "reason": self.blocked, "items": (stale or {}).get("items", [])}
        if self.blocked:
            return {**(stale or {}), "ok": bool(stale), "reason": self.blocked, "items": (stale or {}).get("items", [])}
        if self.requests >= self.max_requests:
            return {**(stale or {}), "ok": bool(stale), "reason": f"per-run cap of {self.max_requests} eBay requests reached", "items": (stale or {}).get("items", [])}
        wait = self.min_delay + random.uniform(0, 3) - (time.time() - self.last)
        if self.last and wait > 0:
            time.sleep(wait)
        self.last = time.time()
        self.requests += 1
        try:
            r = self._session().get(url, timeout=20)
        except Exception as e:  # network down etc.
            return {"ok": False, "reason": f"fetch failed: {type(e).__name__}", "items": (stale or {}).get("items", [])}
        if r.status_code in (403, 429):
            self._block(r.status_code)
            return {**(stale or {}), "ok": bool(stale), "reason": self.blocked, "items": (stale or {}).get("items", [])}
        body = r.text or ""
        if r.status_code != 200 or re.search(r"Pardon our interruption|captcha|Checking your browser", body[:5000], re.I):
            if r.status_code == 200:
                self._block(403)
            else:
                self.blocked = f"HTTP {r.status_code}"
            return {**(stale or {}), "ok": bool(stale), "reason": self.blocked, "items": (stale or {}).get("items", [])}
        items = parse_results(body)
        rc = re.search(r"([\d,]+)\+?\s+results? for", _strip(body[:200000]))
        d = {"ok": True, "url": url, "fetched_ts": time.time(),
             "fetched_at": datetime.now().isoformat(timespec="minutes"),
             "result_count": rc.group(1) if rc else "", "items": items, "source": "ebay_uk_sold"}
        _save_json(CACHE_DIR / f"{_key(url)}.json", d)
        return d

    def _block(self, code: int) -> None:
        hours = self.b429 if code == 429 else self.b403
        _set_backoff(code, hours)
        self.blocked = f"eBay answered HTTP {code}; backing off {hours:g} h (no retry this run)"
        self.log.append(self.blocked)


def import_comps(path: str | Path) -> dict[str, Any]:
    """Load browser-collected sold comps: {"query"|"url", "collected_at", "items":[{title, price, sold_date, url, condition}]}
    or a list of those. Stored under the same URL key so pricing uses them like a fetch."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    blocks = raw if isinstance(raw, list) else raw.get("queries") or [raw]
    n = 0
    for b in blocks:
        url = b.get("url") or (sold_url(b["query"], bool(b.get("used_only", True))) if b.get("query") else "")
        if not url:
            continue
        items = []
        for it in b.get("items") or b.get("kept") or []:
            try:
                price = float(str(it.get("price")).replace("£", "").replace(",", ""))
            except (TypeError, ValueError):
                continue
            sd = it.get("sold_date") or ""
            if sd and not re.match(r"\d{4}-\d{2}-\d{2}$", sd):
                sd = parse_sold_date("sold " + sd)
            items.append({"title": str(it.get("title") or ""), "price": price, "sold_date": sd,
                          "condition": str(it.get("condition") or ""), "url": str(it.get("url") or ""),
                          "postage": it.get("postage"), "best_offer_accepted": bool(it.get("best_offer_accepted")),
                          "source": "ebay_uk_sold (browser import)"})
        ts = time.time()
        d = {"ok": True, "url": url, "fetched_ts": ts, "fetched_at": b.get("collected_at") or datetime.now().isoformat(timespec="minutes"),
             "items": items, "source": "ebay_uk_sold (browser import)", "imported": True}
        _save_json(CACHE_DIR / f"{_key(url)}.json", d)
        n += len(items)
    return {"ok": True, "queries": len(blocks), "comps": n}


def load_pool() -> list[dict[str, Any]]:
    d = _load_json(POOL_PATH, {})
    return list(d.get("items") or []) if isinstance(d, dict) else []


def build_pool_from_sweeps(paths: list[Path]) -> dict[str, Any]:
    """Merge browser-collected eBay UK sold sweep files (title + price) into data/pricer_pool.json."""
    seen, items, files = set(), [], 0
    for p in paths:
        try:
            d = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:
            continue
        files += 1
        coll = (d.get("collected_at") or "")[:10] if isinstance(d, dict) else ""
        src = d.get("source", "") if isinstance(d, dict) else ""
        for q in (d.get("queries") or []) if isinstance(d, dict) else []:
            for it in q.get("kept") or []:
                try:
                    price = float(it.get("price"))
                except (TypeError, ValueError):
                    continue
                key = (str(it.get("title") or "").strip().lower(), round(price, 2))
                if key in seen or not key[0]:
                    continue
                seen.add(key)
                items.append({"title": str(it.get("title")).strip(), "price": price,
                              "sold_date": parse_sold_date("sold " + it["sold_date"]) if it.get("sold_date") else "",
                              "condition": "Pre-owned", "url": it.get("url", ""), "postage": None,
                              "source": f"ebay_uk_sold sweep {coll} (browser; sold date not captured)",
                              "query": q.get("query", ""), "collected_at": coll, "sweep_filter": src})
    out = {"built_at": datetime.now().isoformat(timespec="minutes"), "files": files, "items": items}
    _save_json(POOL_PATH, out)
    return {"ok": True, "files": files, "comps": len(items)}
