"""Canonical company labels for display, grouping and filters.

Discovery stores whatever a provider called the business ("clinica", "lawyer",
"London"). The Companies tab groups, filters and ranks on these values, so
read-time canonicalisation folds casing, underscores, common Spanish OSM tags
and a few city spellings into one label.
"""

from __future__ import annotations

import re

_INDUSTRY_ALIASES = {
    # OSM Spanish tags and obvious duplicates
    "clinica": "Medical clinic",
    "clínica": "Medical clinic",
    "clinic": "Medical clinic",
    "medical clinic": "Medical clinic",
    "medical center": "Medical clinic",
    "medical centre": "Medical clinic",
    "medical office": "Medical clinic",
    "medical group": "Medical clinic",
    "farmacia": "Pharmacy",
    "chemist": "Pharmacy",
    "drug store": "Pharmacy",
    "pharmacy": "Pharmacy",
    "lawyer": "Law firm",
    "attorney": "Law firm",
    "law firm": "Law firm",
    "legal services": "Law firm",
    "accountant": "Accountant",
    "accounting": "Accountant",
    "accounting firm": "Accountant",
    "certified public accountant": "Accountant",
    "chartered accountant": "Accountant",
    "builder": "Construction company",
    "construction company": "Construction company",
    "construction_company": "Construction company",
    "restaurant": "Restaurant",
    "cafe": "Cafe",
    "dentist": "Dentist",
    "optician": "Optician",
    "coffee": "Coffee shop",
    "coffee store": "Coffee shop",
    "convenience": "Convenience store",
}

_LOCATION_ALIASES = {
    "london": "London, UK",
    "toronto": "Toronto, ON",
    "austin": "Austin, TX",
    "nsw": "Sydney, NSW",
    "tx": "Austin, TX",
    "west lake hills, tx": "Westlake Hills, TX",
}


def _clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def canonical_industry(value) -> str:
    """One spelling for variant industry labels; others only lose casing noise."""
    text = _clean(value)
    if not text:
        return ""
    key = re.sub(r"\s+", " ", text.lower().replace("_", " ")).strip()
    if key in _INDUSTRY_ALIASES:
        return _INDUSTRY_ALIASES[key]
    collapsed = _clean(text.replace("_", " "))
    if collapsed == collapsed.lower():
        return collapsed[:1].upper() + collapsed[1:]
    return collapsed


def canonical_location(value) -> str:
    """Fold the few duplicate city spellings ("London" → "London, UK")."""
    text = _clean(value)
    if not text:
        return ""
    return _LOCATION_ALIASES.get(text.lower(), text)
