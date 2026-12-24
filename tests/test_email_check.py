#!/usr/bin/env python3
"""Classifier + unique-match tests for the email-check helper."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import email_check as E  # noqa: E402


def test_classifies_real_ebay_and_vinted_subjects():
    assert E.classify({
        "from": "eBay <ebay@ebay.com>",
        "subject": "🏷️ Ford Fiesta MK7... has been listed",
        "snippet": "Learn how to complete your sale.",
    }) == "listed"
    assert E.classify({
        "from": "eBay <ebay@ebay.com>",
        "subject": "Jordan 1 High Og Hyp... has been listed and is covered by Authenticity Guarantee",
        "snippet": "Valerie, your listing is live",
    }) == "listed"
    assert E.classify({
        "from": "eBay <ebay@ebay.com>",
        "subject": "✅ NIKE AIR JORDAN 1 HI... is live! 🛎️ Use your special offers to make more money!",
        "snippet": "eBay Your item has been listed! View listing Price: £70.00 Item #: 353198890461",
    }) == "listed"
    # Marketing / buyer-side must not count as listed
    assert E.classify({
        "from": "eBay <ebay@ebay.com>",
        "subject": "BMW E90 E91 SALOON… is listed by an experienced eBay seller, Alex",
        "snippet": "This seller has 99.8% positive feedback",
    }) is None
    assert E.classify({
        "from": "eBay <ebay@reply.ebay.co.uk>",
        "subject": "alex, it’s not the same without you ♥️",
        "snippet": "List again and turn past faves into golden sales.",
    }) is None
    assert E.classify({
        "from": "Team Vinted <no-reply@vinted.co.uk>",
        "subject": "Your offer was declined for Blue Adidas Spezials",
        "snippet": "You can still buy it at the listed price",
    }) is None
    assert E.classify({
        "from": "Team Vinted <no-reply@vinted.co.uk>",
        "subject": "Your item is now visible to buyers",
        "snippet": "Your listing is live",
    }) == "listed"
    assert E.classify({
        "from": "Team Vinted <no-reply@vinted.co.uk>",
        "subject": "Order update for Kids nike dunks size 5.5",
        "snippet": "Your order is ready at 24/7 InPost Locker - TESCO EXPRESS.",
    }) == "ready_to_collect"
    assert E.classify({
        "from": "InPost via Vinted <shipping@relay.vinted.com>",
        "subject": "Parcels over & out",
        "snippet": "the parcel is now in your hands!",
    }) == "collected"


def test_match_is_unique_and_never_guesses():
    items = [
        {"sku": "RT-0004", "title": "Women's Nike Dunk Low 'Panda', UK 6.5, black/white", "stage": "to_list", "size": "UK 6.5"},
        {"sku": "RT-0011", "title": "Nike Dunk, white/red (size TBC)", "stage": "to_list"},
        {"sku": "RT-0029", "title": "Nike Dunks, UK 5.5", "stage": "ready_to_collect", "size": "UK 5.5"},
    ]
    ext = E.extract({
        "from": "eBay <ebay@ebay.com>",
        "subject": "Nike Dunk Low Panda UK 6.5... has been listed",
        "snippet": "Your listing is live Price: £28.00 Item #: 35600999999",
        "date": "2026-12-01T10:00:00Z",
    })
    assert ext["event"] == "listed" and ext["platform"] == "ebay" and ext["list_price"] == 28.0
    hit = E.match_item(ext, items)
    assert hit and hit["sku"] == "RT-0004"
    # Ambiguous "Nike Dunk" must not be guessed
    amb = E.match_item({"title": "Nike Dunk", "event": "listed"}, items)
    assert amb is None
    plan = E.plan([
        {"from": "eBay <ebay@ebay.com>", "subject": "Ford Fiesta MK7... has been listed",
         "snippet": "Learn how to complete your sale.", "date": "2026-02-16T09:57:29Z"},
    ], items)
    assert plan["apply"] == [] and plan["unmatched"] and "Ford Fiesta" in (plan["unmatched"][0]["title"] or plan["unmatched"][0]["subject"])


def test_extracts_use_code_from_vinted_ready_email():
    from email_check import extract, _payload
    ext = extract({
        "event": "ready_to_collect",
        "subject": "Order update for Kids nike dunks size 5.5",
        "from": "Vinted <no-reply@vinted.co.uk>",
        "snippet": "Your order is ready at 24/7 InPost Locker – TESCO EXPRESS. Use code 121296 to collect it.",
        "date": "2026-11-30T14:44:00",
    })
    assert ext["title"] == "Kids nike dunks size 5.5"
    assert ext["code"] == "121296"
    body = _payload(ext, "RT-0029")
    assert body["code"] == "121296"
    assert "TESCO" in (body.get("location") or "").upper()




def test_extracts_2026_ebay_live_format_and_matches_listable_only():
    """Dec 2026 eBay seller mail: truncated subject, full title + Item price + /itm/ in the body."""
    body = (
        "Check our selling tips to increase your selling success.\n"
        "https://www.ebay.co.uk/ulk/start/shop?mkcid=7\n"
        "Alex, your listing is live\n"
        "View listing\n"
        "(https://www.ebay.co.uk/itm/123456789012?mkevt=1&mkcid=7)\n"
        "Adidas Handball Spezial Cream Black Gum – UK 5...\n"
        "(https://www.ebay.co.uk/itm/123456789012?mkevt=1&mkcid=7)\n"
        "Item price:\n"
        "£30.00\n"
        "Buyer Protection:\n"
        "£1.90*\n"
        "Live on:\n"
        "Tue, 01 Dec, 2026\n"
    )
    ext = E.extract({
        "from": "eBay <ebay@ebay.com>",
        "subject": "🏷️ Adidas Handball... has been listed",
        "body": body,
        "date": "2026-12-01T02:40:18Z",
    })
    assert ext["event"] == "listed"
    assert ext["platform"] == "ebay"
    assert ext["list_price"] == 30.0
    assert ext["listed_id"] == "123456789012"
    assert ext["listed_url"] == "https://www.ebay.co.uk/itm/123456789012"
    assert "Handball Spezial" in ext["title"]
    assert "UK 5" in ext["title"]
    items = [
        {"sku": "RT-0022", "title": "Adidas Handball Spezials, dark/black suede", "model": "Handball Spezial", "stage": "in_transit"},
        {"sku": "RT-0032", "title": "Adidas Spezial (colour/size TBC from listing), seller example_seller1", "model": "Handball Spezial", "stage": "to_list"},
        {"sku": "RT-0037", "title": "Adidas Spezial", "model": "Adidas Spezial", "size": "UK 5", "stage": "awaiting_dispatch"},
    ]
    hit = E.match_item(ext, items)
    assert hit and hit["sku"] == "RT-0032"


def test_listed_dunk_uses_colour_and_leaves_9060_unmatched():
    dunk_body = (
        "Alex, your listing is live\n"
        "View listing\n"
        "(https://www.ebay.co.uk/itm/123456789013?mkcid=7)\n"
        "Nike Dunk Low Pink Velvet Rose Gold White...\n"
        "(https://www.ebay.co.uk/itm/123456789013?mkcid=7)\n"
        "Item price:\n"
        "£2.50\n"
    )
    dunk = E.extract({
        "from": "eBay <ebay@ebay.com>",
        "subject": "🏷️ Nike Dunk Low... has been listed",
        "body": dunk_body,
        "date": "2026-12-01T02:37:32Z",
    })
    assert dunk["list_price"] == 2.5 and dunk["listed_id"] == "123456789013"
    dunk_items = [
        {"sku": "RT-0004", "title": "Women's Nike Dunk Low 'Panda', UK 6.5, black/white", "model": "Dunk Low 'Panda' (Women's)", "colour": "Black/White", "size": "UK 6.5", "stage": "to_list"},
        {"sku": "RT-0011", "title": "Nike Dunk, white/red (size TBC)", "model": "Dunk Low", "colour": "White/Red", "stage": "to_list"},
        {"sku": "RT-0029", "title": "Nike Dunks, UK 5.5", "model": "Dunk", "size": "UK 5.5", "stage": "to_list"},
    ]
    hit = E.match_item(dunk, dunk_items)
    assert hit and hit["sku"] == "RT-0029"

    nb = E.extract({
        "from": "eBay <ebay@ebay.com>",
        "subject": "🏷️ New Balance 9060... has been listed",
        "body": (
            "Alex, your listing is live\n"
            "New Balance 9060 Blue Grey Cream Trainers – UK 4.5...\n"
            "(https://www.ebay.co.uk/itm/123456789014?mkcid=7)\n"
            "Item price:\n£28.00\n"
        ),
        "date": "2026-12-01T02:36:03Z",
    })
    assert nb["list_price"] == 28.0 and "9060" in nb["title"]
    nb_items = [
        {"sku": "RT-0021", "title": "New Balance trainers (model/size/colour TBC from listing), seller example_seller2", "model": "Trainers (model TBC)", "brand": "New Balance", "stage": "to_list"},
        {"sku": "RT-0030", "title": "New Balance trainers (model/size/colour TBC), seller example_seller3", "model": "Trainers (model TBC)", "brand": "New Balance", "stage": "to_list"},
    ]
    assert E.match_item(nb, nb_items) is None



def test_untitled_inpost_collected_matches_unique_ready():
    items = [
        {"sku": "RT-0022", "title": "Adidas Handball Spezials", "stage": "in_transit"},
        {"sku": "RT-0031", "title": "New Balance 2002R", "stage": "ready_to_collect"},
    ]
    ext = E.extract({
        "from": "InPost via Vinted <shipping@relay.vinted.com>",
        "subject": "Parcels over & out",
        "snippet": "We're happy the parcel is now in your hands!",
        "date": "2026-12-01T17:18:43Z",
    })
    assert ext["event"] == "collected"
    assert not ext["title"]
    hit = E.match_item(ext, items)
    assert hit and hit["sku"] == "RT-0031"
    # Two ready parcels: do not guess
    items[0]["stage"] = "ready_to_collect"
    assert E.match_item(ext, items) is None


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
