"""CLI: python -m pricer {price|offer|queries|import-comps|status}

Advice only. Never lists, messages buyers/sellers or buys. Prints no secrets.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pricer import ebay, engine  # noqa: E402


def _fmt_item(r: dict) -> str:
    lines = [f"{r['sku'] or '(no SKU)'}  {r['title'][:70]}", f"  {r['status']}: {r.get('headline', '')}"]
    st, rec = r.get("stats") or {}, r.get("rec") or {}
    if st.get("n"):
        lines.append(f"  comps: {st['n']} used ({st['n_exact']} exact size, effective {st['effective_n']}), "
                     f"sold {st.get('date_from') or '?'} to {st.get('date_to') or '?'}; median £{st['median']:.2f}, "
                     f"IQR £{st['p25']:.2f}–£{st['p75']:.2f}; trend {st['trend'].get('label')}")
    if r.get("excluded"):
        lines.append("  excluded: " + ", ".join(f"{k} {v}" for k, v in sorted(r["excluded"].items(), key=lambda x: -x[1])))
    if rec:
        lines.append(f"  {rec['condition_note']}")
        for x in rec["profit_rows"]:
            lines.append(f"    {x['label']:<30} £{x['price']:>6.2f}  net £{x['net']:>6.2f}  profit £{x['profit']:>6.2f}")
        if rec["staleness"].get("action"):
            lines.append(f"  staleness: {rec['staleness']['action']}")
        for n in rec["notes"]:
            lines.append(f"  note: {n}")
    for w in r.get("warnings", []):
        lines.append(f"  warning: {w}")
    if r.get("ask"):
        lines.append(f"  ask: {r['ask']}")
    if r["identity"].get("candidates"):
        lines.append("  candidates: " + ", ".join(r["identity"]["candidates"]))
    for s in r.get("sources", []):
        lines.append(f"  source: {s['source']} q='{s['query']}' results={s['raw_results']}"
                     + (" (cache)" if s["from_cache"] else "") + (f" — {s['reason']}" if s["reason"] else ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pricer", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("price", help="price current stock and write data/pricer_report.json/.csv")
    p.add_argument("--sku", action="append", help="only these SKUs (repeatable)")
    p.add_argument("--fetch", action="store_true", help="allow polite eBay requests (default: cache only)")
    p.add_argument("--sheet-csv", help="Inventory tab CSV snapshot to merge over tracker.json")
    p.add_argument("--incoming", action="store_true", help="also price pairs not arrived yet")
    p.add_argument("--out", help="folder for the JSON/CSV report (default data/)")
    p.add_argument("--json", action="store_true", help="print the full JSON")
    o = sub.add_parser("offer", help="ACCEPT / COUNTER / DECLINE for a buyer offer (advice only)")
    o.add_argument("--item", default="", help="SKU, e.g. RT-0030")
    o.add_argument("--amount", type=float, required=True)
    o.add_argument("--list", dest="list_price", type=float, help="current list price (from the offer email)")
    o.add_argument("--cost", type=float, help="override cost")
    o.add_argument("--title", default="", help="listing title when there is no SKU match (e.g. from the offer email)")
    o.add_argument("--listing-id", default="")
    o.add_argument("--sheet-csv")
    o.add_argument("--fetch", action="store_true")
    o.add_argument("--json", action="store_true")
    q = sub.add_parser("queries", help="exact eBay sold URLs per item (for a browser collection)")
    q.add_argument("--sheet-csv")
    q.add_argument("--incoming", action="store_true")
    q.add_argument("--title", action="append", help="also show the query for a listing title (e.g. from an offer email)")
    q.add_argument("--json", action="store_true", help="print a JSON template for a browser collection (import-comps format)")
    i = sub.add_parser("import-comps", help="import browser-collected eBay sold comps JSON")
    i.add_argument("file")
    b = sub.add_parser("build-pool", help="merge browser sweep files (title+price) into data/pricer_pool.json")
    b.add_argument("files", nargs="+")
    sub.add_parser("status", help="back-off / cache status")
    a = ap.parse_args(argv)

    if a.cmd == "price":
        rep = engine.price_all(a.sheet_csv, allow_network=a.fetch, include_incoming=a.incoming, skus=a.sku,
                               out_dir=Path(a.out) if a.out else None)
        if a.json:
            print(json.dumps(rep, ensure_ascii=False, indent=1))
        else:
            for r in rep["items"]:
                print(_fmt_item(r))
                print()
            print(f"Counts: {rep['counts']}  eBay requests: {rep['ebay_requests']}" + (f"  blocked: {rep['blocked']}" if rep["blocked"] else ""))
            d = Path(a.out) if a.out else engine.DATA
            print(f"Report: {d / engine.REPORT_JSON.name} and {d / engine.REPORT_CSV.name}")
        return 0
    if a.cmd == "offer":
        item = None
        if a.item or a.listing_id:
            item = engine.find_item(a.item, listing_id=a.listing_id, sheet_csv=a.sheet_csv)
            if item is None and a.item and not a.title:
                print(json.dumps({"ok": False, "verdict": "CHECK", "line": f"CHECK — no tracker item {a.item}"}) if a.json else f"CHECK — no tracker item {a.item}")
                return 2
        r = engine.advise_offer(a.amount, item, title=a.title, list_price=a.list_price, cost=a.cost,
                                allow_network=a.fetch, sheet_csv=a.sheet_csv, sku=a.item)
        print(json.dumps(r, ensure_ascii=False, indent=1) if a.json else r["line"])
        return 0
    if a.cmd == "queries":
        from pricer import identity
        pool = engine.load_items(a.sheet_csv, a.incoming) + [{"sku": "", "title": t, "stage": "listed"} for t in (a.title or [])]
        tmpl = []
        for it in pool:
            ident = identity.identify(it)
            qs = engine.queries_for(ident, it)
            for x in qs:
                tmpl.append({"sku": it.get("sku", ""), "query": x["query"], "url": x["url"], "used_only": x["used_only"],
                             "collected_at": "", "items": []})
                if not a.json:
                    print(f"{it.get('sku') or '(title)'}\t{x['query']}\t{x['url']}")
            if not qs and not a.json:
                print(f"{it.get('sku') or '(title)'}\tCHECK\t{'; '.join(ident['reasons'])}")
        if a.json:
            print(json.dumps({"note": "Fill items with {title, price, sold_date, url, condition} from each eBay sold page, then: python -m pricer import-comps FILE", "queries": tmpl}, indent=1))
        return 0
    if a.cmd == "import-comps":
        print(json.dumps(ebay.import_comps(a.file)))
        return 0
    if a.cmd == "build-pool":
        print(json.dumps(ebay.build_pool_from_sweeps([Path(f) for f in a.files])))
        return 0
    if a.cmd == "status":
        st = ebay.backoff_state()
        n = len(list(ebay.CACHE_DIR.glob("*.json"))) if ebay.CACHE_DIR.exists() else 0
        print(json.dumps({"backoff": {k: v for k, v in st.items() if k != "until_ts"}, "cached_queries": n}))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
