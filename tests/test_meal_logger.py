"""Conversational Gemini meal logger APIs and photo follow-ups."""

from fastapi.testclient import TestClient

from body_language.main import create_app
from body_language.services.meal_gemini import parse_gemini_meal_payload, strip_image_payload

TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class FakeGeminiMeals:
    """Deterministic Gemini stand-in for meal conversation tests."""

    model = "gemini-test"

    def __init__(self) -> None:
        self.calls = 0

    async def converse(self, image_b64, mime_type, turns, http_client=None):
        self.calls += 1
        user_text = " ".join(turn.text for turn in turns if turn.role == "user").lower()
        butter = 90 if "tablespoon" in user_text or "butter" in user_text else 0
        items = [
            {
                "name": "Toast",
                "estimated_grams": 60,
                "calories": 160 + butter,
                "carbs_g": 28.0,
                "protein_g": 5.0,
                "fat_g": 2.0 + (11.0 if butter else 0.0),
            }
        ]
        if butter:
            return {
                "assistant_message": "Got it. Toast with a tablespoon of butter is about 250 kcal.",
                "needs_followup": False,
                "choices": [],
                "consumed_ratio": 1.0,
                "items": items,
            }
        return {
            "assistant_message": "I see toast, about 160 kcal. Was any butter or oil used?",
            "needs_followup": True,
            "choices": ["None", "A little", "A tablespoon"],
            "consumed_ratio": 1.0,
            "items": items,
        }


def test_strip_image_payload_reads_data_url() -> None:
    cleaned, mime = strip_image_payload(TINY_PNG)
    assert mime == "image/png"
    assert cleaned.startswith("iVBOR")


def test_parse_gemini_meal_payload_reads_candidate_json() -> None:
    payload = parse_gemini_meal_payload(
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": '{"assistant_message":"Hi","needs_followup":false,"choices":[],"items":[]}'
                            }
                        ]
                    }
                }
            ]
        }
    )
    assert payload["assistant_message"] == "Hi"


def test_meal_conversation_asks_about_butter_then_saves() -> None:
    app = create_app()
    app.state.gemini_meals = FakeGeminiMeals()
    with TestClient(app) as client:
        ready = client.get("/api/v1/meals/ready")
        assert ready.status_code == 200
        assert ready.json()["gemini_configured"] is True
        started = client.post("/api/v1/meals/start", json={"image_b64": TINY_PNG})
        assert started.status_code == 200
        start_payload = started.json()
        assert start_payload["needs_followup"] is True
        assert "butter" in start_payload["assistant_message"].lower()
        assert "A tablespoon" in start_payload["choices"]
        meal_id = start_payload["meal_id"]
        replied = client.post(
            f"/api/v1/meals/{meal_id}/reply",
            json={"text": "A tablespoon"},
        )
        assert replied.status_code == 200
        reply_payload = replied.json()
        assert reply_payload["needs_followup"] is False
        assert reply_payload["base_totals"]["calories"] == 250
        saved = client.post(f"/api/v1/meals/{meal_id}/save")
        assert saved.status_code == 200
        assert saved.json()["saved"] is True


def test_meal_start_requires_gemini_when_unconfigured() -> None:
    app = create_app()
    app.state.gemini_meals = None
    app.state.gemini_api_key = None
    with TestClient(app) as client:
        app.state.gemini_meals = None
        app.state.gemini_api_key = None
        existing = app.state.tunables._cache.get("ai.gemini_api_key")
        if existing is not None:
            existing.value = ""
        started = client.post("/api/v1/meals/start", json={"image_b64": TINY_PNG})
        assert started.status_code == 503


def test_dashboard_includes_conversational_meal_logger() -> None:
    app = create_app()
    with TestClient(app) as client:
        html = client.get("/").text
        assert 'id="meal-photo-input"' in html
        assert 'id="meal-take-photo"' in html
        assert 'id="meal-chat"' in html
        assert "Save meal" in html
        assert 'id="gemini-tunable-input"' in html
        assert 'id="gemini-key-input"' not in html
        assert "Runtime Tunables" in html


def test_meal_logger_overlay_is_available_on_chart_and_setup_pages() -> None:
    app = create_app()
    with TestClient(app) as client:
        for path in ("/charts/glucose", "/setup"):
            html = client.get(path).text
            assert 'id="modal-meal-logger"' in html
            assert 'id="meal-take-photo"' in html
            assert 'id="meal-photo-input"' in html
            assert "AI Meal Logger" in html


def test_gemini_api_key_tunable_is_write_only() -> None:
    secret = "gemini-test-secret-key"
    app = create_app()
    with TestClient(app) as client:
        saved = client.patch(
            "/api/v1/tunables",
            json={"key": "ai.gemini_api_key", "value": secret},
        )
        assert saved.status_code == 200
        assert saved.json()["value"] == "Set"
        assert secret not in saved.text
        listed = client.get("/api/v1/tunables")
        assert listed.status_code == 200
        items = {item["key"]: item for item in listed.json()["tunables"]}
        assert items["ai.gemini_api_key"]["value"] == "Set"
        assert items["ai.gemini_api_key"]["secret"] is True
        assert secret not in listed.text
        html = client.get("/").text
        assert secret not in html
        assert 'data-telemetry-id="tunable-ai.gemini_api_key">Set<' in html
        ready = client.get("/api/v1/meals/ready")
        assert ready.status_code == 200
        assert ready.json()["gemini_configured"] is True
