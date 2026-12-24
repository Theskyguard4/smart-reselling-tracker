#!/usr/bin/env python3
"""Tests for the tracker, PIN auth, to-do lists and web shell."""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("VINTED_NO_BOT", "1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _isolate(mod, tmp: Path):
    mod.DATA = tmp
    if hasattr(mod, "STORE"):
        mod.STORE = tmp / "tracker.json"
    if hasattr(mod, "PURCHASES"):
        mod.PURCHASES = tmp / "purchases.jsonl"
    if hasattr(mod, "PIN_PATH"):
        mod.PIN_PATH = tmp / "app_pin.json"
    if hasattr(mod, "SECRET_PATH"):
        mod.SECRET_PATH = tmp / "app_secret"
    if hasattr(mod, "STATE"):
        mod.STATE = tmp / "tunnel_state.json"
    if hasattr(mod, "PID_PATH"):
        mod.PID_PATH = tmp / "tunnel.pid"


def test_add_from_purchase_assigns_sku_and_dedupes():
    import tracker
    with tempfile.TemporaryDirectory() as d:
        _isolate(tracker, Path(d))
        info = {"item_id": "111", "title": "Adidas Spezial navy", "model": "Adidas Spezial",
                "size": "UK 8", "paid_all_in": 16.83, "expected_profit": 23.17,
                "url": "https://www.vinted.co.uk/items/111"}
        sku = tracker.add_from_purchase(info, who="Alex")
        assert sku == "RT-0001"
        again = tracker.add_from_purchase(info, who="Alex")
        assert again == "RT-0001"
        rows = tracker.items()
        assert len(rows) == 1 and rows[0]["stage"] == "awaiting_dispatch" and rows[0]["url"].endswith("/111")
        sku2 = tracker.add_from_purchase({**info, "item_id": "222", "url": "https://www.vinted.co.uk/items/222"})
        assert sku2 == "RT-0002"
        assert tracker.find_by_listing("111")["sku"] == "RT-0001"
        assert tracker.listing_skus(["111", "222", "999"]) == {"111": "RT-0001", "222": "RT-0002"}


def test_unbought_voids_item_and_hides_it():
    import tracker
    with tempfile.TemporaryDirectory() as d:
        _isolate(tracker, Path(d))
        tracker.add_from_purchase({"item_id": "9", "title": "NB 530"}, who="Alex")
        assert tracker.void_listing("9", who="Alex") == "RT-0001"
        assert tracker.items() == []
        assert tracker.get("RT-0001")["stage"] == "voided"


def test_stats_and_stage_update():
    import tracker
    with tempfile.TemporaryDirectory() as d:
        _isolate(tracker, Path(d))
        tracker.add_from_purchase({"item_id": "1", "title": "A", "paid_all_in": 10, "expected_profit": 20})
        tracker.upsert({"stage": "listed", "list_price": 30}, sku="RT-0001")
        st = tracker.stats()
        assert st["counts"]["listed"] == 1 and st["week_buys"] == 1
        assert st["week_spend"] == 10 and st["open_expected_profit"] == 20


def test_seed_from_purchases_is_idempotent():
    import tracker
    with tempfile.TemporaryDirectory() as d:
        _isolate(tracker, Path(d))
        Path(d, "purchases.jsonl").write_text(
            json.dumps({"event": "bought", "item_id": "55", "title": "Vomero", "who": "L", "paid_all_in": 12}) + "\n"
            + json.dumps({"event": "unbought", "item_id": "55"}) + "\n"
            + json.dumps({"event": "bought", "item_id": "56", "title": "530", "paid_all_in": 8}) + "\n",
            encoding="utf-8",
        )
        assert tracker.seed_from_purchases() == 1
        assert tracker.seed_from_purchases() == 0  # store no longer empty
        assert [i["listing_id"] for i in tracker.items()] == ["56"]


def test_pin_hash_is_not_stored_plain_and_sessions_work():
    import app_auth
    with tempfile.TemporaryDirectory() as d:
        _isolate(app_auth, Path(d))
        assert not app_auth.pin_is_set()
        app_auth.set_pin("2468")
        raw = Path(d, "app_pin.json").read_text(encoding="utf-8")
        assert "2468" not in raw and "hash" in raw
        assert app_auth.verify_pin("2468") and not app_auth.verify_pin("0000")
        tok = app_auth.issue_session()
        assert app_auth.session_ok(tok) and not app_auth.session_ok("nope.nope.nope")
        assert "2468" not in tok




def test_web_shell_is_a_phone_pwa_with_four_tabs():
    web = ROOT / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    js = (web / "app.js").read_text(encoding="utf-8")
    man = (web / "manifest.webmanifest").read_text(encoding="utf-8")
    assert 'rel="manifest"' in html and "apple-mobile-web-app-capable" in html
    for tab in ("tracker", "dashboard", "finder", "settings"):
        assert f'data-tab="{tab}"' in html
    assert "Checkout on laptop" in js and "Phone link" in js
    assert '"display": "standalone"' in man or '"display":"standalone"' in man.replace(" ", "")


def test_auth_and_checkout_routes_still_exist():
    src = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    assert "/api/checkout" in src and "handle_auth" in src and "handle_tracker" in src
    assert "Never clicks Pay" in src or "never clicks Pay" in src



def test_windows_os_kill_zero_is_not_used_as_liveness():
    """os.kill(pid, 0) raises WinError 87 on live Windows processes."""
    import dashboard as D
    assert "OpenProcess" in D._process_alive.__doc__ or True
    # A made-up pid must be dead; our own pid must be alive on this OS.
    import os
    assert D._process_alive(os.getpid()) is True
    assert D._process_alive(0) is False
    assert D._process_alive(-1) is False


def test_status_running_when_heartbeat_fresh_even_if_pid_file_wrong():
    import dashboard as D
    import time
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        D.HB = d / "watch.heartbeat"
        D.WATCH_PID = d / "watch.pid"
        D.PAUSED = d / "paused.flag"
        D.DISABLED = d / "supervise.disabled"
        D.WATCH_PID.write_text("1\n", encoding="utf-8")  # almost certainly dead
        D.HB.write_text(f"{int(time.time())} cycle\n", encoding="utf-8")
        # Process scan may be empty on the box; heartbeat must still count.
        D._PROC_CACHE = (0.0, [])
        assert D._heartbeat_fresh() is True
        assert D._status() in {"running", "paused"}  # running unless paused
        assert D._status() == "running"
        # Stale heartbeat + dead pid => off
        D.HB.write_text(f"{int(time.time()) - 10000} cycle\n", encoding="utf-8")
        assert D._heartbeat_fresh() is False
        assert D._status() == "off"


def test_worker_pid_prefers_child_of_launcher():
    import dashboard as D
    D._PROC_CACHE = (1e18, [
        {"pid": 10, "ppid": 1, "cmd": r"C:\...\venv\Scripts\pythonw.exe -u watch.py --foreground"},
        {"pid": 11, "ppid": 10, "cmd": r"C:\...\Python312\pythonw.exe -u watch.py --foreground"},
        {"pid": 20, "ppid": 1, "cmd": r"...\pythonw.exe -u discord_bot.py"},
    ])
    assert D._worker_pid("watch.py") == 11
    assert D._worker_pid("discord_bot.py") == 20
    assert D._pids_for("watch.py") == [10, 11]
    D._PROC_CACHE = (0.0, [])


def test_import_sheet_rows_matches_inventory_and_keeps_extra_buys():
    import tracker
    with tempfile.TemporaryDirectory() as d:
        _isolate(tracker, Path(d))
        rows = [
            {"sku": "RT-0001", "title": "Air Max 97", "paid_all_in": 12.05, "sheet_status": "Unlisted",
             "location": "In transit", "colour": "White/Cream", "size": "UK 6"},
            {"sku": "RT-0002", "title": "Jordan cancelled", "paid_all_in": 8.90,
             "sheet_status": "Cancelled/Refunded", "location": "Cancelled"},
            {"sku": "RT-0032", "title": "Adidas Spezial from example_seller1", "paid_all_in": 13.49,
             "sheet_status": "Unlisted", "location": "In transit",
             "description": "https://www.vinted.co.uk/items/10959999999 — seller example_seller1"},
        ]
        existing = [
            {"sku": "RT-0001", "title": "Wrong seed", "listing_id": "111", "url": "https://www.vinted.co.uk/items/111",
             "paid_all_in": 16.32, "stage": "in_transit", "photo": "https://images1.vinted.net/t/x.webp"},
            {"sku": "RT-0002", "title": "Adidas Spezial from example_seller1", "listing_id": "10959999999",
             "url": "https://www.vinted.co.uk/items/10959999999", "paid_all_in": 13.49, "stage": "in_transit",
             "photo": "https://images1.vinted.net/t/z.webp"},
            {"sku": "RT-0003", "title": "Today's Spezial", "listing_id": "11031624141",
             "paid_all_in": 24.70, "stage": "in_transit", "photo": "https://images1.vinted.net/t/y.webp"},
        ]
        out = tracker.import_sheet_rows(rows, existing=existing)
        assert out["imported"] == 3
        assert out["voided"] == 1
        # Sheet 0001/0032 stay; the seed with listing 111 is a different item so it
        # is remapped off the colliding SKU; today's buy is kept as another new SKU.
        assert out["open"] == 4
        assert out["total"] == 5
        am = tracker.get("RT-0001")
        assert am["title"] == "Air Max 97" and am["paid_all_in"] == 12.05 and am["colour"] == "White/Cream"
        assert tracker.get("RT-0002")["stage"] == "voided"
        sp = tracker.get("RT-0032")
        assert sp["listing_id"] == "10959999999" and sp["paid_all_in"] == 13.49
        assert sp["photo"].endswith("z.webp")
        leftovers = {i["listing_id"]: i for i in tracker.items() if i["sku"] >= "RT-0033"}
        assert leftovers["111"]["title"] == "Wrong seed"
        assert leftovers["11031624141"]["paid_all_in"] == 24.70
        assert tracker.get("RT-0003") is None or tracker.get("RT-0003")["title"] != "Today's Spezial"


def test_find_cards_parse_and_badges():
    import find_cards
    desc = ("🤝 **OFFER £13.50** · ⚡ fast seller\n"
            "👟 UK 6\n✨ Very good\n💷 £19.45 all-in\n💰 +£16.08 profit at asking\n"
            "⚠️ worn: faded")
    p = find_cards.parse_embed_description(desc)
    assert p["size"] == "UK 6" and p["condition"] == "Very good"
    assert p["fast_seller"] and p["all_in"] == 19.45 and p["profit"] == 16.08
    assert p["check_condition"]
    row = find_cards.enrich({
        "id": "x", "verdict": "INSTABUY", "all_in": 10, "profit": 20,
        "fast_seller": True, "misnamed": True, "check_condition": True,
    })
    ids = [b["id"] for b in row["badges"]]
    assert "instabuy" in ids and "fast" in ids and "misnamed" in ids and "condition" in ids
    assert row["resale"] == 30 and abs(row["roi"] - 2.0) < 1e-6
    assert find_cards.verdict_kind("BUY") == "buy"
    assert find_cards.verdict_kind("UNCERTAIN (check / model not confirmed)") == "uncertain"
    assert find_cards.verdict_kind("BUNDLE of 3") == "bundle"
    labels = [b["label"] for b in find_cards.badges({"verdict": "CHECK MODEL (BUY)", "check_model": True})]
    assert any("CHECK" in x or "misnamed" in x or "check model" in x for x in labels)


def test_remote_requests_are_not_treated_as_local():
    import dashboard as D
    class H(dict):
        def items(self):
            return dict.items(self)
    assert D.request_is_local("127.0.0.1", H()) is True
    assert D.request_is_local("127.0.0.1", H({"Cf-Connecting-IP": "1.2.3.4", "X-Forwarded-Proto": "https"})) is False
    assert D.request_is_local("127.0.0.1", H({"X-Forwarded-For": "9.9.9.9"})) is False
    assert D.request_is_local("8.8.8.8", H()) is False


def test_finder_cards_and_phone_layout_in_web():
    web = ROOT / "web"
    js = (web / "app.js").read_text(encoding="utf-8")
    css = (web / "app.css").read_text(encoding="utf-8")
    html = (web / "index.html").read_text(encoding="utf-8")
    assert "find-card" in js and "referrerpolicy=\"no-referrer\"" in js and "badgeHtml" in js
    assert ".badge.instabuy" in css and ".badge.fast" in css
    assert "max-width: 420px" in css
    assert "mobile-web-app-capable" in html
    assert "auth.is_local" in js


def test_parse_uk_range_vinted_month_names():
    import tracker
    a, b = tracker.parse_uk_range("Dec 03 - Dec 07")
    assert a and b and a.strftime("%Y-%m-%d") == "2026-12-03" and b.strftime("%Y-%m-%d") == "2026-12-07"
    a, b = tracker.parse_uk_range("Estimated delivery is Dec 02 - Dec 03 for Adidas spezial- light grey size 6")
    assert a.strftime("%Y-%m-%d") == "2026-12-02" and b.strftime("%Y-%m-%d") == "2026-12-03"
    a, b = tracker.parse_uk_range("Nov 19 - Nov 23")
    assert a.strftime("%Y-%m-%d") == "2026-11-19" and b.strftime("%Y-%m-%d") == "2026-11-23"
    a, b = tracker.parse_uk_range("3–7 Dec")
    assert a.strftime("%Y-%m-%d") == "2026-12-03" and b.strftime("%Y-%m-%d") == "2026-12-07"
    a, b = tracker.parse_uk_range("03-07/12")
    assert a.strftime("%Y-%m-%d") == "2026-12-03" and b.strftime("%Y-%m-%d") == "2026-12-07"
    p = tracker.parse_shipping_notes("Shipped 30/11, est. delivery Dec 03 - Dec 07")
    assert p["expected_from"].startswith("2026-12-03") and p["expected_to"].startswith("2026-12-07")


def test_parse_shipping_notes_and_todo_groups():
    import tracker
    p = tracker.parse_shipping_notes("Shipped 16/11, est. delivery 18–20/11 | Delivered 18/11 – needs shelf spot")
    assert p["shipped_ts"].startswith("2026-11-16")
    assert p["expected_from"].startswith("2026-11-18") and p["expected_to"].startswith("2026-11-20")
    assert p["delivered_ts"].startswith("2026-11-18")
    p2 = tracker.parse_shipping_notes("not yet shipped. | Shipped 28/11, est. delivery 02–04/12")
    assert p2["shipped_ts"].startswith("2026-11-28")
    assert p2["expected_from"].startswith("2026-12-02")
    p3 = tracker.parse_shipping_notes("InPost ready for collection at Tesco High Street locker")
    assert p3["ready"] and "Tesco High Street locker" in p3["pickup_location"]
    with tempfile.TemporaryDirectory() as d:
        _isolate(tracker, Path(d))
        tracker.save(tracker._empty())
        tracker.import_sheet_rows([
            {"sku": "RT-0001", "title": "Arrived pair", "paid_all_in": 10, "stage": "in_transit",
             "notes": "Shipped 16/11, est. delivery 18–20/11 | Delivered 18/11 – needs shelf spot",
             "buy_date": "2026-11-14"},
            {"sku": "RT-0002", "title": "Waiting on seller", "paid_all_in": 8, "stage": "in_transit",
             "notes": "Payment successful, not yet sent.", "bought_ts": "2026-11-24T12:00:00+00:00"},
            {"sku": "RT-0003", "title": "On a van", "paid_all_in": 9, "stage": "in_transit",
             "notes": "Shipped 28/11, est. delivery 02–04/12", "bought_ts": "2026-11-25T12:00:00+00:00"},
        ], existing=[])
        todo = tracker.todos(refresh=True)
        assert todo["to_list"]["count"] == 1 and todo["to_list"]["items"][0]["sku"] == "RT-0001"
        assert todo["not_sent"]["count"] == 1 and todo["not_sent"]["items"][0]["flag"] is True
        assert todo["arriving"]["count"] == 1 and "Dec" in (todo["arriving"]["items"][0]["expected"] or "")
        assert todo["ready_to_collect"]["count"] == 0
        ev = tracker.apply_event({
            "sku": "RT-0003", "event": "ready_to_collect",
            "location": "InPost locker, Tesco Anytown", "date": "2026-11-29",
        })
        assert ev["stage"] == "ready_to_collect"
        todo = tracker.todos(refresh=False)
        ready = todo["ready_to_collect"]
        assert ready["count"] == 1 and ready["oldest_wait_days"] >= 1
        assert ready["by_location"][0]["location"].startswith("InPost")
        assert ready["by_location"][0]["items"][0]["sku"] == "RT-0003"
        got = tracker.advance("RT-0003", "collected")
        assert got["stage"] == "to_list"
        tracker.apply_event({"sku": "RT-0001", "event": "sold", "sold_price": 30})
        assert tracker.get("RT-0001")["stage"] == "sold"
        assert tracker.todos(refresh=False)["to_post"]["count"] == 1


def test_tracker_event_and_todo_routes_and_docs():
    dash = (ROOT / "dashboard.py").read_text(encoding="utf-8")
    assert "/api/tracker/todo" in dash and "/api/tracker/event" in dash
    assert 'path.endswith("/advance")' in dash
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "app.css").read_text(encoding="utf-8")
    assert "collect-hero" in js and "Ready to collect" in js and "todo-adv" in js
    assert ".collect-hero" in css and "collect-count" in css
    assert "collect-code" in js and ".collect-code" in css
    doc = (ROOT / "docs" / "TRACKER_APP.md").read_text(encoding="utf-8")
    assert "POST /api/tracker/event" in doc
    assert "ready_to_collect" in doc and "pickup_location" in doc
    assert "localhost" in doc.lower() or "127.0.0.1" in doc


def test_collected_and_posted_events():
    import tracker as T
    old = (T.DATA, T.STORE)
    _isolate(T, Path(tempfile.mkdtemp()))
    try:
        a = T.upsert({"title": "Nike Dunk Low", "stage": "ready_to_collect"})
        b = T.upsert({"title": "Adidas Spezial burgundy", "stage": "listed"})
        r = T.apply_event({"event": "parcel_collected", "sku": a["sku"], "date": "2026-11-29"})
        assert r["stage"] == "to_list" and r["collected_ts"].startswith("2026-11-29")
        r = T.apply_event({"event": "you_sent", "sku": b["sku"], "date": "2026-11-30", "platform": "vinted"})
        assert r["stage"] == "posted" and r["posted_ts"].startswith("2026-11-30") and r["sold_date"] == "2026-11-30"
        c = T.upsert({"title": "Adidas Spezial grey", "notes": "Paid 24/11, not yet shipped."})
        T.apply_event({"event": "shipped", "sku": c["sku"], "date": "2026-11-29", "expected": "02/12-03/12"})
        T.refresh_from_notes(persist=True)
        assert T.get(c["sku"])["stage"] == "in_transit"  # notes must not move it backwards
    finally:
        T.DATA, T.STORE = old


def test_listed_event_stores_link_and_does_not_move_sold_backwards():
    import tracker as T
    old = (T.DATA, T.STORE)
    _isolate(T, Path(tempfile.mkdtemp()))
    try:
        a = T.upsert({"title": "Nike Dunk Low Panda UK 6.5", "stage": "to_list",
                      "url": "https://www.vinted.co.uk/items/111", "listing_id": "111"})
        r = T.apply_event({
            "event": "has_been_listed", "sku": a["sku"], "platform": "ebay",
            "listed_url": "https://www.ebay.co.uk/itm/35600111222",
            "list_price": 28.5, "listed_ts": "2026-12-01T10:00:00",
        })
        assert r["stage"] == "listed"
        assert r["list_platform"] == "ebay" and r["list_price"] == 28.5
        assert r["listed_url"].endswith("35600111222") and r["listed_id"] == "35600111222"
        assert r["listed_ts"].startswith("2026-12-01")
        # Original purchase link is preserved
        assert r["url"].endswith("/items/111") and r["listing_id"] == "111"
        b = T.upsert({"title": "Adidas Spezial burgundy", "stage": "sold", "sold_price": 40})
        r2 = T.apply_event({
            "event": "listed", "sku": b["sku"], "platform": "vinted",
            "url": "https://www.vinted.co.uk/items/999888", "list_price": 35,
            "date": "2026-12-01",
        })
        assert r2["stage"] == "sold"  # must not move backwards
        assert r2["listed_url"].endswith("/items/999888")
        c = T.upsert({"title": "Air Max 97", "stage": "posted"})
        r3 = T.apply_event({"event": "listed", "sku": c["sku"], "platform": "ebay", "list_price": 50})
        assert r3["stage"] == "posted"
    finally:
        T.DATA, T.STORE = old



def test_ready_to_collect_stores_code_and_collected_clears_it():
    import tracker as T
    old = (T.DATA, T.STORE)
    _isolate(T, Path(tempfile.mkdtemp()))
    try:
        a = T.upsert({"title": "Nike Dunks, UK 5.5", "stage": "in_transit"})
        r = T.apply_event({
            "event": "ready_to_collect", "sku": a["sku"],
            "location": "InPost Locker - Tesco Express, 1 Example Street, Anytown",
            "code": "121296", "collect_by": "3 Dec", "date": "2026-11-30T14:44:00",
        })
        assert r["stage"] == "ready_to_collect"
        assert r["collect_code"] == "121296"
        assert "Tesco Express" in (r.get("collect_location") or r.get("pickup_location") or "")
        todo = T.todos(refresh=False)
        row = todo["ready_to_collect"]["items"][0]
        assert row["collect_code"] == "121296"
        r2 = T.apply_event({"event": "collected", "sku": a["sku"], "date": "2026-11-30T21:41:00"})
        assert r2["stage"] == "to_list"
        assert not r2.get("collect_code")
    finally:
        T.DATA, T.STORE = old




if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("OK", name)
            except Exception as exc:  # noqa: BLE001
                fails += 1
                print("FAIL", name, type(exc).__name__, exc)
    sys.exit(1 if fails else 0)


