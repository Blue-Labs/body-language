"""Conversational Gemini meal logger APIs and photo follow-ups."""

from fastapi.testclient import TestClient

from body_language.auth.session import RollingSessionManager
from body_language.main import create_app
from body_language.services.meal_gemini import (
    SYSTEM_PROMPT,
    decode_meal_image,
    meal_from_gemini_payload,
    parse_gemini_meal_payload,
    parse_glycemic_guidance,
    strip_image_payload,
)
from body_language.services.meal_memory import (
    apply_swap_preset,
    detect_swap_group,
    format_pantry_prompt,
    scale_item_quantity,
)
from body_language.services.meal_vision import (
    MealAnalysisResult,
    MealItemBreakdown,
    glycemic_load_band,
)

TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class FakeGeminiMeals:
    """Deterministic Gemini stand-in for meal conversation tests."""

    model = "gemini-test"

    def __init__(self) -> None:
        self.calls = 0

    async def converse(self, image_b64, mime_type, turns, http_client=None, glycemic_status="normal"):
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
                "glycemic_load": 20.0,
                "glycemic_load_band": "high",
                "ingest_order": ["Butter", "Toast"],
                "elevated_glucose_hours": 3.0 if glycemic_status == "diabetic" else 2.5,
                "glycemic_summary": "Butter first can slow the toast starch.",
            }
        return {
            "assistant_message": "I see toast, about 160 kcal. Was any butter or oil used?",
            "needs_followup": True,
            "choices": ["None", "A little", "A tablespoon"],
            "consumed_ratio": 1.0,
            "items": items,
            "glycemic_load": 20.0,
            "glycemic_load_band": "high",
            "ingest_order": ["Toast"],
            "elevated_glucose_hours": 2.0,
            "glycemic_summary": "Toast is a refined starch, so glucose can rise quickly.",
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


def test_glycemic_load_band_uses_standard_cut_points() -> None:
    assert glycemic_load_band(10) == "low"
    assert glycemic_load_band(10.1) == "medium"
    assert glycemic_load_band(19.9) == "medium"
    assert glycemic_load_band(20) == "high"


def test_parse_glycemic_guidance_normalizes_load_order_and_duration() -> None:
    guidance = parse_glycemic_guidance(
        {
            "glycemic_load": "18.24",
            "glycemic_load_band": "low",
            "ingest_order": "salad → chicken, rice",
            "elevated_glucose_hours": 2.25,
            "glycemic_summary": "  Eat the salad first.  ",
        }
    )
    assert guidance["glycemic_load"] == 18.2
    assert guidance["glycemic_load_band"] == "medium"
    assert guidance["ingest_order"] == ["salad", "chicken", "rice"]
    assert guidance["elevated_glucose_hours"] == 2.25
    assert guidance["glycemic_summary"] == "Eat the salad first."
    meal = meal_from_gemini_payload(
        {
            "assistant_message": "Plate looks mixed.",
            "items": [
                {
                    "name": "Rice",
                    "estimated_grams": 150,
                    "calories": 195,
                    "carbs_g": 43.5,
                    "protein_g": 4.0,
                    "fat_g": 0.4,
                }
            ],
            "glycemic_load": 32,
            "ingest_order": ["Salad", "Salmon", "Rice"],
            "elevated_glucose_hours": 3,
            "glycemic_summary": "Rice last keeps the spike smaller.",
        },
        "gemini-test",
    )
    view = meal.glycemic_guidance()
    assert view["glycemic_load"] == 32.0
    assert view["glycemic_load_band"] == "high"
    assert view["ingest_order"] == ["Salad", "Salmon", "Rice"]
    meal.consumed_ratio = 0.5
    assert meal.glycemic_guidance()["glycemic_load"] == 16.0
    assert meal.glycemic_guidance()["glycemic_load_band"] == "medium"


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
        assert start_payload["glycemic_load"] == 20.0
        assert start_payload["glycemic_load_band"] == "high"
        assert start_payload["ingest_order"] == ["Toast"]
        assert start_payload["elevated_glucose_hours"] == 2.0
        meal_id = start_payload["meal_id"]
        replied = client.post(
            f"/api/v1/meals/{meal_id}/reply",
            json={"text": "A tablespoon"},
        )
        assert replied.status_code == 200
        reply_payload = replied.json()
        assert reply_payload["needs_followup"] is False
        assert reply_payload["base_totals"]["calories"] == 250
        assert reply_payload["ingest_order"] == ["Butter", "Toast"]
        assert reply_payload["elevated_glucose_hours"] == 2.5
        saved = client.post(f"/api/v1/meals/{meal_id}/save")
        assert saved.status_code == 200
        assert saved.json()["saved"] is True
        assert saved.json()["glycemic_summary"] == "Butter first can slow the toast starch."
        photo = client.get(f"/api/v1/meals/{meal_id}/photo")
        assert photo.status_code == 200
        assert photo.headers["content-type"].startswith("image/")
        assert photo.headers["x-content-type-options"] == "nosniff"
        assert photo.content.startswith(b"\x89PNG")
        chart = client.get("/api/v1/glucose/chart").json()
        logged = next(meal for meal in chart["meals"] if meal["meal_id"] == meal_id)
        assert logged["has_image"] is True
        assert logged["image_url"] == f"/api/v1/meals/{meal_id}/photo"
        assert logged["calories"] == 250
        assert logged["glycemic_summary"] == "Butter first can slow the toast starch."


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
        assert 'id="meal-glycemic"' in html
        assert 'id="meal-ingest-order"' in html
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
            assert 'id="meal-glycemic"' in html
            assert "AI Meal Logger" in html


def test_decode_meal_image_reads_png_payload() -> None:
    decoded = decode_meal_image(TINY_PNG)
    assert decoded is not None
    raw, mime = decoded
    assert mime == "image/png"
    assert raw.startswith(b"\x89PNG")
    assert decode_meal_image("not-an-image") is None
    assert decode_meal_image("bm90LWFuLWltYWdl") is None


def test_missing_meal_photo_returns_404() -> None:
    app = create_app()
    with TestClient(app) as client:
        missing = client.get("/api/v1/meals/00000000-0000-0000-0000-000000000099/photo")
        assert missing.status_code == 404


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


class PantryCapturingFakeGemini:
    """Fake Gemini client that records pantry prompts and returns structured per-item fields."""

    model = "gemini-test"

    def __init__(self) -> None:
        self.calls = 0
        self.last_pantry_prompt = ""

    async def converse(
        self,
        image_b64,
        mime_type,
        turns,
        http_client=None,
        glycemic_status="normal",
        pantry_prompt="",
    ):
        self.calls += 1
        self.last_pantry_prompt = pantry_prompt
        return {
            "assistant_message": "Looks like eggs and toast. Review below and tap Save meal.",
            "needs_followup": False,
            "choices": [],
            "consumed_ratio": 1.0,
            "items": [
                {
                    "name": "Large eggs",
                    "quantity": 2,
                    "unit": "egg",
                    "category": "egg",
                    "variant": "egg_large",
                    "estimated_grams": 100.0,
                    "calories": 144,
                    "carbs_g": 0.8,
                    "protein_g": 12.6,
                    "fat_g": 9.6,
                    "glycemic_load": 0.0,
                },
                {
                    "name": "Whole wheat toast",
                    "quantity": 1,
                    "unit": "slice",
                    "category": "bread",
                    "variant": "bread_whole_wheat",
                    "estimated_grams": 32.0,
                    "calories": 81,
                    "carbs_g": 13.8,
                    "protein_g": 4.0,
                    "fat_g": 1.1,
                    "glycemic_load": 7.0,
                },
            ],
            "glycemic_load": 7.0,
            "glycemic_load_band": "low",
            "ingest_order": ["Large eggs", "Whole wheat toast"],
            "elevated_glucose_hours": 1.5,
            "glycemic_summary": "Eggs before toast keeps the glucose rise modest.",
        }


def test_system_prompt_prevents_prose_macro_drift_and_false_logged_claims() -> None:
    lower = SYSTEM_PROMPT.lower()
    assert "do not state total calories" in lower
    assert "never say the meal is already saved or logged" in lower


def test_direct_item_edits_scale_quantity_swap_presets_and_recompute_glycemic_load() -> None:
    egg = MealItemBreakdown(
        name="Large eggs",
        estimated_grams=100.0,
        calories=144,
        carbs_g=0.8,
        protein_g=12.6,
        fat_g=9.6,
        quantity=2.0,
        unit="egg",
        glycemic_load=0.0,
        category="egg",
        variant="egg_large",
    )
    three_eggs = scale_item_quantity(egg, 3.0)
    assert three_eggs.quantity == 3.0
    assert three_eggs.calories == 216
    assert three_eggs.protein_g == 18.9

    cfia_xl = apply_swap_preset(egg, "egg_extra_large", nutrition_standard="CFIA")
    assert cfia_xl.name == "Extra-large egg"
    assert cfia_xl.calories == 180  # 2 * 90 kcal CFIA
    assert detect_swap_group(cfia_xl) == "egg"

    app = create_app()
    fake = PantryCapturingFakeGemini()
    app.state.gemini_meals = fake
    with TestClient(app) as client:
        started = client.post("/api/v1/meals/start", json={"image_b64": TINY_PNG}).json()
        meal_id = started["meal_id"]
        assert started["glycemic_load"] == 7.0
        assert started["items"][0]["swap_group"] == "egg"
        assert started["items"][1]["swap_group"] == "bread"

        # Bump toast from 1 slice to 2 slices without calling Gemini again
        calls_before = fake.calls
        edited = client.patch(
            f"/api/v1/meals/{meal_id}/items",
            json={"index": 1, "quantity": 2.0},
        )
        assert edited.status_code == 200
        body = edited.json()
        assert fake.calls == calls_before
        assert body["items"][1]["calories"] == 162
        assert body["glycemic_load"] == 14.0
        assert body["glycemic_load_band"] == "medium"

        # Swap bread to sourdough locally
        swapped = client.patch(
            f"/api/v1/meals/{meal_id}/items",
            json={"index": 1, "swap_preset": "bread_sourdough"},
        ).json()
        assert swapped["items"][1]["name"] == "Sourdough bread"
        assert swapped["items"][1]["calories"] == 190  # 2 * 95 kcal
        assert swapped["glycemic_load"] == 16.0

        # Add a curated preset (1 slice Swiss cheese) locally
        added = client.patch(
            f"/api/v1/meals/{meal_id}/items",
            json={"add_preset": "cheese_swiss"},
        ).json()
        assert len(added["items"]) == 3
        assert added["items"][2]["name"] == "Swiss cheese"
        assert added["base_totals"]["calories"] == 144 + 190 + 80

        # Exclude toast via toggle -> glycemic load updates immediately
        toggled = client.patch(
            f"/api/v1/meals/{meal_id}/items",
            json={"index": 1, "included": False},
        ).json()
        assert toggled["glycemic_load"] == 0.0
        assert toggled["glycemic_load_band"] == "low"
        assert toggled["base_totals"]["calories"] == 144 + 80


def test_meal_memory_staples_prompt_and_one_tap_clone_respect_user_preferences() -> None:
    app = create_app()
    fake = PantryCapturingFakeGemini()
    app.state.gemini_meals = fake
    with TestClient(app) as client:
        # Configure CFIA + 14-day memory window on the user profile
        pref = client.post(
            "/api/v1/profile/preferences",
            json={"meal_memory_days": 14, "nutrition_standard": "CFIA"},
        )
        assert pref.status_code == 200

        # Log and save a breakfast
        started = client.post("/api/v1/meals/start", json={"image_b64": TINY_PNG}).json()
        first_meal_id = started["meal_id"]
        # Add Swiss cheese so it becomes a remembered staple
        client.patch(
            f"/api/v1/meals/{first_meal_id}/items",
            json={"add_preset": "cheese_swiss"},
        )
        saved = client.post(f"/api/v1/meals/{first_meal_id}/save")
        assert saved.status_code == 200

        # Memory endpoint surfaces usual meal + deduplicated staples + CFIA swaps
        mem = client.get("/api/v1/meals/memory")
        assert mem.status_code == 200
        mem_body = mem.json()
        assert mem_body["meal_memory_days"] == 14
        assert mem_body["nutrition_standard"] == "CFIA"
        assert len(mem_body["usual_meals"]) == 1
        assert mem_body["usual_meals"][0]["source_meal_id"] == first_meal_id
        staple_names = {s["name"] for s in mem_body["staples"]}
        assert "Swiss cheese" in staple_names
        egg_options = {o["id"]: o for o in mem_body["swap_groups"]["egg"]["options"]}
        assert egg_options["egg_large"]["calories"] == 80  # CFIA value

        # Starting a new photo injects compact pantry + CFIA preference with anti-hallucination rule
        second = client.post("/api/v1/meals/start", json={"image_b64": TINY_PNG})
        assert second.status_code == 200
        assert "CFIA" in fake.last_pantry_prompt
        assert "ONLY log foods actually visible" in fake.last_pantry_prompt
        assert "Swiss cheese" in fake.last_pantry_prompt

        # 1-tap clone loads the saved breakfast with zero extra Gemini calls
        calls_before_clone = fake.calls
        cloned = client.post(f"/api/v1/meals/clone/{first_meal_id}")
        assert cloned.status_code == 200
        clone_body = cloned.json()
        assert fake.calls == calls_before_clone
        assert clone_body["meal_id"] != first_meal_id
        assert clone_body["saved"] is False
        assert clone_body["has_photo"] is False
        assert len(clone_body["items"]) == 3

        # Add a staple directly by key on the cloned meal and save
        swiss_key = next(s["key"] for s in mem_body["staples"] if s["name"] == "Swiss cheese")
        with_staple = client.patch(
            f"/api/v1/meals/{clone_body['meal_id']}/items",
            json={"add_staple_key": swiss_key},
        )
        assert with_staple.status_code == 200
        assert len(with_staple.json()["items"]) == 4
        saved_clone = client.post(f"/api/v1/meals/{clone_body['meal_id']}/save")
        assert saved_clone.status_code == 200
        assert saved_clone.json()["saved"] is True

        # Setting meal_memory_days to 0 turns off personal history while keeping CFIA preference
        client.post(
            "/api/v1/profile/preferences",
            json={"meal_memory_days": 0, "nutrition_standard": "CFIA"},
        )
        mem_off = client.get("/api/v1/meals/memory").json()
        assert mem_off["meal_memory_days"] == 0
        assert mem_off["usual_meals"] == []
        assert mem_off["staples"] == []
        assert "CFIA" in format_pantry_prompt([], nutrition_standard="CFIA")


def test_account_and_meal_logger_render_memory_and_quick_edit_controls() -> None:
    app = create_app()
    with TestClient(app) as client:
        html = client.get("/").text
        assert 'id="profile-meal-memory-days"' in html
        assert 'id="profile-nutrition-standard"' in html
        assert 'id="meal-usual-section"' in html
        assert 'id="meal-staple-row"' in html
        assert 'id="meal-staple-select"' in html


def test_swap_group_ignores_substring_false_positives() -> None:
    veggies = MealItemBreakdown(
        name="Steamed veggies",
        estimated_grams=80.0,
        calories=30,
        carbs_g=6.0,
        protein_g=2.0,
        fat_g=0.2,
        category="vegetable",
    )
    salmon = MealItemBreakdown(
        name="Broiled salmon",
        estimated_grams=120.0,
        calories=250,
        carbs_g=0.0,
        protein_g=28.0,
        fat_g=14.0,
        category="protein",
    )
    eggplant = MealItemBreakdown(
        name="Eggplant parmesan",
        estimated_grams=150.0,
        calories=180,
        carbs_g=12.0,
        protein_g=8.0,
        fat_g=10.0,
    )
    assert detect_swap_group(veggies) is None
    assert detect_swap_group(salmon) is None
    assert detect_swap_group(eggplant) is None
    assert detect_swap_group({"name": "Large eggs"}) == "egg"


def test_mixed_item_glycemic_loads_keep_the_meal_level_estimate() -> None:
    meal = MealAnalysisResult(
        classification="FOOD_PHOTO",
        ai_model_used="gemini-test",
        glycemic_load=32.0,
        items=[
            MealItemBreakdown(
                name="Rice",
                estimated_grams=150.0,
                calories=200,
                carbs_g=45.0,
                protein_g=4.0,
                fat_g=0.4,
            ),
            MealItemBreakdown(
                name="Swiss cheese",
                estimated_grams=28.0,
                calories=80,
                carbs_g=0.4,
                protein_g=6.0,
                fat_g=6.0,
                glycemic_load=0.0,
                category="cheese",
            ),
        ],
    )
    assert meal.glycemic_guidance()["glycemic_load"] == 32.0
    assert meal.glycemic_guidance()["glycemic_load_band"] == "high"


def test_shared_viewer_cannot_mutate_another_users_meal() -> None:
    app = create_app()
    app.state.gemini_meals = FakeGeminiMeals()
    with TestClient(app) as owner:
        created = owner.post(
            "/api/v1/profile/shares",
            json={"email": "viewer.meal@example.com", "display_name": "Viewer Meal"},
        )
        assert created.status_code == 200
        started = owner.post("/api/v1/meals/start", json={"image_b64": TINY_PNG})
        assert started.status_code == 200
        meal_id = started.json()["meal_id"]

    viewer = next(
        user
        for user in app.state.repository._memory_users.values()
        if user.email == "viewer.meal@example.com"
    )
    token, _claims = app.state.session_manager.issue_token(
        user_id=viewer.id,
        email=viewer.email,
        display_name=viewer.display_name,
        auth_method="google_oauth2",
        is_app_owner=False,
        ttl_days=7,
    )
    with TestClient(app) as viewer_client:
        viewer_client.cookies.clear()
        viewer_client.cookies.set(RollingSessionManager.COOKIE_NAME, token)
        reply = viewer_client.post(
            f"/api/v1/meals/{meal_id}/reply",
            json={"text": "A tablespoon"},
        )
        save = viewer_client.post(f"/api/v1/meals/{meal_id}/save")
        edit = viewer_client.patch(
            f"/api/v1/meals/{meal_id}/items",
            json={"index": 0, "quantity": 2.0},
        )
        portion = viewer_client.patch(
            f"/api/v1/meals/{meal_id}/portion",
            json={"consumed_ratio": 0.5},
        )
        if app.state.auth_enforced:
            assert reply.status_code == 404
            assert save.status_code == 404
            assert edit.status_code == 404
            assert portion.status_code == 404
        else:
            assert reply.status_code == 200
            assert save.status_code == 200
