"""The words the synthetic catalogue is built from.

Each product type lists the other names shoppers use for it. `listed` names are in the index's
synonym filter, so the lexical side can match them. `unlisted` names appear nowhere in the
catalogue or the filter, so only the vector side can bridge them. That split is what lets the
offline evaluation tell a broken synonym filter from a broken vector space.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProductType:
    name: str
    category: str
    price: float
    materials: tuple[str, ...]
    uses: tuple[str, ...]
    listed: tuple[str, ...] = ()
    unlisted: tuple[str, ...] = ()


METAL = ("steel", "aluminium", "iron", "copper")
WOOD = ("oak", "walnut", "pine", "bamboo")
CLOTH = ("cotton", "linen", "wool", "polyester")
SOFT = ("leather", "canvas", "suede", "nylon")
HARD = ("plastic", "aluminium", "carbon", "glass")
HOME = ("ceramic", "glass", "plastic", "steel")


def _t(name, category, price, materials, uses, listed=(), unlisted=()):
    return ProductType(name, category, price, materials, tuple(uses), tuple(listed), tuple(unlisted))


TYPES: tuple[ProductType, ...] = (
    _t(
        "sofa", "furniture", 900, SOFT + CLOTH, ["for the living room", "for family film nights"], ["couch"], ["settee"]
    ),
    _t(
        "armchair",
        "furniture",
        380,
        SOFT + CLOTH,
        ["for a reading corner", "for the living room"],
        [],
        ["lounge chair"],
    ),
    _t("bookshelf", "furniture", 210, WOOD, ["for a study", "for a small flat"], ["bookcase"], ["book rack"]),
    _t("wardrobe", "furniture", 640, WOOD, ["for the bedroom", "for shared rooms"], ["closet"], ["armoire"]),
    _t("coffee table", "furniture", 180, WOOD, ["for the living room", "for small spaces"], [], ["low table"]),
    _t("nightstand", "furniture", 95, WOOD, ["for the bedroom", "for guest rooms"], ["bedside table"], []),
    _t("bed frame", "furniture", 520, WOOD + ("steel",), ["for the bedroom", "for a guest room"], [], ["bedstead"]),
    _t("dining table", "furniture", 610, WOOD, ["for family meals", "for six people"], [], ["dinner table"]),
    _t("frying pan", "kitchen", 38, METAL, ["for everyday cooking", "for eggs and pancakes"], ["skillet"], []),
    _t("saucepan", "kitchen", 32, METAL, ["for soups and sauces", "for everyday cooking"], [], ["cooking pot"]),
    _t("kettle", "kitchen", 45, HOME, ["for tea and coffee", "for busy mornings"], [], ["water boiler"]),
    _t("blender", "kitchen", 85, HOME, ["for smoothies", "for soups and sauces"], ["mixer"], ["liquidiser"]),
    _t("cutlery set", "kitchen", 55, METAL, ["for six people", "for dinner parties"], ["silverware"], ["flatware"]),
    _t("lunch box", "kitchen", 18, HOME, ["for school and work", "for picnics"], [], ["bento"]),
    _t("water bottle", "kitchen", 16, HOME, ["for hiking", "for the gym"], ["flask"], ["canteen"]),
    _t(
        "chopping board",
        "kitchen",
        24,
        WOOD + ("plastic",),
        ["for everyday cooking", "for bread and cheese"],
        [],
        ["cutting board"],
    ),
    _t("sneakers", "footwear", 75, SOFT, ["for everyday wear", "for morning runs"], ["trainers"], ["tennis shoes"]),
    _t("sandals", "footwear", 35, SOFT, ["for the beach", "for warm days"], [], ["slippers"]),
    _t("boots", "footwear", 130, SOFT, ["for winter", "for muddy trails"], [], []),
    _t("loafers", "footwear", 90, SOFT, ["for the office", "for smart occasions"], [], ["moccasins"]),
    _t("t-shirt", "clothing", 18, CLOTH, ["for everyday wear", "for the gym"], [], ["tee"]),
    _t("trousers", "clothing", 48, CLOTH, ["for the office", "for smart occasions"], ["pants"], ["slacks"]),
    _t("sweater", "clothing", 55, CLOTH, ["for cold evenings", "for winter"], ["jumper"], ["pullover"]),
    _t("jacket", "clothing", 120, SOFT + CLOTH, ["for winter", "for rainy days"], ["coat"], ["parka"]),
    _t("dress", "clothing", 70, CLOTH, ["for summer parties", "for smart occasions"], [], ["gown"]),
    _t("scarf", "clothing", 22, CLOTH, ["for winter", "for cold evenings"], [], ["shawl"]),
    _t("backpack", "bags", 65, SOFT, ["for school and work", "for hiking"], ["rucksack"], ["knapsack"]),
    _t("suitcase", "bags", 140, SOFT + ("aluminium",), ["for long trips", "for cabin travel"], ["luggage"], []),
    _t("handbag", "bags", 95, SOFT, ["for smart occasions", "for everyday use"], [], ["purse"]),
    _t("wallet", "bags", 32, SOFT, ["for cards and cash", "as a gift"], ["billfold"], []),
    _t("headphones", "audio", 110, HARD, ["for long flights", "for studio work"], ["headset"], []),
    _t("earbuds", "audio", 60, HARD, ["for the gym", "for commuting"], ["earphones"], []),
    _t("speaker", "audio", 90, HARD + WOOD, ["for parties", "for the garden"], [], ["loudspeaker"]),
    _t("microphone", "audio", 85, METAL, ["for podcasts", "for studio work"], [], ["mic"]),
    _t("television", "electronics", 720, HARD, ["for the living room", "for sport and films"], ["tv"], []),
    _t("smartphone", "electronics", 480, HARD, ["for photos and video", "for travel"], ["mobile phone"], ["cellphone"]),
    _t("laptop", "electronics", 940, HARD, ["for students", "for programming"], [], ["portable computer"]),
    _t("monitor", "electronics", 230, HARD, ["for programming", "for games"], ["display"], []),
    _t("keyboard", "electronics", 60, HARD, ["for programming", "for games"], [], []),
    _t("camera", "electronics", 560, HARD, ["for photos and video", "for travel"], [], ["camcorder"]),
    _t("dumbbell", "sports", 40, METAL, ["for home workouts", "for strength training"], ["hand weight"], ["barbell"]),
    _t(
        "yoga mat",
        "sports",
        28,
        ("rubber", "cork", "cotton", "foam"),
        ["for stretching", "for home workouts"],
        [],
        ["exercise mat"],
    ),
    _t("bicycle", "sports", 430, METAL + ("carbon",), ["for commuting", "for weekend rides"], ["bike"], []),
    _t(
        "football",
        "sports",
        25,
        ("leather", "rubber", "nylon", "polyester"),
        ["for matches", "for the park"],
        [],
        ["soccer ball"],
    ),
    _t(
        "tent",
        "sports",
        190,
        ("canvas", "nylon", "polyester", "cotton"),
        ["for camping", "for two people"],
        [],
        ["camping shelter"],
    ),
    _t("teddy bear", "toys", 24, CLOTH, ["for toddlers", "as a gift"], ["plush toy"], ["stuffed animal"]),
    _t("jigsaw puzzle", "toys", 19, WOOD + ("cardboard",), ["for rainy days", "for the whole family"], [], []),
    _t("doll", "toys", 26, CLOTH + ("plastic",), ["for toddlers", "as a gift"], [], ["figurine"]),
    _t("lipstick", "beauty", 17, ("matte", "satin", "gloss", "sheer"), ["for everyday use", "for parties"], [], []),
    _t(
        "shampoo",
        "beauty",
        12,
        ("herbal", "coconut", "argan", "mint"),
        ["for dry hair", "for everyday use"],
        [],
        ["hair wash"],
    ),
    _t(
        "moisturiser",
        "beauty",
        21,
        ("aloe", "coconut", "shea", "herbal"),
        ["for dry skin", "for everyday use"],
        ["face cream"],
        ["lotion"],
    ),
    _t(
        "perfume",
        "beauty",
        68,
        ("citrus", "floral", "amber", "musk"),
        ["for evenings out", "as a gift"],
        ["fragrance"],
        ["cologne"],
    ),
    _t(
        "lawn mower",
        "garden",
        310,
        METAL + ("plastic",),
        ["for large gardens", "for small lawns"],
        [],
        ["grass cutter"],
    ),
    _t("plant pot", "garden", 15, HOME, ["for balconies", "for herbs"], [], ["flower planter"]),
    _t(
        "garden hose",
        "garden",
        34,
        ("rubber", "nylon", "plastic", "steel"),
        ["for large gardens", "for washing the car"],
        ["hosepipe"],
        [],
    ),
    _t(
        "notebook",
        "office",
        9,
        ("leather", "paper", "cardboard", "canvas"),
        ["for students", "for meetings"],
        ["notepad"],
        ["journal"],
    ),
    _t("desk lamp", "office", 42, METAL + ("plastic",), ["for late study", "for a home office"], ["reading light"], []),
    _t(
        "office chair",
        "office",
        220,
        ("leather", "mesh", "nylon", "polyester"),
        ["for a home office", "for long working days"],
        [],
        ["swivel chair"],
    ),
    _t("stapler", "office", 11, METAL + ("plastic",), ["for a home office", "for students"], [], []),
)

COLORS = ("black", "white", "red", "blue", "green", "yellow", "grey", "brown", "pink", "purple", "orange", "beige")

ADJECTIVES = (
    "compact",
    "classic",
    "modern",
    "lightweight",
    "durable",
    "slim",
    "premium",
    "everyday",
    "foldable",
    "handmade",
    "rustic",
    "elegant",
    "sturdy",
    "minimal",
    "vintage",
    "soft",
)

FEATURES = (
    "Easy to clean and built to last.",
    "Ships flat and takes minutes to set up.",
    "Comes with a two year guarantee.",
    "Made in small batches.",
    "Designed to pack away neatly.",
    "Tested for daily use.",
    "Finished by hand.",
    "Uses recycled packaging.",
    "Spare parts are available.",
    "Rated for heavy use.",
)

# Invented names. Any resemblance to a real brand is a coincidence.
_FIRST = (
    "Bran",
    "Cor",
    "Del",
    "Fen",
    "Gal",
    "Hol",
    "Jor",
    "Kel",
    "Lum",
    "Mar",
    "Nor",
    "Orl",
    "Pel",
    "Quin",
    "Ral",
    "Sol",
)
_LAST = ("dova", "wick", "eth", "ora", "mund", "stead", "ique", "ano")
BRANDS = tuple(a + b for a in _FIRST for b in _LAST)

SUPPLIERS = tuple(f"SUP-{n:03d}" for n in range(1, 41))
