"""Biometric unit conversion helpers (glucose mg/dL <-> mmol/L, weight kg <-> lbs, temp C <-> F)."""

from typing import Literal

GLUCOSE_MMOL_FACTOR: float = 18.0182
KG_TO_LBS_FACTOR: float = 2.20462262185


def convert_glucose(value: float, target_unit: Literal["mg/dL", "mmol/L"]) -> float:
    """Converts canonical mg/dL to mmol/L or returns rounded mg/dL."""
    if target_unit == "mmol/L":
        return round(value / GLUCOSE_MMOL_FACTOR, 1)
    return round(value, 0)


def convert_weight_from_kg(weight_kg: float, target_unit: Literal["kg", "lbs"]) -> float:
    """Converts canonical kilograms to pounds or returns rounded kg."""
    if target_unit == "lbs":
        return round(weight_kg * KG_TO_LBS_FACTOR, 1)
    return round(weight_kg, 2)


def convert_temp_from_c(temp_c: float, target_unit: Literal["C", "F"]) -> float:
    """Converts canonical Celsius to Fahrenheit or returns rounded Celsius."""
    if target_unit == "F":
        return round((temp_c * 9.0 / 5.0) + 32.0, 1)
    return round(temp_c, 2)
