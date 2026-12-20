"""Gemini meal-photo analysis and short conversational follow-ups."""

import json
from typing import Any
from uuid import uuid4

try:
    import httpx2 as httpx
except ImportError:
    import httpx  # type: ignore[no-redef]

from pydantic import BaseModel, Field

from body_language.core.crypto import UTCModel
from body_language.services.meal_vision import MealAnalysisResult, MealItemBreakdown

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
                    "estimated_grams": {"type": "number"},
                    "calories": {"type": "integer"},
                    "carbs_g": {"type": "number"},
                    "protein_g": {"type": "number"},
                    "fat_g": {"type": "number"},
                },
                "required": [
                    "name",
                    "estimated_grams",
                    "calories",
                    "carbs_g",
                    "protein_g",
                    "fat_g",
                ],
            },
        },
    },
    "required": ["assistant_message", "needs_followup", "choices", "items"],
}

SYSTEM_PROMPT = """You are a friendly meal logger for Body Language.
Look at the plate photo and identify the foods.
Estimate portions, calories, carbs, protein, and fat.
Keep the reply short and conversational, like a helpful person at the table.
If cooking fat, butter, oil, sauce, dressing, drink, or how much was eaten is unclear, ask one easy question.
Offer 3 to 5 tap-friendly choices when you ask a question.
Do not ask for grams unless the user already talks that way.
If the user answers, update the foods and calories, then either ask one remaining easy question or confirm the meal.
Never invent a branded nutrition label unless it is visible.
"""


class MealChatTurn(BaseModel):
    """One user or assistant turn in a meal conversation."""

    role: str
    text: str


class MealConversation(UTCModel):
    """In-progress photo meal with Gemini follow-ups, saved only after confirmation."""

    meal: MealAnalysisResult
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
    ) -> dict[str, Any]:
        """Sends the photo and chat so far, then returns structured meal JSON."""
        parts: list[dict[str, Any]] = [
            {"text": SYSTEM_PROMPT},
            {"inline_data": {"mime_type": mime_type, "data": image_b64}},
        ]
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
        items.append(
            MealItemBreakdown(
                name=str(raw.get("name") or "Food"),
                estimated_grams=max(0.0, float(raw.get("estimated_grams") or 0.0)),
                calories=max(0, int(round(float(raw.get("calories") or 0)))),
                carbs_g=max(0.0, float(raw.get("carbs_g") or 0.0)),
                protein_g=max(0.0, float(raw.get("protein_g") or 0.0)),
                fat_g=max(0.0, float(raw.get("fat_g") or 0.0)),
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
    return MealAnalysisResult(
        meal_id=uuid4(),
        classification="FOOD_PHOTO",
        ai_model_used=f"gemini:{model}",
        consumed_ratio=ratio,
        items=items,
        notes=str(payload.get("assistant_message") or "") or None,
    )


def conversation_view(conversation: MealConversation) -> dict[str, Any]:
    """Serializes a meal conversation for the logger UI."""
    meal = conversation.meal
    return {
        "meal_id": str(meal.meal_id),
        "assistant_message": conversation.assistant_message,
        "needs_followup": conversation.needs_followup,
        "choices": list(conversation.choices),
        "turns": [turn.model_dump() for turn in conversation.turns],
        "items": [item.model_dump() for item in meal.items],
        "base_totals": meal.base_totals,
        "effective_macros": meal.effective_macros(),
        "saved": conversation.saved,
        "ai_model_used": meal.ai_model_used,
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
