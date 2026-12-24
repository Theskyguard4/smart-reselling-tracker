"""Enrich finder cards with listing photos and Discord-style deal fields.

Reads bot_outbox.jsonl and a small sidecar cache (data/find_cards.json).
Never prints secrets. Does not call Vinted or change finder modules.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUTBOX = DATA / "bot_outbox.jsonl"
CACHE = DATA / "find_cards.json"

_PHOTO_OK = re.compile(r"^https://images\d*\.vinted\.net/", re.I)
_ITEM_URL = re.compile(r"/items/(\d+)")
_SIZE_RE = re.compile(r"[👟📏]\s*(.+)$")
_COND_RE = re.compile(r"[✨]\s*(.+)$")
_ALLIN_RE = re.compile(r"£\s*([0-9]+(?:\.[0-9]+)?)\s*all-in", re.I)
_PROFIT_RE = re.compile(r"([+\-~]*)£\s*([0-9]+(?:\.[0-9]+)?)\s*profit", re.I)
_RESALE_RE = re.compile(r"resale\s*~?£\s*([0-9]+(?:\.[0-9]+)?)", re.I)

_index: dict[str, dict[str, Any]] | None = None
_index_stamp: tuple[int, int, int] | None = None


def _mtime(path: Path) -> int:
    try:
        return int(path.stat().st_mtime)
    except OSError:
        return 0


def _size(path: Path) -> int:
    try:
        return int(path.stat().st_size)
    except OSError:
        return 0


def _photo_url(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("url") or ""
    url = str(value or "").strip()
    if url.startswith("http") and "vinted.net" in url:
        return url
    return url if url.startswith("https://images") else (url if url.startswith("http") and "vinted" in url else "")


def _from_embed(embed: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(embed, dict):
        return out
    photo = _photo_url(embed.get("image")) or _photo_url(embed.get("thumbnail"))
    if photo:
        out["photo"] = photo
    desc = str(embed.get("description") or "")
    parsed = parse_embed_description(desc)
    out.update({k: v for k, v in parsed.items() if v not in (None, "")})
    return out


def parse_embed_description(desc: str) -> dict[str, Any]:
    """Pull size, condition, flags and money lines from a compact Discord embed."""
    out: dict[str, Any] = {
        "size": "", "condition": "", "colour": "",
        "fast_seller": False, "check_model": False, "check_condition": False,
        "misnamed": False, "bundle": False,
    }
    for raw in str(desc or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("👟") or line.startswith("📏"):
            out["size"] = re.sub(r"^[👟📏]\s*", "", line).strip()
        elif line.startswith("✨"):
            cond = re.sub(r"^[✨]\s*", "", line).strip()
            out["condition"] = re.sub(r"\s*·\s*worn.*$", "", cond, flags=re.I).strip()
            if re.search(r"worn|check condition", line, re.I):
                out["check_condition"] = True
        elif "⚡" in line and "fast seller" in line.lower():
            out["fast_seller"] = True
        if re.search(r"check condition", line, re.I) or line.startswith("⚠️"):
            if re.search(r"condition|worn|damage|dirt", line, re.I):
                out["check_condition"] = True
        if "🔎" in line or re.search(r"check model|model\?", line, re.I):
            out["check_model"] = True
        if re.search(r"title doesn.?t name|misnamed|model from photos", line, re.I):
            out["misnamed"] = True
        if re.search(r"\bbundle\b", line, re.I):
            out["bundle"] = True
        m = _ALLIN_RE.search(line)
        if m and "all_in" not in out:
            out["all_in"] = round(float(m.group(1)), 2)
        m = _PROFIT_RE.search(line)
        if m and "profit" not in out:
            out["profit"] = round(float(m.group(2)) * (-1 if "-" in m.group(1) else 1), 2)
        m = _RESALE_RE.search(line)
        if m:
            out["resale"] = round(float(m.group(1)), 2)
    return out


def _stamp() -> tuple[int, int, int]:
    return (_mtime(OUTBOX), _size(OUTBOX), _mtime(CACHE))


def _load_cache() -> dict[str, dict[str, Any]]:
    try:
        d = json.loads(CACHE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return {str(k): v for k, v in d.items() if isinstance(v, dict)}
    except (OSError, ValueError):
        pass
    return {}


def _save_cache(idx: dict[str, dict[str, Any]]) -> None:
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE)
    except OSError:
        pass


def _ingest_outbox(idx: dict[str, dict[str, Any]]) -> None:
    if not OUTBOX.exists():
        return
    try:
        lines = OUTBOX.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        meta = rec.get("meta") if isinstance(rec, dict) else None
        payload = rec.get("payload") if isinstance(rec, dict) else None
        if not isinstance(meta, dict):
            continue
        lid = str(meta.get("id") or "")
        if not lid and meta.get("url"):
            m = _ITEM_URL.search(str(meta.get("url") or ""))
            lid = m.group(1) if m else ""
        if not lid:
            continue
        card = dict(idx.get(lid) or {})
        for k in ("title", "model", "price", "all_in", "profit", "verdict", "url", "kind", "fast_seller"):
            if meta.get(k) not in (None, ""):
                card[k] = meta[k]
        if isinstance(payload, dict):
            embeds = payload.get("embeds") or []
            if embeds and isinstance(embeds[0], dict):
                card.update({k: v for k, v in _from_embed(embeds[0]).items() if v not in (None, "")})
        if card:
            card["id"] = lid
            idx[lid] = card


def index(force: bool = False) -> dict[str, dict[str, Any]]:
    global _index, _index_stamp
    st = _stamp()
    if not force and _index is not None and _index_stamp == st:
        return _index
    idx = _load_cache()
    _ingest_outbox(idx)
    _index = idx
    _index_stamp = st
    # Persist newly found photos so they survive outbox rotation.
    _save_cache(idx)
    return idx


def money(v: Any) -> float | None:
    if v in (None, ""):
        return None
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def verdict_kind(verdict: str, *, bundle: bool = False) -> str:
    v = str(verdict or "").strip().upper()
    if bundle or "BUNDLE" in v:
        return "bundle"
    if "INSTABUY" in v:
        return "instabuy"
    if v.startswith("OFFER") or " OFFER" in v or v.startswith("🟠"):
        return "offer"
    if "UNCERTAIN" in v or "CHECK MODEL" in v or v.startswith("CHECK") or v == "CHECK":
        return "uncertain"
    if v.startswith("BUY") or v in {"APPROVED", "CLOTHING"} or v.startswith("🟢"):
        return "buy"
    return "other" if v else ""


def badges(row: dict[str, Any]) -> list[dict[str, str]]:
    """Colour-coded badges matching the Discord post labels."""
    v = str(row.get("verdict") or "")
    kind = verdict_kind(v, bundle=bool(row.get("bundle")))
    out: list[dict[str, str]] = []
    label = {
        "instabuy": "INSTABUY",
        "buy": "BUY",
        "bundle": "BUNDLE",
        "offer": (v.split("(")[0].strip() or "OFFER") if kind == "offer" else "OFFER",
        "uncertain": "UNCERTAIN" if "UNCERTAIN" in v.upper() else "CHECK",
        "other": v.split("(")[0].strip()[:24] or "CHECK",
    }.get(kind, "")
    if kind == "uncertain" and "UNCERTAIN" not in v.upper() and "CHECK" not in v.upper():
        label = "CHECK"
    if kind and label:
        out.append({"id": kind if kind != "other" else "uncertain", "label": label})
    if row.get("fast_seller"):
        out.append({"id": "fast", "label": "⚡ fast seller"})
    if row.get("misnamed") or row.get("check_model") or "CHECK MODEL" in v.upper() or "misnamed" in v.lower():
        out.append({"id": "misnamed", "label": "🔎 misnamed" if row.get("misnamed") else "🔎 check model"})
    if row.get("check_condition"):
        out.append({"id": "condition", "label": "⚠️ check condition"})
    # de-dupe labels
    seen: set[str] = set()
    uniq = []
    for b in out:
        if b["label"] in seen:
            continue
        seen.add(b["label"])
        uniq.append(b)
    return uniq


def enrich(row: dict[str, Any]) -> dict[str, Any]:
    """Fill photo, size, condition, resale, ROI and badges on a find or tracker item."""
    out = dict(row)
    lid = str(out.get("id") or out.get("listing_id") or "")
    if not lid and out.get("url"):
        m = _ITEM_URL.search(str(out.get("url") or ""))
        lid = m.group(1) if m else ""
    card = index().get(lid) or {}
    if card:
        for k in ("photo", "size", "condition", "colour", "model", "fast_seller",
                  "check_model", "check_condition", "misnamed", "bundle", "resale"):
            if not out.get(k) and card.get(k) not in (None, ""):
                out[k] = card[k]
        for k in ("price", "all_in", "profit"):
            if out.get(k) in (None, "") and card.get(k) not in (None, ""):
                out[k] = card[k]
        if not out.get("verdict") and card.get("verdict"):
            out["verdict"] = card["verdict"]
    all_in = money(out.get("all_in") if out.get("all_in") not in (None, "") else out.get("paid_all_in"))
    profit = money(out.get("profit") if out.get("profit") not in (None, "") else out.get("expected_profit"))
    resale = money(out.get("resale") or out.get("est_resale"))
    if resale is None and all_in is not None and profit is not None:
        resale = round(all_in + profit, 2)
    roi = money(out.get("roi"))
    if roi is None and all_in and profit is not None and all_in != 0:
        roi = round(profit / all_in, 4)
    out["resale"] = resale
    out["roi"] = roi
    if all_in is not None:
        out["all_in"] = all_in
    if profit is not None and out.get("profit") in (None, ""):
        out["profit"] = profit
    out["badges"] = badges(out)
    # Persist a photo we just discovered.
    if lid and out.get("photo") and not (card.get("photo")):
        idx = index()
        slot = dict(idx.get(lid) or {})
        slot["photo"] = out["photo"]
        slot["id"] = lid
        idx[lid] = slot
        _save_cache(idx)
    return out


def photo_for(listing_id: str) -> str:
    lid = str(listing_id or "").strip()
    if not lid:
        return ""
    return str((index().get(lid) or {}).get("photo") or "")
