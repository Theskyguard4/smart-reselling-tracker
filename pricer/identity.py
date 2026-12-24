"""Who is this shoe, exactly? Style code, model, named colourway and UK size.

Never guesses: an item is priceable only with a style code, or a model plus a
*named* colourway (a word that is not just a basic colour) plus a UK size.
Everything else is CHECK, with the reason and what the user needs to send.
"""
from __future__ import annotations

import re
from typing import Any

# Style codes. Adidas: two letters + four digits (BD7632, IG1969). Nike/Jordan:
# AA1234-100 (also written without the dash). New Balance: U9060ABC / M2002RXX /
# BB550XX / MR530XX. Asics: 1201A789-020. Salomon: L4108660x / L41252900.
CODE_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("nike", re.compile(r"\b([A-Z]{2}\d{4})[\s-]?(\d{3})\b")),
    ("nike_old", re.compile(r"\b(\d{6})[\s-](\d{3})\b")),
    ("asics", re.compile(r"\b(1[0-2]\d{2}[A-Z]\d{3})[\s-](\d{3})\b")),
    ("salomon", re.compile(r"\b(L4\d{6,7})\b")),
    ("nb", re.compile(r"\b((?:U|M|ML|MR|BB|W|WL|GC|PC|CM|MS|UXC|GW|WS)(?:9060|2002R|1906R|530|550|574|327|990|991|992|993|1000|860|57/40|5740)[A-Z0-9]{1,4})\b")),
    ("adidas", re.compile(r"\b([A-Z]{2}\d{4})\b")),
]
# Two-letter prefixes that look like Adidas codes but are not (sizes, years).
NOT_CODES = {"UK", "EU", "US", "SZ", "CM", "MM", "GB", "PO", "RT"}

BASIC_COLOURS = {
    "black", "white", "grey", "gray", "blue", "red", "green", "pink", "purple", "yellow", "orange",
    "brown", "navy", "cream", "beige", "gum", "light", "dark", "silver", "gold", "multi", "multicolour",
    "off", "tan", "suede", "leather", "and", "with", "stripes", "stripe", "white/", "core", "cloud",
    "triple", "all", "mint", "khaki", "olive", "burgundy", "maroon", "lilac", "teal", "sky", "baby",
    "pale", "bright", "neon", "volt", "royal", "/", "colourway", "colour", "color", "low", "high", "top",
}
NOISE_WORDS = {
    "uk", "eu", "us", "size", "mens", "men's", "womens", "women's", "trainers", "trainer", "shoes",
    "shoe", "sneakers", "adidas", "nike", "new", "balance", "originals", "the", "a", "in", "check",
    "was", "tbc", "model", "pair", "from", "bundle", "seller",
}


def norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def extract_codes(text: str) -> list[str]:
    """All style codes in text, normalised (DZ5485-106, BD7632, U9060EEE)."""
    t = str(text or "").upper()
    out: list[str] = []
    taken: list[tuple[int, int]] = []
    for kind, rx in CODE_PATTERNS:
        for m in rx.finditer(t):
            if any(a <= m.start() < b for a, b in taken):
                continue
            if kind in ("nike", "nike_old", "asics"):
                code = f"{m.group(1)}-{m.group(2)}"
            else:
                code = m.group(1)
            if kind == "adidas" and code[:2] in NOT_CODES:
                continue
            if kind == "nike" and m.group(1)[:2] in NOT_CODES:
                continue
            taken.append((m.start(), m.end()))
            if code not in out:
                out.append(code)
    return out


def code_in_text(code: str, text: str) -> bool:
    if not code:
        return False
    t = re.sub(r"[\s\-_/]", "", str(text or "").upper())
    return re.sub(r"[\s\-_/]", "", code.upper()) in t


_SIZE_RES = [
    re.compile(r"\buk\s*:?\s*(\d{1,2}(?:\.5|\s?½)?)\b", re.I),
    re.compile(r"\bsize\s*:?\s*(?:uk\s*)?(\d{1,2}(?:\.5|\s?½)?)\b(?!\s*(?:us|eu))", re.I),
    re.compile(r"\b(\d{1,2}(?:\.5)?)\s*uk\b", re.I),
]
KIDS_RE = re.compile(r"\b(kids?|junior|juniors|jnr|child(?:ren)?|infants?|toddlers?|youth|gs|ps|td|baby)\b|\b\d{1,2}(?:\.5)?\s?c\b", re.I)


def uk_size(text: Any) -> float | None:
    s = str(text or "")
    for rx in _SIZE_RES:
        m = rx.search(s)
        if m:
            v = m.group(1).replace("½", ".5").replace(" ", "")
            try:
                f = float(v)
            except ValueError:
                continue
            if 1 <= f <= 15:
                return f
    return None


def all_uk_sizes(text: Any) -> set[float]:
    s = str(text or "")
    out: set[float] = set()
    for rx in _SIZE_RES:
        for m in rx.finditer(s):
            try:
                f = float(m.group(1).replace("½", ".5").replace(" ", ""))
            except ValueError:
                continue
            if 1 <= f <= 15:
                out.add(f)
    return out


def colour_tokens(text: Any) -> list[str]:
    toks = re.split(r"[\s/,&+\-()]+", str(text or "").lower())
    return [t.strip("'\".") for t in toks if t.strip("'\".")]


def distinctive_colour_words(colour: str, title: str = "", model: str = "") -> list[str]:
    """Named-colourway words (Panda, Royal Toe, Psychic, Platinum...) that are not basic colours."""
    model_toks = set(colour_tokens(model))
    words = []
    for t in colour_tokens(colour):
        if t in BASIC_COLOURS or t in NOISE_WORDS or t in model_toks or t.isdigit() or len(t) < 3:
            continue
        if t not in words:
            words.append(t)
    # Quoted nicknames in the title ('Panda', 'Black Toe Reimagined')
    for q in re.findall(r"[\"'‘’“”]([A-Za-z][A-Za-z \-]{2,40})[\"'‘’“”]", str(title or "")):
        for t in colour_tokens(q):
            if t not in BASIC_COLOURS and t not in NOISE_WORDS and len(t) >= 3 and t not in words:
                words.append(t)
    return words


MODEL_KEYS = [
    # (regex on model/title, canonical model, tokens a comp title must contain)
    (r"handball\s*spezial|\bspezial", "Adidas Handball Spezial", [r"spezial"]),
    (r"\bsamba", "Adidas Samba", [r"samba"]),
    (r"\bgazelle", "Adidas Gazelle", [r"gazelle"]),
    (r"\bcampus", "Adidas Campus", [r"campus"]),
    (r"\b9060\b", "New Balance 9060", [r"9060"]),
    (r"\b2002\s*r\b", "New Balance 2002R", [r"2002\s*r"]),
    (r"\b1906\s*r\b", "New Balance 1906R", [r"1906"]),
    (r"\b530\b", "New Balance 530", [r"\b530\b"]),
    (r"\b550\b", "New Balance 550", [r"\b550\b"]),
    (r"xt[\s-]*6", "Salomon XT-6", [r"xt[\s-]*6"]),
    (r"jordan\s*1\s*low|aj1\s*low", "Air Jordan 1 Low", [r"(jordan|aj)\s*1", r"\blow\b"]),
    (r"jordan\s*1\s*high\s*zoom|zoom\s*cmft", "Air Jordan 1 High Zoom CMFT", [r"(jordan|aj)\s*1", r"zoom"]),
    (r"jordan\s*1\s*(high|retro high)|aj1\s*high", "Air Jordan 1 High", [r"(jordan|aj)\s*1", r"\bhigh\b"]),
    (r"jordan\s*11", "Air Jordan 11", [r"(jordan|aj)\s*11"]),
    (r"air\s*max\s*plus|\btn\b", "Nike Air Max Plus TN", [r"air\s*max\s*plus|\btn\b"]),
    (r"air\s*max\s*2090", "Nike Air Max 2090", [r"2090"]),
    (r"air\s*max\s*97", "Nike Air Max 97", [r"air\s*max\s*97|\bam97\b"]),
    (r"air\s*max\s*95", "Nike Air Max 95", [r"air\s*max\s*95|\bam95\b"]),
    (r"air\s*max\s*90", "Nike Air Max 90", [r"air\s*max\s*90"]),
    (r"\bdunk\s*low", "Nike Dunk Low", [r"dunk", r"\blow\b"]),
    (r"p[\s-]*6000", "Nike P-6000", [r"p[\s-]*6000"]),
]
VAGUE_MODEL_RE = re.compile(r"\b(tbc|confirm|unknown|not named|model\s*tbc|\?)\b|^\s*trainers?\b", re.I)


MODEL_GENERIC = {"og", "retro", "high", "low", "mid", "women's", "womens", "men's", "mens", "air", "max", "jordan",
                 "nike", "adidas", "new", "balance", "originals", "handball", "spezial", "spezials", "trainers",
                 "confirm", "tbc", "vs", "check", "the", "plus", "tn", "zoom", "cmft", "sb", "premium", "prm",
                 # sub-models / materials, not colourways
                 "expanse", "gore", "tex", "gtx", "next", "advanced", "light", "lux", "suede", "leather"}


def model_nickname(model_field: str, canonical: str) -> list[str]:
    """Colourway nickname written into the Model column ('Royal Toe', 'Black Toe Reimagined', 'Panda')."""
    if not model_field or VAGUE_MODEL_RE.search(model_field):
        return []
    canon = set(colour_tokens(canonical))
    words = [w for w in colour_tokens(re.sub(r"\(.*?\)", "", model_field))
             if w not in canon and w not in MODEL_GENERIC and not re.search(r"\d", w) and len(w) >= 3]
    if not words or all(w in BASIC_COLOURS for w in words):
        return []
    return words


def title_colourway(title: str, model: str) -> tuple[list[str], str]:
    """Named colourway from a title like 'Nike Air Max 97 White Metallic Silver, UK 6'.
    Only when the leftover words are all colours / nicknames (no seller names, no notes)."""
    t = re.split(r"[|(]", title)[0].split(",")[0]
    model_toks = set(colour_tokens(model)) | {"air", "max", "jordan", "retro", "og", "high", "low", "mid", "handball", "spezial", "spezials"}
    rest = [w for w in colour_tokens(t) if w not in NOISE_WORDS and w not in model_toks and not re.search(r"\d", w)]
    if not rest or not any(w in BASIC_COLOURS for w in rest):
        return [], ""
    named = [w for w in rest if w not in BASIC_COLOURS and len(w) >= 3]
    if len(named) > 3:
        return [], ""
    return named, " ".join(rest)


def canonical_model(*texts: str) -> tuple[str, list[str]]:
    blob = " ".join(str(t or "") for t in texts)
    for rx, name, toks in MODEL_KEYS:
        if re.search(rx, blob, re.I):
            return name, toks
    return "", []


def identify(item: dict[str, Any]) -> dict[str, Any]:
    """Return identity dict with status OK (code/named) or CHECK and reasons."""
    title = norm(item.get("title"))
    model_field = norm(item.get("model"))
    colour = norm(item.get("colour"))
    blob = " | ".join(norm(item.get(k)) for k in ("style_code", "title", "listing_title", "model", "colour", "description"))
    codes = []
    if item.get("style_code"):
        codes = extract_codes(str(item["style_code"])) or [str(item["style_code"]).upper().strip()]
    if not codes:
        codes = extract_codes(" ".join(norm(item.get(k)) for k in ("title", "listing_title", "model", "colour")))
    model, model_toks = canonical_model(model_field, title, item.get("listing_title", ""))
    size = None
    for k in ("size", "title", "listing_title"):
        size = uk_size(item.get(k)) if k != "size" else (uk_size("UK " + str(item.get(k) or "").replace("UK", "")) if re.search(r"\d", str(item.get(k) or "")) else None)
        if size:
            break
    kids = bool(KIDS_RE.search(title)) or bool(re.search(r"\b(GS|PS|TD|BP)\b", title))
    named = distinctive_colour_words(colour, title + " " + model_field, model_field)
    nick = model_nickname(model_field, model)
    for w in nick:
        if w not in named:
            named.append(w)
    colour_src = colour
    if not named and not colour:
        for t in (item.get("listing_title"), title):
            if t:
                named, colour_src = title_colourway(norm(t), model_field + " " + model)
                if colour_src:
                    break
    reasons: list[str] = []
    warnings: list[str] = []
    if re.search(r"\bCHECK\b", title):
        warnings.append("sheet title is marked CHECK — confirm the pair before relying on this price")
    if not model or VAGUE_MODEL_RE.search(model_field or "") and not codes:
        reasons.append("model not confirmed")
    if size is None:
        reasons.append("UK size unknown")
    if len(codes) > 1:
        reasons.append(f"several style codes in the text ({', '.join(codes[:3])})")
    key = ""
    basis = ""
    if len(codes) == 1:
        key, basis = codes[0], "style_code"
    elif named and model:
        key, basis = " ".join(named), "named_colourway"
    else:
        reasons.append("colourway not specific (no style code, only basic colours)" if colour else "colourway unknown")
    status = "OK" if not reasons else "CHECK"
    candidates: list[str] = []
    if status == "CHECK" and not model:
        try:
            import model_id  # finder's text ID, same "check model" behaviour
            r = model_id.text_identify(title, str(item.get("description") or ""))
            if r.get("model"):
                candidates.append(r["model"])
        except Exception:
            pass
    ask = []
    if "UK size unknown" in reasons:
        ask.append("the UK size (tongue label)")
    if any("colourway" in r or "style code" in r for r in reasons) or "model not confirmed" in reasons:
        ask.append("the style code from the tongue label or box (e.g. BD7632), or a clear photo of the label")
    return {
        "status": status,
        "model": model,
        "model_tokens": model_toks,
        "style_code": key if basis == "style_code" else "",
        "colour_words": named,
        "nickname": nick,
        "colour_query": " ".join(t for t in colour_tokens(colour_src) if t not in NOISE_WORDS),
        "colourway_key": key,
        "basis": basis,
        "size": size,
        "kids": kids,
        "reasons": reasons,
        "warnings": warnings,
        "ask": ask,
        "candidates": [c + " (check model)" for c in candidates],
    }
