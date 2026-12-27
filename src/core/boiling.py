"""
Would heating this boil it off?

A pure chemical's boiling point says little about a weak solution of it: 0.05%
formaldehyde in water does not boil at -19°C. A weak solution in water is sent
for review instead. Anything stronger, unclear or not in water is still judged
by the chemical's own boiling point.
"""

import re

from src.core.models import ExtractedChemical

DILUTE_PCT = 1.0           # at or below this, water decides when the mix boils
WATER_BOILS_C = 100.0
ROOM_C = 25.0
GAS_SOLUTION_MAX_PCT = 40.0  # stronger than any water solution of a gas we expect

_AMOUNT = re.compile(r"^\s*(?:<=?|≤)?\s*(\d*\.?\d+)\s*(%|ppm)\s*(?:w/w|w/v|v/v|wt|vol)?\s*$", re.IGNORECASE)


def _percent(concentration: str | None) -> float | None:
    """The amount as a percentage, or None for ranges, molarity and anything else unclear."""
    match = _AMOUNT.match(concentration or "")
    if not match:
        return None
    value = float(match.group(1))
    return value / 10_000 if match.group(2).lower() == "ppm" else value


def check_boiling(
    chemicals: list[ExtractedChemical], temperature_c: float, boiling_points: dict[str, float]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """
    Compare one temperature with each chemical.

    boiling_points maps lower case names to °C. Returns (hazards, reviews), each a
    list of (chemical name, sentence). A hazard rejects, a review blocks approval.
    """
    in_water = any(c.name.lower().strip() == "water" for c in chemicals)
    hazards: list[tuple[str, str]] = []
    reviews: list[tuple[str, str]] = []

    for chem in chemicals:
        bp = boiling_points.get(chem.name.lower().strip())
        if bp is None or temperature_c < bp:
            continue
        pure = f"{chem.name} boils at {bp}°C and would be heated to {temperature_c}°C"
        pct = _percent(chem.concentration)
        dilute = pct is not None and pct <= DILUTE_PCT
        gas = bp <= ROOM_C

        if in_water and temperature_c >= WATER_BOILS_C:
            hazards.append((chem.name, f"The water mix containing {chem.name} would boil at {temperature_c}°C"))
        elif dilute:
            reviews.append((chem.name, (
                f"{chem.name} at {chem.concentration} is too weak to make the mix boil at {temperature_c}°C, "
                f"but its vapour can still come off, so check ventilation and the solvent"
            )))
        elif in_water and gas and (
            (pct is not None and pct <= GAS_SOLUTION_MAX_PCT and temperature_c <= ROOM_C)
            or (pct is None and temperature_c <= ROOM_C)
        ):
            reviews.append((chem.name, (
                f"{chem.name} is a gas dissolved in water and can escape at {temperature_c}°C, "
                f"so check the strength and ventilation"
            )))
        else:
            hazards.append((chem.name, pure))

    return hazards, reviews
