"""Gemini meal-photo analysis and short conversational follow-ups."""

import base64
import json
from typing import Any
from uuid import UUID, uuid4

try:
    import httpx2 as httpx
except ImportError:
    import httpx  # type: ignore[no-redef]

from pydantic import BaseModel, Field

from body_language.core.crypto import UTCModel
from body_language.services.meal_memory import detect_swap_group
from body_language.services.meal_vision import (
    MealAnalysisResult,
    MealItemBreakdown,
    glycemic_load_band,
)

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_GEMINI_MODEL = "gemini-4-neon"

MEAL_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "assistant_message": {"type": "string"},
        "needs_followup": {"type": "boolean"},
        "choices": {"type": "array", "items": {"type": "string"}},
        "consumed_ratio": {"type": "number"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "quantity": {"type": "number"},
                    "unit": {"type": "string"},
                    "category": {"type": "string"},
                    "variant": {"type": "string"},
                    "estimated_grams": {"type": "number"},
                    "calories": {"type": "integer"},
                    "carbs_g": {"type": "number"},
                    "protein_g": {"type": "number"},
                    "fat_g": {"type": "number"},
                    "glycemic_load": {"type": "number"},
                },
                "required": [
                    "name",
                    "quantity",
                    "unit",
                    "estimated_grams",
                    "calories",
                    "carbs_g",
                    "protein_g",
                    "fat_g",
                    "glycemic_load",
                ],
            },
        },
        "glycemic_load": {"type": "number"},
        "glycemic_load_band": {"type": "string"},
        "ingest_order": {"type": "array", "items": {"type": "string"}},
        "elevated_glucose_hours": {"type": "number"},
        "glycemic_summary": {"type": "string"},
    },
    "required": [
        "assistant_message",
        "needs_followup",
        "choices",
        "items",
        "glycemic_load",
        "glycemic_load_band",
        "ingest_order",
        "elevated_glucose_hours",
        "glycemic_summary",
    ],
}

SYSTEM_PROMPT = """You are a friendly meal logger for Body Language.
Look at the plate photo and identify the foods actually visible on the plate.
For each item, estimate quantity (e.g. 2), unit (e.g. egg, slice, tbsp, cup, piece, serving), optional category (one of: egg, bread, cooking_fat, cheese, milk, fruit, vegetable, protein, starch, beverage, other), estimated_grams, calories, carbs_g, protein_g, fat_g, and per-item glycemic_load.
Also estimate the meal's total glycemic_load (matching the sum of per-item glycemic_load values), the order the foods should be eaten to moderate a sugar spike, and how long blood glucose is likely to stay elevated after eating.
Glycemic load is (glycemic index × available carbohydrate grams) / 100, summed across the foods. Classify the meal as low (10 or less), medium (11 to 19), or high (20 or more).
For ingest_order, list the actual foods on the plate in the order they should be eaten: vegetables and fiber first, then protein and fat, then starches, fruit, and sweets last.
elevated_glucose_hours is how long blood sugar is expected to stay above the usual baseline after this meal. Simple sugars often settle in 1 to 2 hours. Mixed meals often last 2 to 4 hours. High-fat or very large meals can last longer.
Keep glycemic_summary to one or two plain sentences. These are estimates from the photo, not lab values.
Keep assistant_message to 1 or 2 short sentences, like a helpful person at the table.
Do NOT state total calories, carbs, protein, or fat sums in assistant_message—the app computes and displays exact totals directly from the items list.
Never say the meal is already saved or logged; the user still reviews the items and taps Save meal.
If cooking fat, butter, oil, sauce, dressing, drink, or how much was eaten is unclear, ask one easy question and offer 3 to 5 tap-friendly choices.
Do not ask for grams unless the user already talks that way.
If the user answers, update the items and glycemic estimates, then either ask one remaining easy question or invite them to review and tap Save meal.
Never invent a branded nutrition label unless it is visible or listed in the user's confirmed personal staples.
"""


class MealChatTurn(BaseModel):
    """One user or assistant turn in a meal conversation."""

    role: str
    text: str


class MealConversation(UTCModel):
    """In-progress photo meal with Gemini follow-ups, saved only after confirmation."""

    meal: MealAnalysisResult
    owner_user_id: UUID
    image_b64: str
    mime_type: str = "image/jpeg"
    turns: list[MealChatTurn] = Field(default_factory=list)
    choices: list[str] = Field(default_factory=list)
    needs_followup: bool = True
    saved: bool = False
    assistant_message: str = ""


class GeminiMealClient:
    """Calls Gemini generateContent with a plate photo and conversation history."""

    def __init__(self, api_key: str, model: str = DEFAULT_GEMINI_MODEL) -> None:
        self.api_key = api_key
        self.model = model

    async def converse(
        self,
        image_b64: str,
        mime_type: str,
        turns: list[MealChatTurn],
        http_client: httpx.AsyncClient | None = None,
        glycemic_status: str = "normal",
        pantry_prompt: str = "",
    ) -> dict[str, Any]:
        """Sends the photo and chat so far, then returns structured meal JSON."""
        status = (
            glycemic_status
            if glycemic_status in {"normal", "prediabetes", "diabetic"}
            else "normal"
        )
        parts: list[dict[str, Any]] = [
            {"text": SYSTEM_PROMPT},
            {
                "text": (
                    f"The person's glycemic status is {status}. "
                    "Use that when estimating how long glucose stays elevated."
                )
            },
        ]
        if pantry_prompt.strip():
            parts.append({"text": pantry_prompt.strip()})
        parts.append({"inline_data": {"mime_type": mime_type, "data": image_b64}})
        for turn in turns:
            speaker = "User" if turn.role == "user" else "Assistant"
            parts.append({"text": f"{speaker}: {turn.text}"})
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": MEAL_RESPONSE_SCHEMA,
                "temperature": 0.3,
            },
        }
        url = GEMINI_ENDPOINT.format(model=self.model)
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        if http_client is not None:
            response = await http_client.post(url, json=payload, headers=headers, timeout=45.0)
        else:
            async with httpx.AsyncClient(http2=True, timeout=45.0) as client:
                response = await client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        return parse_gemini_meal_payload(response.json())


def strip_image_payload(image_b64: str) -> tuple[str, str]:
    """Removes a data-URL prefix and guesses the image MIME type."""
    cleaned = image_b64.strip()
    mime_type = "image/jpeg"
    if cleaned.startswith("data:") and "," in cleaned:
        header, cleaned = cleaned.split(",", 1)
        if "image/png" in header:
            mime_type = "image/png"
        elif "image/webp" in header:
            mime_type = "image/webp"
        elif "image/jpeg" in header or "image/jpg" in header:
            mime_type = "image/jpeg"
    elif cleaned.startswith("iVBOR"):
        mime_type = "image/png"
    elif cleaned.startswith("UklGR"):
        mime_type = "image/webp"
    return cleaned, mime_type


MAX_MEAL_IMAGE_BYTES = 2_500_000


def decode_meal_image(
    image_b64: str, max_bytes: int = MAX_MEAL_IMAGE_BYTES
) -> tuple[bytes, str] | None:
    """Decodes a meal photo payload, rejecting empty or oversized images."""
    cleaned, _declared_mime = strip_image_payload(image_b64)
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except ValueError, TypeError:
        return None
    if not raw or len(raw) > max_bytes:
        return None
    if raw.startswith(b"\xff\xd8\xff"):
        return raw, "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return raw, "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return raw, "image/webp"
    return None


def parse_gemini_meal_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Extracts JSON from a Gemini generateContent response."""
    candidates = payload.get("candidates") or []
    if not candidates:
        raise ValueError("Gemini returned no meal analysis")
    parts = (((candidates[0] or {}).get("content") or {}).get("parts")) or []
    text = ""
    for part in parts:
        if part.get("text"):
            text = str(part["text"])
            break
    if not text:
        raise ValueError("Gemini returned an empty meal analysis")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned.replace("json", "", 1).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Gemini meal analysis was not an object")
    return parsed


def meal_from_gemini_payload(payload: dict[str, Any], model: str) -> MealAnalysisResult:
    """Builds a MealAnalysisResult from Gemini's structured meal JSON."""
    items: list[MealItemBreakdown] = []
    for raw in payload.get("items") or []:
        qty_raw = raw.get("quantity")
        try:
            quantity = 1.0 if qty_raw is None or qty_raw == "" else max(0.0, float(qty_raw))
        except (TypeError, ValueError):
            quantity = 1.0
        if quantity == 0.0:
            quantity = 1.0
        gl_raw = raw.get("glycemic_load")
        item_gl: float | None
        try:
            item_gl = None if gl_raw is None or gl_raw == "" else min(250.0, max(0.0, float(gl_raw)))
        except (TypeError, ValueError):
            item_gl = None
        unit = str(raw.get("unit") or "").strip() or None
        category = str(raw.get("category") or "").strip() or None
        variant = str(raw.get("variant") or "").strip() or None
        items.append(
            MealItemBreakdown(
                name=str(raw.get("name") or "Food"),
                estimated_grams=max(0.0, float(raw.get("estimated_grams") or 0.0)),
                calories=max(0, int(round(float(raw.get("calories") or 0)))),
                carbs_g=max(0.0, float(raw.get("carbs_g") or 0.0)),
                protein_g=max(0.0, float(raw.get("protein_g") or 0.0)),
                fat_g=max(0.0, float(raw.get("fat_g") or 0.0)),
                quantity=round(quantity, 2),
                unit=unit,
                glycemic_load=None if item_gl is None else round(item_gl, 1),
                category=category,
                variant=variant,
            )
        )
    if not items:
        items.append(
            MealItemBreakdown(
                name="Unidentified plate",
                estimated_grams=0.0,
                calories=0,
                carbs_g=0.0,
                protein_g=0.0,
                fat_g=0.0,
            )
        )
    ratio = float(payload.get("consumed_ratio") or 1.0)
    ratio = min(3.0, max(0.0, ratio))
    guidance = parse_glycemic_guidance(payload)
    return MealAnalysisResult(
        meal_id=uuid4(),
        classification="FOOD_PHOTO",
        ai_model_used=f"gemini:{model}",
        consumed_ratio=ratio,
        items=items,
        notes=str(payload.get("assistant_message") or "") or None,
        glycemic_load=guidance["glycemic_load"],
        glycemic_load_band=guidance["glycemic_load_band"],
        ingest_order=guidance["ingest_order"],
        elevated_glucose_hours=guidance["elevated_glucose_hours"],
        glycemic_summary=guidance["glycemic_summary"],
    )


def parse_glycemic_guidance(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalizes Gemini glycemic estimates, filling the band from the load when needed."""
    load_raw = payload.get("glycemic_load")
    load: float | None
    try:
        load = None if load_raw is None or load_raw == "" else max(0.0, float(load_raw))
    except (TypeError, ValueError):
        load = None
    if load is not None:
        load = min(250.0, load)
    hours_raw = payload.get("elevated_glucose_hours")
    hours: float | None
    try:
        hours = None if hours_raw is None or hours_raw == "" else max(0.0, float(hours_raw))
    except (TypeError, ValueError):
        hours = None
    if hours is not None:
        hours = min(12.0, hours)
    order: list[str] = []
    raw_order = payload.get("ingest_order") or []
    if isinstance(raw_order, str):
        raw_order = [part.strip() for part in raw_order.replace("→", ",").split(",")]
    if isinstance(raw_order, list):
        order = [str(step).strip() for step in raw_order if str(step).strip()]
    summary = str(payload.get("glycemic_summary") or "").strip() or None
    band = glycemic_load_band(load) if load is not None else None
    return {
        "glycemic_load": None if load is None else round(load, 1),
        "glycemic_load_band": band,
        "ingest_order": order,
        "elevated_glucose_hours": None if hours is None else round(hours, 2),
        "glycemic_summary": summary,
    }


def conversation_view(conversation: MealConversation) -> dict[str, Any]:
    """Serializes a meal conversation for the logger UI."""
    meal = conversation.meal
    serialized_items: list[dict[str, Any]] = []
    for idx, item in enumerate(meal.items):
        dumped = item.model_dump()
        dumped["index"] = idx
        dumped["swap_group"] = detect_swap_group(item)
        serialized_items.append(dumped)
    return {
        "meal_id": str(meal.meal_id),
        "assistant_message": conversation.assistant_message,
        "needs_followup": conversation.needs_followup,
        "choices": list(conversation.choices),
        "turns": [turn.model_dump() for turn in conversation.turns],
        "items": serialized_items,
        "base_totals": meal.base_totals,
        "effective_macros": meal.effective_macros(),
        "saved": conversation.saved,
        "ai_model_used": meal.ai_model_used,
        "has_photo": bool(conversation.image_b64),
        **meal.glycemic_guidance(),
    }


def apply_gemini_update(
    conversation: MealConversation, payload: dict[str, Any], model: str
) -> None:
    """Updates an in-progress conversation from a Gemini meal payload."""
    meal = meal_from_gemini_payload(payload, model)
    meal.meal_id = conversation.meal.meal_id
    meal.recorded_at = conversation.meal.recorded_at
    conversation.meal = meal
    conversation.assistant_message = str(payload.get("assistant_message") or "Here's what I see.")
    conversation.needs_followup = bool(payload.get("needs_followup"))
    conversation.choices = [
        str(choice) for choice in (payload.get("choices") or []) if str(choice).strip()
    ]
    conversation.turns.append(MealChatTurn(role="assistant", text=conversation.assistant_message))
