"""Canonical company labels: duplicates and casing noise fold into one."""

from sellbird.company_labels import canonical_industry, canonical_location, industry_sector


def test_industry_aliases_fold_duplicates_and_osm_tags():
    assert canonical_industry("clinica") == "Medical clinic"
    assert canonical_industry("clinic") == "Medical clinic"
    assert canonical_industry("Medical clinic") == "Medical clinic"
    assert canonical_industry("farmacia") == "Pharmacy"
    assert canonical_industry("chemist") == "Pharmacy"
    assert canonical_industry("lawyer") == "Law firm"
    assert canonical_industry("Attorney") == "Law firm"
    assert canonical_industry("accounting firm") == "Accountant"
    assert canonical_industry("construction_company") == "Construction company"
    assert canonical_industry("builder") == "Construction company"


def test_industry_case_and_whitespace_are_tidied_without_losing_categories():
    assert canonical_industry("restaurant") == "Restaurant"
    assert canonical_industry("cafe") == "Cafe"
    assert canonical_industry("fence_maker") == "Fence maker"
    assert canonical_industry("  Real   estate agency ") == "Real estate agency"
    assert canonical_industry("Dental clinic") == "Dental clinic"
    assert canonical_industry("") == ""
    assert canonical_industry(None) == ""


def test_industry_sectors_group_fine_grained_categories():
    assert industry_sector("Italian restaurant") == "Restaurants & bars"
    assert industry_sector("Steak house") == "Restaurants & bars"
    assert industry_sector("Cafe") == "Cafes & bakeries"
    assert industry_sector("Coffee shop") == "Cafes & bakeries"
    assert industry_sector("Bakery") == "Cafes & bakeries"
    assert industry_sector("Dentist") == "Dental"
    assert industry_sector("Cosmetic dentist") == "Dental"
    assert industry_sector("Personal injury attorney") == "Legal"
    assert industry_sector("Law firm") == "Legal"
    assert industry_sector("Tax preparation service") == "Accounting & finance"
    assert industry_sector("Accountant") == "Accounting & finance"
    assert industry_sector("Mortgage broker") == "Accounting & finance"
    assert industry_sector("Medical clinic") == "Medical & health"
    assert industry_sector("Pharmacy") == "Medical & health"
    assert industry_sector("Skin care clinic") == "Beauty & wellness"
    assert industry_sector("Hotel") == "Hotels & lodging"
    assert industry_sector("Real estate agency") == "Real estate & property"
    assert industry_sector("Roofing contractor") == "Construction & trades"
    assert industry_sector("Software company") == "Software & IT"
    assert industry_sector("Auto repair shop") == "Automotive & transport"
    assert industry_sector("Recruiter") == "Recruiting & staffing"
    assert industry_sector("Event venue") == "Community & venues"
    assert industry_sector("Convenience store") == "Retail & services"
    assert industry_sector("Certification agency") == "Other"
    assert industry_sector("") == ""


def test_location_duplicates_fold_into_their_canonical_city():
    assert canonical_location("London") == "London, UK"
    assert canonical_location("London, UK") == "London, UK"
    assert canonical_location("Toronto") == "Toronto, ON"
    assert canonical_location("austin") == "Austin, TX"
    assert canonical_location("NSW") == "Sydney, NSW"
    assert canonical_location("West Lake Hills, TX") == "Westlake Hills, TX"
    assert canonical_location("  Croydon ") == "Croydon"
    assert canonical_location("") == ""
