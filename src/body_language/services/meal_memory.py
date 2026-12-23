"""Personal meal memory: deduplicated staples, usual-meal templates, and curated quick swaps."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from body_language.services.meal_vision import MealItemBreakdown

DEFAULT_MEAL_MEMORY_DAYS = 14
MAX_MEAL_MEMORY_DAYS = 90
NUTRITION_STANDARDS = frozenset({"auto", "USDA", "CFIA"})

_WHITESPACE_RE = re.compile(r"\s+")
_PAREN_RE = re.compile(r"\([^)]*\)")
_LEADING_QTY_RE = re.compile(r"^\s*\d+(?:\.\d+)?\s*(?:x\s*)?", re.IGNORECASE)


@dataclass(frozen=True)
class SwapOption:
    """One curated per-unit nutrition option for high-frequency meal adjustments."""

    id: str
    group: str
    label: str
    name: str
    unit: str
    estimated_grams: float
    calories: int
    carbs_g: float
    protein_g: float
    fat_g: float
    glycemic_load: float
    cfia_calories: int | None = None
    cfia_protein_g: float | None = None
    cfia_fat_g: float | None = None

    def for_standard(self, nutrition_standard: str) -> dict[str, Any]:
        """Returns per-unit nutrition adjusted for USDA vs CFIA when they differ."""
        use_cfia = nutrition_standard == "CFIA"
        return {
            "id": self.id,
            "group": self.group,
            "label": self.label,
            "name": self.name,
            "unit": self.unit,
            "estimated_grams": self.estimated_grams,
            "calories": self.cfia_calories if use_cfia and self.cfia_calories is not None else self.calories,
            "carbs_g": self.carbs_g,
            "protein_g": (
                self.cfia_protein_g if use_cfia and self.cfia_protein_g is not None else self.protein_g
            ),
            "fat_g": self.cfia_fat_g if use_cfia and self.cfia_fat_g is not None else self.fat_g,
            "glycemic_load": self.glycemic_load,
        }


SWAP_GROUPS: dict[str, dict[str, Any]] = {
    "egg": {
        "label": "Egg size",
        "step": 1.0,
        "options": [
            SwapOption(
                id="egg_medium",
                group="egg",
                label="Medium egg",
                name="Medium egg",
                unit="egg",
                estimated_grams=44.0,
                calories=63,
                carbs_g=0.3,
                protein_g=5.5,
                fat_g=4.2,
                glycemic_load=0.0,
                cfia_calories=70,
                cfia_protein_g=6.0,
                cfia_fat_g=4.5,
            ),
            SwapOption(
                id="egg_large",
                group="egg",
                label="Large egg",
                name="Large egg",
                unit="egg",
                estimated_grams=50.0,
                calories=72,
                carbs_g=0.4,
                protein_g=6.3,
                fat_g=4.8,
                glycemic_load=0.0,
                cfia_calories=80,
                cfia_protein_g=6.5,
                cfia_fat_g=5.5,
            ),
            SwapOption(
                id="egg_extra_large",
                group="egg",
                label="Extra-large egg",
                name="Extra-large egg",
                unit="egg",
                estimated_grams=56.0,
                calories=80,
                carbs_g=0.4,
                protein_g=7.0,
                fat_g=5.3,
                glycemic_load=0.0,
                cfia_calories=90,
                cfia_protein_g=7.5,
                cfia_fat_g=6.0,
            ),
            SwapOption(
                id="egg_jumbo",
                group="egg",
                label="Jumbo egg",
                name="Jumbo egg",
                unit="egg",
                estimated_grams=63.0,
                calories=90,
                carbs_g=0.5,
                protein_g=7.9,
                fat_g=6.0,
                glycemic_load=0.0,
                cfia_calories=100,
                cfia_protein_g=8.0,
                cfia_fat_g=6.5,
            ),
            SwapOption(
                id="egg_white",
                group="egg",
                label="Egg white",
                name="Egg white",
                unit="egg white",
                estimated_grams=33.0,
                calories=17,
                carbs_g=0.2,
                protein_g=3.6,
                fat_g=0.1,
                glycemic_load=0.0,
                cfia_calories=17,
                cfia_protein_g=3.6,
                cfia_fat_g=0.1,
            ),
        ],
    },
    "bread": {
        "label": "Bread type",
        "step": 0.5,
        "options": [
            SwapOption(
                id="bread_white",
                group="bread",
                label="White bread (1 slice)",
                name="White bread",
                unit="slice",
                estimated_grams=30.0,
                calories=80,
                carbs_g=15.0,
                protein_g=2.7,
                fat_g=1.0,
                glycemic_load=10.5,
            ),
            SwapOption(
                id="bread_whole_wheat",
                group="bread",
                label="Whole wheat bread (1 slice)",
                name="Whole wheat bread",
                unit="slice",
                estimated_grams=32.0,
                calories=81,
                carbs_g=13.8,
                protein_g=4.0,
                fat_g=1.1,
                glycemic_load=7.0,
            ),
            SwapOption(
                id="bread_multigrain",
                group="bread",
                label="Multigrain / sprouted (1 slice)",
                name="Multigrain bread",
                unit="slice",
                estimated_grams=35.0,
                calories=90,
                carbs_g=16.0,
                protein_g=4.5,
                fat_g=1.5,
                glycemic_load=6.5,
            ),
            SwapOption(
                id="bread_sourdough",
                group="bread",
                label="Sourdough (1 slice)",
                name="Sourdough bread",
                unit="slice",
                estimated_grams=36.0,
                calories=95,
                carbs_g=18.5,
                protein_g=3.6,
                fat_g=0.7,
                glycemic_load=8.0,
            ),
            SwapOption(
                id="bread_rye",
                group="bread",
                label="Rye bread (1 slice)",
                name="Rye bread",
                unit="slice",
                estimated_grams=32.0,
                calories=83,
                carbs_g=15.5,
                protein_g=2.7,
                fat_g=1.1,
                glycemic_load=6.8,
            ),
            SwapOption(
                id="bread_keto",
                group="bread",
                label="Low-carb / keto bread (1 slice)",
                name="Low-carb bread",
                unit="slice",
                estimated_grams=28.0,
                calories=45,
                carbs_g=9.0,
                protein_g=4.5,
                fat_g=1.5,
                glycemic_load=1.5,
            ),
            SwapOption(
                id="bread_english_muffin",
                group="bread",
                label="English muffin (whole)",
                name="English muffin",
                unit="muffin",
                estimated_grams=57.0,
                calories=132,
                carbs_g=25.0,
                protein_g=4.5,
                fat_g=1.0,
                glycemic_load=15.0,
            ),
        ],
    },
    "cooking_fat": {
        "label": "Cooking fat",
        "step": 0.5,
        "options": [
            SwapOption(
                id="fat_none",
                group="cooking_fat",
                label="None / dry pan",
                name="No cooking fat",
                unit="serving",
                estimated_grams=0.0,
                calories=0,
                carbs_g=0.0,
                protein_g=0.0,
                fat_g=0.0,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="fat_spray",
                group="cooking_fat",
                label="Cooking spray (quick spritz)",
                name="Cooking spray",
                unit="spritz",
                estimated_grams=1.0,
                calories=8,
                carbs_g=0.0,
                protein_g=0.0,
                fat_g=0.9,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="fat_butter_tsp",
                group="cooking_fat",
                label="Butter (1 tsp)",
                name="Butter",
                unit="tsp",
                estimated_grams=4.7,
                calories=34,
                carbs_g=0.0,
                protein_g=0.0,
                fat_g=3.8,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="fat_butter_tbsp",
                group="cooking_fat",
                label="Butter (1 tbsp)",
                name="Butter",
                unit="tbsp",
                estimated_grams=14.2,
                calories=102,
                carbs_g=0.0,
                protein_g=0.1,
                fat_g=11.5,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="fat_olive_oil_tsp",
                group="cooking_fat",
                label="Olive oil (1 tsp)",
                name="Olive oil",
                unit="tsp",
                estimated_grams=4.5,
                calories=40,
                carbs_g=0.0,
                protein_g=0.0,
                fat_g=4.5,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="fat_olive_oil_tbsp",
                group="cooking_fat",
                label="Olive oil (1 tbsp)",
                name="Olive oil",
                unit="tbsp",
                estimated_grams=13.5,
                calories=119,
                carbs_g=0.0,
                protein_g=0.0,
                fat_g=13.5,
                glycemic_load=0.0,
            ),
        ],
    },
    "cheese": {
        "label": "Cheese",
        "step": 0.5,
        "options": [
            SwapOption(
                id="cheese_swiss",
                group="cheese",
                label="Swiss cheese (1 slice)",
                name="Swiss cheese",
                unit="slice",
                estimated_grams=21.0,
                calories=80,
                carbs_g=0.3,
                protein_g=5.7,
                fat_g=6.1,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="cheese_cheddar",
                group="cheese",
                label="Cheddar cheese (1 slice)",
                name="Cheddar cheese",
                unit="slice",
                estimated_grams=21.0,
                calories=85,
                carbs_g=0.4,
                protein_g=5.0,
                fat_g=7.0,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="cheese_mozzarella",
                group="cheese",
                label="Mozzarella (1 slice)",
                name="Mozzarella cheese",
                unit="slice",
                estimated_grams=21.0,
                calories=65,
                carbs_g=0.6,
                protein_g=5.0,
                fat_g=4.6,
                glycemic_load=0.0,
            ),
            SwapOption(
                id="cheese_provolone",
                group="cheese",
                label="Provolone (1 slice)",
                name="Provolone cheese",
                unit="slice",
                estimated_grams=21.0,
                calories=74,
                carbs_g=0.5,
                protein_g=5.4,
                fat_g=5.6,
                glycemic_load=0.0,
            ),
        ],
    },
    "milk": {
        "label": "Milk / creamer",
        "step": 0.5,
        "options": [
            SwapOption(
                id="milk_skim",
                group="milk",
                label="Skim milk (1 cup)",
                name="Skim milk",
                unit="cup",
                estimated_grams=245.0,
                calories=83,
                carbs_g=12.2,
                protein_g=8.3,
                fat_g=0.2,
                glycemic_load=4.0,
            ),
            SwapOption(
                id="milk_2pct",
                group="milk",
                label="2% milk (1 cup)",
                name="2% milk",
                unit="cup",
                estimated_grams=244.0,
                calories=122,
                carbs_g=11.7,
                protein_g=8.1,
                fat_g=4.8,
                glycemic_load=4.0,
            ),
            SwapOption(
                id="milk_whole",
                group="milk",
                label="Whole milk (1 cup)",
                name="Whole milk",
                unit="cup",
                estimated_grams=244.0,
                calories=149,
                carbs_g=11.7,
                protein_g=7.7,
                fat_g=7.9,
                glycemic_load=3.5,
            ),
            SwapOption(
                id="milk_oat",
                group="milk",
                label="Oat milk (1 cup)",
                name="Oat milk",
                unit="cup",
                estimated_grams=240.0,
                calories=120,
                carbs_g=16.0,
                protein_g=3.0,
                fat_g=5.0,
                glycemic_load=10.0,
            ),
            SwapOption(
                id="milk_almond_unsweet",
                group="milk",
                label="Unsweetened almond milk (1 cup)",
                name="Unsweetened almond milk",
                unit="cup",
                estimated_grams=240.0,
                calories=30,
                carbs_g=1.0,
                protein_g=1.0,
                fat_g=2.5,
                glycemic_load=0.5,
            ),
            SwapOption(
                id="milk_half_and_half",
                group="milk",
                label="Half & half (1 tbsp)",
                name="Half & half",
                unit="tbsp",
                estimated_grams=15.0,
                calories=20,
                carbs_g=0.6,
                protein_g=0.4,
                fat_g=1.7,
                glycemic_load=0.2,
            ),
        ],
    },
}

SWAP_OPTIONS_BY_ID: dict[str, SwapOption] = {
    option.id: option
    for group in SWAP_GROUPS.values()
    for option in group["options"]
}


def serialize_swap_groups(nutrition_standard: str = "auto") -> dict[str, Any]:
    """Serializes curated quick-swap options for the Meal Logger UI."""
    standard = nutrition_standard if nutrition_standard in NUTRITION_STANDARDS else "auto"
    return {
        group_id: {
            "label": group["label"],
            "step": group["step"],
            "options": [opt.for_standard(standard) for opt in group["options"]],
        }
        for group_id, group in SWAP_GROUPS.items()
    }


def normalize_food_key(name: str) -> str:
    """Canonical key for deduplicating confirmed food staples across meals."""
    cleaned = _PAREN_RE.sub("", name.strip().lower())
    cleaned = _LEADING_QTY_RE.sub("", cleaned)
    cleaned = re.sub(r"[^a-z0-9'\s-]", " ", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


_NON_SWAP_CATEGORIES = frozenset(
    {"fruit", "vegetable", "protein", "starch", "beverage", "other"}
)
_EGG_NAME_RE = re.compile(r"\b(?:eggs?|omelettes?|omelets?)\b")
_BREAD_NAME_RE = re.compile(r"\b(?:bread|toast|sourdough|english muffins?|rye|bagels?)\b")
_FAT_NAME_RE = re.compile(r"\b(?:butter|olive oil|cooking oil|cooking spray|ghee|oils?)\b")
_CHEESE_NAME_RE = re.compile(r"\b(?:cheese|swiss|cheddar|mozzarella|provolone)\b")
_MILK_NAME_RE = re.compile(r"\b(?:milk|creamer|half & half|half and half)\b")


def detect_swap_group(item: MealItemBreakdown | dict[str, Any]) -> str | None:
    """Identifies whether a meal item belongs to one of the curated quick-swap groups."""
    category = (
        item.category if isinstance(item, MealItemBreakdown) else item.get("category")
    )
    if category in SWAP_GROUPS:
        return str(category)
    if category in _NON_SWAP_CATEGORIES:
        return None
    name = (item.name if isinstance(item, MealItemBreakdown) else str(item.get("name") or "")).lower()
    if _EGG_NAME_RE.search(name):
        return "egg"
    if _BREAD_NAME_RE.search(name):
        return "bread"
    if _FAT_NAME_RE.search(name):
        if "peanut butter" not in name and "almond butter" not in name and "nut butter" not in name:
            return "cooking_fat"
    if _CHEESE_NAME_RE.search(name):
        return "cheese"
    if _MILK_NAME_RE.search(name):
        return "milk"
    return None


def scale_item_quantity(item: MealItemBreakdown, new_quantity: float) -> MealItemBreakdown:
    """Scales a MealItemBreakdown linearly to `new_quantity`, preserving per-unit ratios."""
    qty = round(max(0.0, float(new_quantity)), 2)
    if qty == 0.0:
        return item.model_copy(update={"included": False})
    old_qty = item.quantity if item.quantity and item.quantity > 0 else 1.0
    factor = qty / old_qty
    new_gl = (
        None
        if item.glycemic_load is None
        else round(max(0.0, item.glycemic_load * factor), 1)
    )
    return item.model_copy(
        update={
            "quantity": qty,
            "included": True,
            "estimated_grams": round(max(0.0, item.estimated_grams * factor), 1),
            "calories": max(0, int(round(item.calories * factor))),
            "carbs_g": round(max(0.0, item.carbs_g * factor), 1),
            "protein_g": round(max(0.0, item.protein_g * factor), 1),
            "fat_g": round(max(0.0, item.fat_g * factor), 1),
            "glycemic_load": new_gl,
        }
    )


def apply_swap_preset(
    item: MealItemBreakdown,
    preset_id: str,
    nutrition_standard: str = "auto",
) -> MealItemBreakdown:
    """Replaces an item's macros/variant with a curated quick-swap preset scaled by quantity."""
    option = SWAP_OPTIONS_BY_ID.get(preset_id)
    if option is None:
        raise ValueError(f"Unknown swap preset: {preset_id}")
    values = option.for_standard(nutrition_standard)
    qty = item.quantity if item.quantity and item.quantity > 0 else 1.0
    if preset_id == "fat_none":
        qty = 1.0
    return item.model_copy(
        update={
            "name": values["name"],
            "unit": values["unit"],
            "category": values["group"],
            "variant": values["id"],
            "quantity": round(qty, 2),
            "included": True,
            "estimated_grams": round(values["estimated_grams"] * qty, 1),
            "calories": max(0, int(round(values["calories"] * qty))),
            "carbs_g": round(values["carbs_g"] * qty, 1),
            "protein_g": round(values["protein_g"] * qty, 1),
            "fat_g": round(values["fat_g"] * qty, 1),
            "glycemic_load": round(values["glycemic_load"] * qty, 1),
        }
    )


def _item_from_dict(raw: dict[str, Any]) -> MealItemBreakdown | None:
    name = str(raw.get("name") or "").strip()
    if not name:
        return None
    if raw.get("included") is False:
        return None
    qty_raw = raw.get("quantity")
    qty = float(qty_raw) if qty_raw is not None and float(qty_raw) > 0 else 1.0
    gl_raw = raw.get("glycemic_load")
    gl = None if gl_raw is None else max(0.0, float(gl_raw))
    return MealItemBreakdown(
        name=name,
        estimated_grams=max(0.0, float(raw.get("estimated_grams") or 0.0)),
        calories=max(0, int(round(float(raw.get("calories") or 0)))),
        carbs_g=max(0.0, float(raw.get("carbs_g") or 0.0)),
        protein_g=max(0.0, float(raw.get("protein_g") or 0.0)),
        fat_g=max(0.0, float(raw.get("fat_g") or 0.0)),
        included=True,
        quantity=round(qty, 2),
        unit=str(raw["unit"]).strip() if raw.get("unit") else None,
        glycemic_load=gl,
        category=str(raw["category"]).strip() if raw.get("category") else None,
        variant=str(raw["variant"]).strip() if raw.get("variant") else None,
    )


def build_meal_memory(
    meals: list[Any],
    *,
    max_staples: int = 20,
    max_usual_meals: int = 5,
) -> dict[str, Any]:
    """Builds a deduplicated personal staple pantry and 1-tap usual-meal templates."""
    sorted_meals = sorted(
        meals,
        key=lambda meal: getattr(meal, "recorded_at", datetime.min.replace(tzinfo=UTC)),
        reverse=True,
    )

    staple_buckets: dict[str, dict[str, Any]] = {}
    meal_buckets: dict[str, dict[str, Any]] = {}

    for meal in sorted_meals:
        raw_items = getattr(meal, "items_breakdown", None) or []
        parsed_items = [
            parsed
            for raw in raw_items
            if isinstance(raw, dict) and (parsed := _item_from_dict(raw)) is not None
        ]
        if not parsed_items:
            continue
        recorded_at: datetime = getattr(meal, "recorded_at", datetime.now(UTC))
        meal_id = str(getattr(meal, "meal_id", ""))
        consumed_ratio = float(getattr(meal, "consumed_ratio", 1.0) or 1.0)

        item_keys: list[str] = []
        for item in parsed_items:
            key = normalize_food_key(item.name)
            if not key:
                continue
            item_keys.append(key)
            qty = item.quantity if item.quantity > 0 else 1.0
            per_unit = {
                "key": key,
                "name": item.name,
                "unit": item.unit or "serving",
                "quantity": qty,
                "per_unit_grams": round(item.estimated_grams / qty, 1),
                "per_unit_calories": max(0, int(round(item.calories / qty))),
                "per_unit_carbs_g": round(item.carbs_g / qty, 1),
                "per_unit_protein_g": round(item.protein_g / qty, 1),
                "per_unit_fat_g": round(item.fat_g / qty, 1),
                "per_unit_glycemic_load": (
                    None if item.glycemic_load is None else round(item.glycemic_load / qty, 1)
                ),
                "category": item.category or detect_swap_group(item),
                "variant": item.variant,
                "last_seen": recorded_at.isoformat(),
                "count": 1,
            }
            existing = staple_buckets.get(key)
            if existing is None:
                staple_buckets[key] = per_unit
            else:
                existing["count"] += 1

        signature = "|".join(sorted(set(item_keys)))
        if not signature:
            continue
        total_kcal = round(sum(item.calories for item in parsed_items) * consumed_ratio)
        label_names = [item.name for item in parsed_items[:3]]
        label = " + ".join(label_names)
        if len(parsed_items) > 3:
            label = f"{label} +{len(parsed_items) - 3} more"
        bucket = meal_buckets.get(signature)
        if bucket is None:
            meal_buckets[signature] = {
                "source_meal_id": meal_id,
                "label": label,
                "calories": total_kcal,
                "item_count": len(parsed_items),
                "count": 1,
                "last_recorded_at": recorded_at.isoformat(),
            }
        else:
            bucket["count"] += 1

    staples = sorted(
        staple_buckets.values(),
        key=lambda entry: -int(entry["count"]),
    )[:max_staples]

    usual_meals = sorted(
        meal_buckets.values(),
        key=lambda entry: -int(entry["count"]),
    )[:max_usual_meals]

    return {
        "staples": staples,
        "usual_meals": usual_meals,
    }


def format_pantry_prompt(
    staples: list[dict[str, Any]],
    nutrition_standard: str = "auto",
) -> str:
    """Formats a compact, anti-hallucination prompt block of the user's confirmed staples."""
    lines: list[str] = []
    if nutrition_standard == "CFIA":
        lines.append(
            "Nutrition reference preference: use Canadian (CFIA / CNF) nutrition values when estimating standard foods."
        )
    elif nutrition_standard == "USDA":
        lines.append(
            "Nutrition reference preference: use US (USDA FoodData Central) nutrition values when estimating standard foods."
        )

    if staples:
        lines.append(
            "Confirmed personal staples from this user's recent meals "
            "(ONLY log foods actually visible in today's photo; use these staples strictly "
            "to match their usual brands, units, and per-unit nutrition when that food is present):"
        )
        for staple in staples[:15]:
            unit = staple.get("unit") or "serving"
            lines.append(
                f"- {staple['name']} (1 {unit}: ~{staple['per_unit_calories']} kcal, "
                f"C {staple['per_unit_carbs_g']}g, P {staple['per_unit_protein_g']}g, "
                f"F {staple['per_unit_fat_g']}g)"
            )
    return "\n".join(lines)
