"""Shoe pricer: real eBay UK sold comps for the exact model, colourway and size.

Separate from the finder (own request budget, own cache, never touches Vinted
polling). Advice only: it never lists, messages buyers or sellers, or buys.

Entry points:
  python -m pricer price  [--sku RT-0030] [--fetch] [--sheet-csv FILE]
  python -m pricer offer  --item RT-0030 --amount 17 [--list 23]
  python -m pricer queries                    # exact eBay sold URLs per item
  python -m pricer import-comps FILE          # browser-collected sold comps
See docs/PRICER.md.
"""
