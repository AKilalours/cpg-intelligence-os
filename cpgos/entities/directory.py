"""A small, hand-built directory of real, publicly known CPG retailer and distributor names
(docs/decisions.md 129), used only to give the entity-matching test genuine many-candidate
discrimination. This project's own finance world has exactly one retailer, "Walmart (M5)", and one
distributor, "KeHE" (cpgos/finance/world.py) -- a single name has no variant problem worth measuring.
These names are public knowledge (not a licensed dataset, not scraped), the same level of fact as the
Inmar/HighRadius rates already cited in docs/confido_fit.md: used here only so a matcher has real
near-neighbors to tell apart (is "H.E.B. Grocery" the real H-E-B, or Hy-Vee, or neither).
"""

from __future__ import annotations

RETAILERS = [
    "Walmart", "Target", "Kroger", "Costco Wholesale", "Albertsons Companies",
    "Publix Super Markets", "Meijer", "Ahold Delhaize USA", "Wegmans Food Markets", "H-E-B",
    "Aldi", "Dollar General", "Dollar Tree", "Walgreens Boots Alliance", "CVS Health",
    "Sam's Club", "BJ's Wholesale Club", "Whole Foods Market", "Trader Joe's", "Food Lion",
    "Giant Eagle", "Hy-Vee", "WinCo Foods", "Save Mart Supermarkets",
]

DISTRIBUTORS = [
    "KeHE Distributors", "United Natural Foods", "DOT Foods", "McLane Company", "Core-Mark",
    "C&S Wholesale Grocers", "Performance Food Group", "US Foods", "Sysco",
    "Reinhart FoodService", "Gordon Food Service", "Associated Wholesale Grocers",
]

CANONICAL = {"retailer": RETAILERS, "distributor": DISTRIBUTORS}
