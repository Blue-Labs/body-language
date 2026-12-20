"""Transparent Bioelectrical Impedance Analysis (BIA) Equations & Fitdays App Comparator."""

from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from body_language.core.crypto import UTCModel

type BiologicalSex = Literal["male", "female"]


class BiometricProfile(BaseModel):
    """User biometric constants required for BIA impedance equations."""

    height_cm: float = Field(..., gt=50.0, lt=260.0)
    birth_date: date
    biological_sex: BiologicalSex

    def age_years(self, on_date: date | None = None) -> float:
        ref = on_date or datetime.now(UTC).date()
        days = (ref - self.birth_date).days
        return round(days / 365.2425, 2)


class BIACompositionResult(UTCModel):
    """Calculated body composition metrics with full formula provenance."""

    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    weight_kg: float
    impedance_ohms: int
    bmi: float
    lean_body_mass_kg: float
    body_fat_pct: float
    muscle_mass_kg: float
    body_water_pct: float
    bone_mass_kg: float
    visceral_fat_rating: float
    bmr_kcal: int
    formulas_used: dict[str, str]


class FitdaysComparisonReport(UTCModel):
    """Side-by-side comparison of Blue Labs direct BIA math vs Fitdays app values."""

    calculated: BIACompositionResult
    fitdays_body_fat_pct: float | None = None
    fitdays_muscle_mass_kg: float | None = None
    fitdays_water_pct: float | None = None
    delta_body_fat_pct: float | None = None
    delta_muscle_mass_kg: float | None = None
    delta_water_pct: float | None = None


def body_mass_index(weight_kg: float, height_cm: float) -> float | None:
    """Returns BMI from weight and height, or None when either value is missing."""
    if weight_kg <= 0.0 or height_cm <= 50.0:
        return None
    height_m = height_cm / 100.0
    return round(weight_kg / (height_m**2), 1)


def calculate_bia_composition(
    weight_kg: float,
    impedance_ohms: int,
    profile: BiometricProfile,
    recorded_at: datetime | None = None,
) -> BIACompositionResult:
    """Computes transparent BIA metrics from raw weight (kg) and 50kHz foot-to-foot impedance (Ohms)."""
    if weight_kg <= 0:
        raise ValueError("weight_kg must be positive")
    if impedance_ohms <= 0:
        raise ValueError("impedance_ohms must be positive")

    ts = recorded_at or datetime.now(UTC)
    height_m = profile.height_cm / 100.0
    age = profile.age_years(ts.date())
    sex_flag = 1.0 if profile.biological_sex == "male" else 0.0

    bmi = round(weight_kg / (height_m**2), 2)
    ri_index = (profile.height_cm**2) / float(impedance_ohms)

    # Validated Sun / Kyle dual-compartment BIA equation for Lean Body Mass (LBM)
    lbm_raw = 0.485 * ri_index + 0.338 * weight_kg + 5.32 * sex_flag - 0.126 * age + 6.42
    lbm_kg = round(min(max(lbm_raw, weight_kg * 0.45), weight_kg * 0.96), 2)

    fat_mass_kg = max(0.0, weight_kg - lbm_kg)
    body_fat_pct = round((fat_mass_kg / weight_kg) * 100.0, 2)

    smm_factor = 0.545 if profile.biological_sex == "male" else 0.485
    muscle_mass_kg = round(lbm_kg * smm_factor, 2)

    tbw_kg = lbm_kg * 0.732
    body_water_pct = round((tbw_kg / weight_kg) * 100.0, 2)
    bone_mass_kg = round(lbm_kg * 0.052, 2)

    visceral_base = (bmi * 0.42) + (age * 0.11) + (2.2 if sex_flag else -1.1) - (ri_index * 0.08)
    visceral_fat_rating = round(max(1.0, min(30.0, visceral_base)), 1)

    # Katch-McArdle BMR
    bmr_kcal = round(370.0 + (21.6 * lbm_kg))

    formulas = {
        "bmi": "weight_kg / (height_m ^ 2)",
        "resistive_index": "(height_cm ^ 2) / impedance_ohms",
        "lean_body_mass_kg": "0.485*RI + 0.338*W + 5.32*Sex - 0.126*Age + 6.42",
        "body_fat_pct": "((W - LBM) / W) * 100",
        "muscle_mass_kg": f"LBM * {smm_factor}",
        "body_water_pct": "((LBM * 0.732) / W) * 100",
        "bmr_kcal": "370 + (21.6 * LBM) [Katch-McArdle]",
    }

    return BIACompositionResult(
        recorded_at=ts,
        weight_kg=round(weight_kg, 2),
        impedance_ohms=impedance_ohms,
        bmi=bmi,
        lean_body_mass_kg=lbm_kg,
        body_fat_pct=body_fat_pct,
        muscle_mass_kg=muscle_mass_kg,
        body_water_pct=body_water_pct,
        bone_mass_kg=bone_mass_kg,
        visceral_fat_rating=visceral_fat_rating,
        bmr_kcal=bmr_kcal,
        formulas_used=formulas,
    )


def compare_with_fitdays(
    calculated: BIACompositionResult,
    fitdays_body_fat_pct: float | None = None,
    fitdays_muscle_mass_kg: float | None = None,
    fitdays_water_pct: float | None = None,
) -> FitdaysComparisonReport:
    """Computes deltas between Blue Labs open BIA formulas and Fitdays proprietary values."""
    return FitdaysComparisonReport(
        calculated=calculated,
        fitdays_body_fat_pct=fitdays_body_fat_pct,
        fitdays_muscle_mass_kg=fitdays_muscle_mass_kg,
        fitdays_water_pct=fitdays_water_pct,
        delta_body_fat_pct=(
            round(calculated.body_fat_pct - fitdays_body_fat_pct, 2)
            if fitdays_body_fat_pct is not None
            else None
        ),
        delta_muscle_mass_kg=(
            round(calculated.muscle_mass_kg - fitdays_muscle_mass_kg, 2)
            if fitdays_muscle_mass_kg is not None
            else None
        ),
        delta_water_pct=(
            round(calculated.body_water_pct - fitdays_water_pct, 2)
            if fitdays_water_pct is not None
            else None
        ),
    )
