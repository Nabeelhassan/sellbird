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

# Fine-grained provider categories are useful in the table but too many for a
# filter dropdown. Each canonical industry rolls up into one of these sectors.
_SECTOR_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("Dental", re.compile(r"dentist|dental|orthodont|periodont|endodont")),
    ("Beauty & wellness", re.compile(r"skin care|medical spa|esthetics|esthetic|hair replacement")),
    ("Legal", re.compile(r"attorney|lawyer|law firm|legal services|conveyancer")),
    ("Accounting & finance", re.compile(r"account|bookkeep|tax|insurance agency|mortgage")),
    ("Software & IT", re.compile(r"software|computer|website|electronic engineering")),
    ("Automotive & transport", re.compile(
        r"\bauto\b|\bcar\b|tire|mechanic|vehicle|transmission|brake shop|gas station"
        r"|motorcycle|towing|oil change|tune up|inspection")),
    ("Retail & services", re.compile(
        r"convenience store|health and beauty|shoe repair|repair service")),
    ("Medical & health", re.compile(
        r"clinic|doctor|physician|hospital|medical|pharmacy|surgeon|surgery|urgent care|emergency room"
        r"|chiropract|diagnostic|blood testing|lasik|ophthalmolog|dermatolog|optician"
        r"|general practitioner|community health|mental health|men's health|women's health"
        r"|occupational health")),
    ("Cafes & bakeries", re.compile(r"\bcafe\b|coffee|bakery|pastry|espresso")),
    ("Restaurants & bars", re.compile(
        r"restaurant|steak house|\bpub\b|\bbar\b|bistro|brasserie|\bgrill\b|diner"
        r"|fast food|dining|cocktail|gastropub|brunch|breakfast|buffet|sandwich|pizza"
        r"|sushi|ramen|tonkatsu|fish & chips|hamburger")),
    ("Hotels & lodging", re.compile(
        r"hotel|hostel|motel|\binn\b|guest house|capsule|lodging|self-catering|resort")),
    ("Real estate & property", re.compile(
        r"real estate|property|office space rental|vacation home rental|furnished apartment"
        r"|commercial agent|home inspector")),
    ("Construction & trades", re.compile(
        r"construct|contractor|builder|roofing|remodel|handyman|excavat|concrete|demolition"
        r"|masonry|restoration|electrician|plumber|painter|dry wall|insulation|stucco|\bpool\b"
        r"|asphalt|marble|structural|engineering|air conditioning|deck|fence|pond"
        r"|quantity surveyor|building consultant|interior designer|office refurbishment"
        r"|water damage")),
    ("Recruiting & staffing", re.compile(r"employment agency|recruiter|staffing")),
    ("Community & venues", re.compile(
        r"association|organization|event venue|social club|live music|historical landmark")),
]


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


def industry_sector(value) -> str:
    """Top-level sector for the Companies filter; unmapped labels land in Other."""
    industry = canonical_industry(value)
    if not industry:
        return ""
    key = industry.lower()
    for sector, pattern in _SECTOR_RULES:
        if pattern.search(key):
            return sector
    return "Other"
