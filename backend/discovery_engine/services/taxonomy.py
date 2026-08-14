"""One shared POI taxonomy across HERE, Google and Grab.

The three providers classify places in three incompatible ways:

  * Google Places (New) emits machine type strings, e.g. "hair_salon", "hospital".
  * HERE emits numeric category IDs from its own system, e.g. "800-8100-0000",
    alongside a human-readable name.
  * GrabMaps (Amazon Location) emits hierarchical free text,
    e.g. "beauty services::spas", "healthcare::hospital".

A three-way comparison is meaningless unless all three are folded onto one set of
categories first. Otherwise "restaurants in HERE but not Google" is really just an
artefact of two taxonomies disagreeing about what a restaurant is.

Classification is deliberately layered, most authoritative signal first:

  1. An exact provider code we recognise (Google type, HERE category ID prefix,
     Grab hierarchy root).
  2. A keyword match on the provider's own category *labels*.
  3. A keyword match on the business name.
  4. OTHER — recorded honestly rather than guessed into a bucket.

Step 2 matters most for HERE, whose leaf category IDs are numerous and versioned;
matching on the top-level prefix plus the label is far more durable than pinning
every leaf ID. Verify prefixes against HERE's published category system when you
next touch this file — the label fallback is what covers drift in the meantime.
"""
from __future__ import annotations

import enum
import re


class UnifiedCategory(str, enum.Enum):
    """The shared vocabulary every provider result is folded into."""

    HEALTHCARE = "HEALTHCARE"
    EDUCATION = "EDUCATION"
    BEAUTY = "BEAUTY"
    FOOD = "FOOD"
    RETAIL = "RETAIL"
    ACCOMMODATION = "ACCOMMODATION"
    FINANCE = "FINANCE"
    TRANSPORT = "TRANSPORT"
    AUTOMOTIVE = "AUTOMOTIVE"
    LEISURE = "LEISURE"
    WORSHIP = "WORSHIP"
    GOVERNMENT = "GOVERNMENT"
    SERVICES = "SERVICES"
    OTHER = "OTHER"


#: Display order and labels for the interface. OTHER sorts last on purpose.
CATEGORY_LABELS: dict[UnifiedCategory, str] = {
    UnifiedCategory.HEALTHCARE: "Healthcare",
    UnifiedCategory.EDUCATION: "Education",
    UnifiedCategory.BEAUTY: "Beauty & Salon",
    UnifiedCategory.FOOD: "Food & Drink",
    UnifiedCategory.RETAIL: "Shops & Retail",
    UnifiedCategory.ACCOMMODATION: "Accommodation",
    UnifiedCategory.FINANCE: "Banking & Finance",
    UnifiedCategory.TRANSPORT: "Transport",
    UnifiedCategory.AUTOMOTIVE: "Automotive",
    UnifiedCategory.LEISURE: "Leisure & Culture",
    UnifiedCategory.WORSHIP: "Places of Worship",
    UnifiedCategory.GOVERNMENT: "Government & Public",
    UnifiedCategory.SERVICES: "Professional Services",
    UnifiedCategory.OTHER: "Other / Unclassified",
}

ORDERED_CATEGORIES: list[UnifiedCategory] = list(CATEGORY_LABELS.keys())


# ---------------------------------------------------------------------------
# Google Places API (New) — Table A place types
# ---------------------------------------------------------------------------
# These double as the sweep plan: searchNearby accepts includedTypes, so each
# group below becomes one request per tile. Keep groups under 50 types, which is
# the API's per-request ceiling.

GOOGLE_TYPE_GROUPS: dict[UnifiedCategory, list[str]] = {
    UnifiedCategory.HEALTHCARE: [
        "hospital", "doctor", "dentist", "pharmacy", "drugstore", "physiotherapist",
        "medical_lab", "chiropractor", "skin_care_clinic", "wellness_center",
    ],
    UnifiedCategory.EDUCATION: [
        "school", "primary_school", "secondary_school", "university", "preschool",
        "library", "child_care_agency",
    ],
    UnifiedCategory.BEAUTY: [
        "hair_salon", "beauty_salon", "nail_salon", "barber_shop", "spa",
        "hair_care", "massage", "makeup_artist", "tanning_studio", "sauna",
    ],
    UnifiedCategory.FOOD: [
        "restaurant", "cafe", "bakery", "bar", "meal_takeaway", "meal_delivery",
        "fast_food_restaurant", "coffee_shop", "ice_cream_shop", "juice_shop",
        "pub", "food_court", "dessert_shop", "sandwich_shop", "steak_house",
        "pizza_restaurant", "seafood_restaurant", "vegetarian_restaurant",
        "indonesian_restaurant", "chinese_restaurant", "japanese_restaurant",
        "italian_restaurant", "indian_restaurant", "thai_restaurant",
    ],
    UnifiedCategory.RETAIL: [
        "store", "supermarket", "grocery_store", "convenience_store",
        "shopping_mall", "department_store", "clothing_store", "shoe_store",
        "electronics_store", "furniture_store", "hardware_store", "book_store",
        "jewelry_store", "sporting_goods_store", "pet_store", "florist",
        "gift_shop", "liquor_store", "market", "wholesaler",
    ],
    UnifiedCategory.ACCOMMODATION: [
        "hotel", "motel", "hostel", "guest_house", "resort_hotel", "bed_and_breakfast",
        "campground", "lodging", "extended_stay_hotel", "budget_japanese_inn",
    ],
    UnifiedCategory.FINANCE: [
        "bank", "atm", "accounting", "insurance_agency",
    ],
    UnifiedCategory.TRANSPORT: [
        "airport", "bus_station", "train_station", "subway_station", "transit_station",
        "taxi_stand", "parking", "gas_station", "ferry_terminal", "bus_stop",
        "light_rail_station", "rest_stop", "truck_stop", "electric_vehicle_charging_station",
    ],
    UnifiedCategory.AUTOMOTIVE: [
        "car_repair", "car_dealer", "car_rental", "car_wash", "auto_parts_store",
        "motorcycle_dealer",
    ],
    UnifiedCategory.LEISURE: [
        "park", "gym", "fitness_center", "movie_theater", "museum", "art_gallery",
        "tourist_attraction", "night_club", "amusement_park", "zoo", "aquarium",
        "stadium", "swimming_pool", "sports_complex", "golf_course", "casino",
        "bowling_alley", "community_center", "cultural_center", "playground",
    ],
    UnifiedCategory.WORSHIP: [
        "place_of_worship", "mosque", "church", "hindu_temple", "synagogue",
    ],
    UnifiedCategory.GOVERNMENT: [
        "local_government_office", "city_hall", "police", "fire_station",
        "post_office", "embassy", "courthouse", "government_office",
    ],
    UnifiedCategory.SERVICES: [
        "laundry", "real_estate_agency", "lawyer", "travel_agency", "moving_company",
        "storage", "electrician", "plumber", "painter", "roofing_contractor",
        "veterinary_care", "funeral_home", "tailor", "consultant", "courier_service",
    ],
}

#: Reverse index: one Google type -> one unified category.
GOOGLE_TYPE_TO_UNIFIED: dict[str, UnifiedCategory] = {
    google_type: category
    for category, types in GOOGLE_TYPE_GROUPS.items()
    for google_type in types
}


# ---------------------------------------------------------------------------
# HERE category system
# ---------------------------------------------------------------------------
# HERE IDs are dash-joined and hierarchical: "800-8100-0000" is Facilities >
# Hospital-Healthcare. Only the first one or two segments are stable enough to
# key off, so mapping is done on prefixes, longest first.

# Verified against 228 distinct category IDs harvested live from /browse over
# Denpasar. Earlier versions of this table were guessed from documentation and were
# wrong in ways that silently mis-bucketed whole verticals — 700-7600 is petrol
# stations, not hairdressers; 800-8000 is the medical subtree, not city hall;
# 800-8500 is car parks, not police. Re-harvest before trusting any addition here.
#
# Order matters: the first prefix that matches wins, so specific leaves precede
# their parents and the bare roots come last.
HERE_PREFIX_TO_UNIFIED: list[tuple[str, UnifiedCategory]] = [
    # --- 300: worship sits inside Sights & Museums ---
    ("300-3200", UnifiedCategory.WORSHIP),          # place of worship, church, temple, mosque
    # --- 600: pharmacy and beauty sit inside Shopping ---
    ("600-6400", UnifiedCategory.HEALTHCARE),       # Apotek / Toko Obat — pharmacy
    ("600-6950", UnifiedCategory.BEAUTY),           # Rambut & Kecantikan — hair, barber, nail, salon
    # --- 700 leaves that are not general services ---
    ("700-7000", UnifiedCategory.FINANCE),          # Bank
    ("700-7010", UnifiedCategory.FINANCE),          # ATM
    ("700-7050", UnifiedCategory.FINANCE),          # cheque cashing / currency exchange
    ("700-7200-0268", UnifiedCategory.AUTOMOTIVE),  # motorcycle repair & maintenance
    ("700-7200-0271", UnifiedCategory.FINANCE),     # financial & insurance services
    ("700-7200-0272", UnifiedCategory.HEALTHCARE),  # health care assistance
    ("700-7300", UnifiedCategory.GOVERNMENT),       # fire brigade, ambulance
    ("700-7400-0283", UnifiedCategory.BEAUTY),      # tattoo & piercing
    ("700-7400-0286", UnifiedCategory.EDUCATION),   # childcare / daycare
    ("700-7400-0289", UnifiedCategory.GOVERNMENT),  # public administration
    ("700-7400-0292", UnifiedCategory.LEISURE),     # fitness centre
    ("700-7450", UnifiedCategory.GOVERNMENT),       # post office
    ("700-7460", UnifiedCategory.LEISURE),          # tourist information
    ("700-7600", UnifiedCategory.TRANSPORT),        # Pom Bensin — petrol station
    ("700-7800", UnifiedCategory.AUTOMOTIVE),       # car & motorcycle dealers
    ("700-7850", UnifiedCategory.AUTOMOTIVE),       # car service, wash, parts
    ("700-7851", UnifiedCategory.AUTOMOTIVE),       # car rental
    # --- 800: the block that was most wrong before ---
    ("800-8000", UnifiedCategory.HEALTHCARE),       # hospital, dentist, GP, clinic, optician, vet
    ("800-8100", UnifiedCategory.GOVERNMENT),       # government facility, city hall, court
    ("800-8200", UnifiedCategory.EDUCATION),        # education & training, college
    ("800-8250", UnifiedCategory.EDUCATION),        # schools, primary, secondary
    ("800-8300", UnifiedCategory.EDUCATION),        # library
    ("800-8400", UnifiedCategory.LEISURE),          # exhibition / convention centre
    ("800-8500", UnifiedCategory.TRANSPORT),        # car park
    ("800-8600", UnifiedCategory.LEISURE),          # sports facility, stadium, pool, gym
    # --- top-level roots, the durable fallback ---
    ("100", UnifiedCategory.FOOD),                  # Eat & Drink
    ("200", UnifiedCategory.LEISURE),               # Going Out
    ("300", UnifiedCategory.LEISURE),               # Sights & Museums
    ("350", UnifiedCategory.LEISURE),               # Natural & Geographical
    ("400", UnifiedCategory.TRANSPORT),             # Transport, cargo, courier
    ("500", UnifiedCategory.ACCOMMODATION),         # Accommodation
    ("550", UnifiedCategory.LEISURE),               # Leisure & Outdoor
    ("600", UnifiedCategory.RETAIL),                # Shopping
    ("700", UnifiedCategory.SERVICES),              # Facilities / consumer & business services
    ("800", UnifiedCategory.OTHER),                 # unrecognised leaf in Areas & Buildings
    ("900", UnifiedCategory.OTHER),                 # administrative areas, plain buildings
]

#: HERE top-level roots used to build the sweep plan. Browsing per root gives far
#: better recall than one unfiltered call, because /browse caps at 100 results and
#: an unfiltered call in a dense block returns 100 restaurants and nothing else.
#:
#: 900 is deliberately excluded: it is residential buildings and administrative
#: areas, which are not POIs and would flood the comparison with noise.
HERE_SWEEP_ROOTS: list[str] = ["100", "200", "300", "350", "400", "500", "550", "600", "700", "800"]


# ---------------------------------------------------------------------------
# GrabMaps (Amazon Location) hierarchical categories
# ---------------------------------------------------------------------------

GRAB_ROOT_TO_UNIFIED: dict[str, UnifiedCategory] = {
    "beauty services": UnifiedCategory.BEAUTY,
    "healthcare": UnifiedCategory.HEALTHCARE,
    "education": UnifiedCategory.EDUCATION,
    "eat and drink": UnifiedCategory.FOOD,
    "restaurant": UnifiedCategory.FOOD,
    "food and drink": UnifiedCategory.FOOD,
    "general merchandise": UnifiedCategory.RETAIL,
    "shopping": UnifiedCategory.RETAIL,
    "retail": UnifiedCategory.RETAIL,
    "accommodation": UnifiedCategory.ACCOMMODATION,
    "hotel": UnifiedCategory.ACCOMMODATION,
    "financial": UnifiedCategory.FINANCE,
    "finance": UnifiedCategory.FINANCE,
    "transportation": UnifiedCategory.TRANSPORT,
    "transport": UnifiedCategory.TRANSPORT,
    "automotive": UnifiedCategory.AUTOMOTIVE,
    "leisure": UnifiedCategory.LEISURE,
    "entertainment": UnifiedCategory.LEISURE,
    "sports": UnifiedCategory.LEISURE,
    "attraction": UnifiedCategory.LEISURE,
    "religious": UnifiedCategory.WORSHIP,
    "place of worship": UnifiedCategory.WORSHIP,
    "government": UnifiedCategory.GOVERNMENT,
    "public service": UnifiedCategory.GOVERNMENT,
    "business services": UnifiedCategory.SERVICES,
    "professional services": UnifiedCategory.SERVICES,
    "services": UnifiedCategory.SERVICES,
}

#: Grab has no radius+category discovery, only SearchText, so recall on the Grab
#: leg is bounded by this matrix. Indonesian terms lead because the target market
#: is Indonesia and Grab indexes local-language names.
#:
#: Every term costs one paginated SearchText call per tile. This list is the single
#: biggest driver of Grab spend — trim it to trade recall for cost.
GRAB_QUERY_TERMS: dict[UnifiedCategory, list[str]] = {
    UnifiedCategory.HEALTHCARE: ["rumah sakit", "klinik", "apotek", "dokter", "puskesmas"],
    UnifiedCategory.EDUCATION: ["sekolah", "universitas", "kampus", "bimbingan belajar", "paud"],
    UnifiedCategory.BEAUTY: ["salon", "barbershop", "spa", "nail art", "pangkas rambut"],
    UnifiedCategory.FOOD: ["restoran", "rumah makan", "warung", "kafe", "bakery", "depot"],
    UnifiedCategory.RETAIL: ["toko", "minimarket", "supermarket", "mall", "pasar"],
    UnifiedCategory.ACCOMMODATION: ["hotel", "villa", "penginapan", "homestay", "kost"],
    UnifiedCategory.FINANCE: ["bank", "atm", "pegadaian", "koperasi"],
    UnifiedCategory.TRANSPORT: ["terminal", "stasiun", "spbu", "parkir", "pelabuhan"],
    UnifiedCategory.AUTOMOTIVE: ["bengkel", "cuci mobil", "dealer motor", "showroom mobil"],
    UnifiedCategory.LEISURE: ["gym", "bioskop", "taman", "museum", "lapangan"],
    UnifiedCategory.WORSHIP: ["masjid", "gereja", "pura", "vihara", "musholla"],
    UnifiedCategory.GOVERNMENT: ["kantor polisi", "kantor pos", "kelurahan", "kantor camat"],
    UnifiedCategory.SERVICES: ["laundry", "notaris", "agen travel", "percetakan", "fotokopi"],
}


# ---------------------------------------------------------------------------
# Label keyword fallback, shared by all three providers
# ---------------------------------------------------------------------------
# Applied to provider category labels first and to the business name second.
# Order matters: the first category whose pattern hits wins, so the most specific
# and least ambiguous verticals are listed first.

_LABEL_PATTERNS: list[tuple[UnifiedCategory, re.Pattern[str]]] = [
    (UnifiedCategory.HEALTHCARE, re.compile(
        r"\b(hospital|clinic|doctor|dentist|pharmac|drugstore|medical|health|"
        r"rumah sakit|klinik|apotek|dokter|puskesmas|bidan)\b")),
    (UnifiedCategory.EDUCATION, re.compile(
        r"\b(school|universit|colleg|campus|academ|kindergarten|education|library|"
        r"sekolah|kampus|universitas|madrasah|pesantren|paud|perpustakaan)\b")),
    (UnifiedCategory.WORSHIP, re.compile(
        r"\b(mosque|church|temple|shrine|worship|masjid|gereja|pura|vihara|musholla|klenteng)\b")),
    (UnifiedCategory.BEAUTY, re.compile(
        r"\b(salon|barber|spa|nail|beauty|hairdress|grooming|kecantikan|"
        r"pangkas rambut|cukur)\b")),
    (UnifiedCategory.ACCOMMODATION, re.compile(
        r"\b(hotel|motel|hostel|resort|lodging|guest house|villa|penginapan|homestay|kost)\b")),
    (UnifiedCategory.FOOD, re.compile(
        r"\b(restaurant|cafe|coffee|bakery|bar|pub|food|dining|eatery|bistro|"
        r"restoran|rumah makan|warung|kedai|depot|kantin)\b")),
    (UnifiedCategory.FINANCE, re.compile(
        r"\b(bank|atm|insurance|financ|credit union|pegadaian|koperasi|asuransi)\b")),
    (UnifiedCategory.AUTOMOTIVE, re.compile(
        r"\b(car repair|car wash|car dealer|auto|garage|workshop|bengkel|"
        r"cuci mobil|dealer|showroom)\b")),
    (UnifiedCategory.TRANSPORT, re.compile(
        r"\b(airport|station|terminal|parking|petrol|gas station|fuel|ferry|port|"
        r"transit|stasiun|spbu|parkir|pelabuhan|bandara)\b")),
    (UnifiedCategory.GOVERNMENT, re.compile(
        r"\b(police|fire station|post office|government|city hall|embassy|court|"
        r"polisi|kantor pos|kelurahan|kecamatan|camat|pemerintah)\b")),
    (UnifiedCategory.LEISURE, re.compile(
        r"\b(park|gym|fitness|cinema|theater|theatre|museum|gallery|attraction|"
        r"night club|stadium|pool|sport|golf|casino|recreation|taman|bioskop|lapangan)\b")),
    (UnifiedCategory.RETAIL, re.compile(
        r"\b(shop|store|mall|market|supermarket|retail|boutique|merchandise|"
        r"toko|minimarket|pasar|swalayan)\b")),
    (UnifiedCategory.SERVICES, re.compile(
        r"\b(laundry|real estate|lawyer|notar|travel agency|courier|tailor|"
        r"consult|printing|service|notaris|percetakan|fotokopi|agen)\b")),
]

_NON_WORD = re.compile(r"[^a-z0-9]+")


def _flatten(values: list[str] | None) -> str:
    return " ".join(v for v in (values or []) if v).lower()


def _match_labels(text: str) -> UnifiedCategory | None:
    if not text:
        return None
    for category, pattern in _LABEL_PATTERNS:
        if pattern.search(text):
            return category
    return None


def classify_google(types: list[str] | None, name: str = "") -> UnifiedCategory:
    """Google emits machine types, so the code path is authoritative when it hits."""
    for google_type in types or []:
        mapped = GOOGLE_TYPE_TO_UNIFIED.get(google_type.lower())
        if mapped:
            return mapped
    return _match_labels(_flatten(types).replace("_", " ")) or _match_labels(name.lower()) or UnifiedCategory.OTHER


def classify_here(category_ids: list[str] | None, labels: list[str] | None = None, name: str = "") -> UnifiedCategory:
    """Prefix match on HERE IDs, longest prefix first, then the label fallback."""
    ids = [str(c) for c in (category_ids or [])]
    for prefix, category in HERE_PREFIX_TO_UNIFIED:
        if any(cid.startswith(prefix) for cid in ids):
            return category
    return _match_labels(_flatten(labels)) or _match_labels(name.lower()) or UnifiedCategory.OTHER


def classify_grab(categories: list[str] | None, name: str = "") -> UnifiedCategory:
    """Grab paths are 'root::leaf'; the root is the reliable part."""
    for raw in categories or []:
        root = raw.lower().strip().split("::")[0].strip()
        mapped = GRAB_ROOT_TO_UNIFIED.get(root)
        if mapped:
            return mapped
    return _match_labels(_flatten(categories).replace("::", " ")) or _match_labels(name.lower()) or UnifiedCategory.OTHER


def classify(provider_name: str, categories: list[str] | None, name: str = "") -> UnifiedCategory:
    """Dispatch on provider name. `provider_name` is the Provider enum's value."""
    key = (provider_name or "").upper()
    if key == "GOOGLE":
        return classify_google(categories, name)
    if key == "HERE":
        # HERE DTOs carry IDs and labels in one list; the classifier tries both.
        return classify_here(categories, categories, name)
    if key == "GRAB":
        return classify_grab(categories, name)
    return _match_labels(_flatten(categories)) or _match_labels(name.lower()) or UnifiedCategory.OTHER


def google_sweep_plan(selected: list[UnifiedCategory] | None = None) -> list[tuple[UnifiedCategory, list[str]]]:
    """One entry per searchNearby request per tile."""
    wanted = selected or [c for c in ORDERED_CATEGORIES if c is not UnifiedCategory.OTHER]
    return [(c, GOOGLE_TYPE_GROUPS[c]) for c in wanted if c in GOOGLE_TYPE_GROUPS]


def grab_sweep_plan(selected: list[UnifiedCategory] | None = None) -> list[tuple[UnifiedCategory, str]]:
    """One entry per SearchText request per tile."""
    wanted = selected or [c for c in ORDERED_CATEGORIES if c is not UnifiedCategory.OTHER]
    return [(c, term) for c in wanted for term in GRAB_QUERY_TERMS.get(c, [])]


def here_sweep_plan(selected: list[UnifiedCategory] | None = None) -> list[str]:
    """One entry per /browse request per tile, as HERE top-level category roots.

    HERE is filtered by its own roots rather than by unified category, because one
    unified category can span several HERE roots and requesting a root twice would
    be paid for twice. When the caller narrows the categories, only the roots that
    can contain them are swept.
    """
    if not selected:
        return list(HERE_SWEEP_ROOTS)
    wanted = set(selected)
    roots = [
        root for root in HERE_SWEEP_ROOTS
        if any(mapped in wanted for prefix, mapped in HERE_PREFIX_TO_UNIFIED if prefix.startswith(root))
    ]
    return roots or list(HERE_SWEEP_ROOTS)
