"""
CarnaticAI Practice Evaluator Service

Pure functional module for scoring and validating student practice attempts,
swara retries, and complete sequence runs based on the Phase 2B-1B specification.
"""

import math
import re
from typing import Dict, Any, List, Optional, Tuple


# Threshold constants based on Phase 2B-1B specification
ACCURACY_TOLERANCE_CENTS = 10.0      # In-tune deadband: deviation <= 10 cents earns 100%
ACCURACY_ZERO_BOUNDARY_CENTS = 50.0  # Deviation >= 50 cents earns 0%
PROGRESSION_MAX_DEVIATION = 50.0    # Deviation must be strictly < 50 cents to advance
PROGRESSION_MAX_STD_DEV = 35.0      # Stability threshold: std dev <= 35 cents to advance
MINIMUM_HOLD_DURATION_MS = 550.0    # Minimum hold duration in ms (nominally 600 ms)

STABILITY_PERFECT_CENTS = 8.0       # Std dev <= 8 cents earns 100%
STABILITY_MAX_VALID_CENTS = 35.0    # Std dev at 35 cents earns 25%, > 35 cents earns 0%

RETRY_PENALTY_PER_ATTEMPT = 0.10    # 10% deduction per retry
RETRY_FACTOR_FLOOR = 0.60           # Minimum retry multiplier (floor of 60%)

WEIGHT_ACCURACY = 0.65              # 65% weight on intonation accuracy
WEIGHT_STABILITY = 0.35             # 35% weight on pitch stability during hold

# Strict Carnatic swara base family patterns (S, R, G, M, P, D, N)
SWARA_FAMILY_PATTERNS = {
    "Sa": re.compile(r"^S(A)?(1|2)?$"),
    "Ri": re.compile(r"^R(I|E|EE|U|A)?(1|2|3)?$"),
    "Ga": re.compile(r"^G(A|E|EE|I|U)?(1|2|3)?$"),
    "Ma": re.compile(r"^M(A|E|EE|I|U)?(1|2)?$"),
    "Pa": re.compile(r"^P(A)?(1|2)?$"),
    "Da": re.compile(r"^(D|DH)(A|E|EE|I|U)?(1|2|3)?$"),
    "Ni": re.compile(r"^N(I|E|EE|U|A)?(1|2|3)?$"),
}


def get_swara_base_family(swara: str) -> str:
    """
    Extracts the root Carnatic swara family name (Sa, Ri, Ga, Ma, Pa, Da, Ni)
    ignoring ornamentation, octave signs, accents, case, and variations.
    Returns empty string if swara is not a recognized Carnatic swara family.
    """
    if not swara or not isinstance(swara, str):
        return ""

    clean = swara.strip().lstrip("~")
    # Normalize special unicode dotted characters for upper/lower octaves
    clean = clean.replace("Ṡ", "S").replace("ṡ", "S") \
                 .replace("Ṣ", "S").replace("ṣ", "S") \
                 .replace("Ṗ", "P").replace("ṗ", "P") \
                 .replace("P̣", "P").replace("p̣", "P")

    # Normalize special characters, accents, and octave indicators
    for ch in [".", "'", "’", "′", "`", "^", "_", "+", "*", "-", "#", "/", "\\"]:
        clean = clean.replace(ch, "")
    clean = clean.upper()

    if not clean:
        return ""

    for family, pattern in SWARA_FAMILY_PATTERNS.items():
        if pattern.match(clean):
            return family

    return ""


def swaras_match(target: str, student: str) -> bool:
    """
    Determines if student's detected swara matches the target expected swara.
    Handles exact matches, case insensitivity, and base family equivalence (e.g. 'S' == 'Sa').
    Both target and student must resolve to a recognized Carnatic swara family.
    """
    if not target or not student or not isinstance(target, str) or not isinstance(student, str):
        return False

    t_base = get_swara_base_family(target)
    s_base = get_swara_base_family(student)

    if not t_base or not s_base:
        return False

    return t_base == s_base


def calculate_accuracy_score(mean_cents_deviation: float, detected_swara: str, expected_swara: str) -> float:
    """
    Calculates pitch accuracy score [0.0, 100.0] based on absolute mean cents deviation.

    - If swaras do not match: 0.0
    - If |cents| <= 10.0: 100.0
    - If 10.0 < |cents| < 50.0: linear degradation to 0 at 50.0
    - If |cents| >= 50.0: 0.0
    """
    if not swaras_match(expected_swara, detected_swara):
        return 0.0

    if isinstance(mean_cents_deviation, bool) or mean_cents_deviation is None or not isinstance(mean_cents_deviation, (int, float)):
        return 0.0
    if math.isnan(mean_cents_deviation) or math.isinf(mean_cents_deviation):
        return 0.0

    delta = abs(float(mean_cents_deviation))
    if delta <= ACCURACY_TOLERANCE_CENTS:
        return 100.0
    elif delta < ACCURACY_ZERO_BOUNDARY_CENTS:
        # Linear descent from 100 at 10 cents to 0 at 50 cents:
        # (50 - delta) / (50 - 10) * 100 = (50 - delta) / 40 * 100
        score = ((ACCURACY_ZERO_BOUNDARY_CENTS - delta) / (ACCURACY_ZERO_BOUNDARY_CENTS - ACCURACY_TOLERANCE_CENTS)) * 100.0
        return max(0.0, min(100.0, float(score)))
    else:
        return 0.0


def calculate_stability_score(cents_std_dev: float) -> float:
    """
    Calculates pitch stability score [0.0, 100.0] based on cents standard deviation.

    - If std_dev <= 8.0: 100.0
    - If 8.0 < std_dev <= 35.0: decreases linearly from 100.0 to 25.0
    - If std_dev > 35.0: 0.0 (unstable vocal control)
    """
    if isinstance(cents_std_dev, bool) or cents_std_dev is None or not isinstance(cents_std_dev, (int, float)):
        return 0.0
    if math.isnan(cents_std_dev) or math.isinf(cents_std_dev) or cents_std_dev < 0:
        return 0.0

    sigma = float(cents_std_dev)
    if sigma <= STABILITY_PERFECT_CENTS:
        return 100.0
    elif sigma <= STABILITY_MAX_VALID_CENTS:
        # Linear descent: at 8.0 -> 100.0, at 35.0 -> 25.0 (span of 75.0 points over 27.0 cents)
        score = 100.0 - ((sigma - STABILITY_PERFECT_CENTS) / (STABILITY_MAX_VALID_CENTS - STABILITY_PERFECT_CENTS)) * 75.0
        return max(0.0, min(100.0, float(score)))
    else:
        return 0.0


def calculate_retry_factor(attempt_count: int) -> float:
    """
    Calculates retry multiplier [0.60, 1.0] based on total attempts for a swara position.

    - 1st try (attempt_count <= 1): 1.00 (no reduction)
    - 2nd try: 0.90 (10% reduction)
    - 3rd try: 0.80
    - 4th try: 0.70
    - 5th try or more: 0.60 (floored at 60%)
    """
    if isinstance(attempt_count, bool) or attempt_count is None or not isinstance(attempt_count, int) or attempt_count <= 1:
        return 1.0

    factor = 1.0 - (RETRY_PENALTY_PER_ATTEMPT * (attempt_count - 1))
    return float(max(RETRY_FACTOR_FLOOR, factor))


def validate_attempt(attempt_data: Dict[str, Any], expected_swara: str) -> Dict[str, Any]:
    """
    Validates attempt telemetry from client against schema and expected lesson swara.
    Rejects missing, malformed, non-finite, boolean, or unrealistic telemetry.

    Returns a sanitized copy of attempt data with properly typed numbers.
    Raises ValueError with a clear descriptive message if validation fails.
    """
    if not isinstance(attempt_data, dict):
        raise ValueError("Attempt telemetry must be a JSON dictionary.")

    if not expected_swara or not isinstance(expected_swara, str):
        raise ValueError("A valid expected_swara string must be provided.")

    if not get_swara_base_family(expected_swara):
        raise ValueError(f"Lesson expected_swara '{expected_swara}' is not a recognized Carnatic swara.")

    # 1. Swara string validation
    exp_swara = attempt_data.get("expected_swara")
    if not exp_swara or not isinstance(exp_swara, str):
        raise ValueError("Missing or invalid 'expected_swara' in attempt telemetry.")

    if not swaras_match(expected_swara, exp_swara):
        raise ValueError(
            f"Attempt expected_swara '{exp_swara}' does not match lesson target '{expected_swara}'."
        )

    det_swara = attempt_data.get("detected_swara")
    if det_swara is not None:
        if not isinstance(det_swara, str):
            raise ValueError("Invalid type for 'detected_swara' (must be a string or null).")
        stripped_det = det_swara.strip()
        # Non-empty detected swara must be a recognized legitimate Carnatic swara family
        if stripped_det and not get_swara_base_family(stripped_det):
            raise ValueError(f"Invalid Carnatic swara '{det_swara}' for 'detected_swara'.")

    # 2. Numeric field validation: mean_cents_deviation (explicit boolean rejection)
    if "mean_cents_deviation" not in attempt_data or attempt_data["mean_cents_deviation"] is None:
        raise ValueError("Missing required field 'mean_cents_deviation'.")
    raw_mean_cents = attempt_data["mean_cents_deviation"]
    if isinstance(raw_mean_cents, bool) or not isinstance(raw_mean_cents, (int, float)) or math.isnan(raw_mean_cents) or math.isinf(raw_mean_cents):
        raise ValueError("Field 'mean_cents_deviation' must be a finite number.")
    mean_cents = float(raw_mean_cents)
    if not (-1200.0 <= mean_cents <= 1200.0):
        raise ValueError(f"'mean_cents_deviation' ({mean_cents}) outside realistic bounds [-1200, 1200].")

    # 3. Numeric field validation: cents_std_dev (explicit boolean rejection)
    if "cents_std_dev" not in attempt_data or attempt_data["cents_std_dev"] is None:
        raise ValueError("Missing required field 'cents_std_dev'.")
    raw_std = attempt_data["cents_std_dev"]
    if isinstance(raw_std, bool) or not isinstance(raw_std, (int, float)) or math.isnan(raw_std) or math.isinf(raw_std):
        raise ValueError("Field 'cents_std_dev' must be a finite number.")
    cents_std = float(raw_std)
    if not (0.0 <= cents_std <= 300.0):
        raise ValueError(f"'cents_std_dev' ({cents_std}) outside realistic bounds [0, 300].")

    # 4. Numeric field validation: duration_ms (explicit boolean rejection)
    if "duration_ms" not in attempt_data or attempt_data["duration_ms"] is None:
        raise ValueError("Missing required field 'duration_ms'.")
    raw_dur = attempt_data["duration_ms"]
    if isinstance(raw_dur, bool) or not isinstance(raw_dur, (int, float)) or math.isnan(raw_dur) or math.isinf(raw_dur):
        raise ValueError("Field 'duration_ms' must be a finite number.")
    duration = float(raw_dur)
    if not (0.0 <= duration <= 60000.0):
        raise ValueError(f"'duration_ms' ({duration}) outside realistic bounds [0, 60000].")

    # 5. Optional metadata checks: swara_index, attempt_number
    swara_index = attempt_data.get("swara_index")
    if swara_index is not None:
        if isinstance(swara_index, bool) or not isinstance(swara_index, int) or swara_index < 0:
            raise ValueError(f"'swara_index' must be a non-negative integer, got {swara_index}.")

    attempt_number = attempt_data.get("attempt_number")
    if attempt_number is not None:
        if isinstance(attempt_number, bool) or not isinstance(attempt_number, int) or attempt_number < 1:
            raise ValueError(f"'attempt_number' must be an integer >= 1, got {attempt_number}.")

    return {
        "swara_index": swara_index,
        "expected_swara": exp_swara.strip(),
        "detected_swara": det_swara.strip() if det_swara and det_swara.strip() else None,
        "attempt_number": attempt_number or 1,
        "mean_cents_deviation": mean_cents,
        "cents_std_dev": cents_std,
        "duration_ms": duration
    }


def evaluate_swara_attempt(
    attempt_data: Dict[str, Any],
    expected_swara: str,
    attempt_count: int = 1
) -> Dict[str, Any]:
    """
    Evaluates an individual swara attempt telemetry record.

    Distinguishes:
    - wrong_note: detected swara does not match expected target.
    - incomplete_hold: swaras match, but duration_ms < 550 ms.
    - progression_valid: swaras match, duration >= 550 ms, |cents| < 50, std_dev <= 35.

    Calculates authoritative accuracy, stability, composite quality, retry factor,
    final swara score, and feedback label.
    """
    cleaned = validate_attempt(attempt_data, expected_swara)

    det_swara = cleaned["detected_swara"]
    exp_swara = cleaned["expected_swara"]
    mean_cents = cleaned["mean_cents_deviation"]
    std_cents = cleaned["cents_std_dev"]
    duration = cleaned["duration_ms"]

    # 1. Swara match check
    is_match = bool(det_swara and swaras_match(exp_swara, det_swara))

    # 2. Progression criteria checks
    is_hold_sufficient = duration >= MINIMUM_HOLD_DURATION_MS
    is_pitch_acceptable = abs(mean_cents) < PROGRESSION_MAX_DEVIATION
    is_stable_acceptable = std_cents <= PROGRESSION_MAX_STD_DEV

    is_progression_valid = is_match and is_hold_sufficient and is_pitch_acceptable and is_stable_acceptable

    # 3. Scores calculation
    accuracy = calculate_accuracy_score(mean_cents, det_swara or "", exp_swara)
    stability = calculate_stability_score(std_cents) if is_match else 0.0

    if is_match:
        composite = (WEIGHT_ACCURACY * accuracy) + (WEIGHT_STABILITY * stability)
    else:
        composite = 0.0

    retry_factor = calculate_retry_factor(attempt_count)
    final_score = composite * retry_factor if is_progression_valid else 0.0

    # 4. Feedback label determination
    if not is_match:
        feedback_label = "wrong_note"
    elif not is_hold_sufficient:
        feedback_label = "incomplete_hold"
    elif abs(mean_cents) >= PROGRESSION_MAX_DEVIATION:
        feedback_label = "sharp" if mean_cents > 0 else "flat"
    elif std_cents > PROGRESSION_MAX_STD_DEV:
        feedback_label = "unstable"
    else:
        # Progression valid feedback category
        if abs(mean_cents) <= 25.0 and std_cents <= 20.0:
            feedback_label = "in_tune"
        elif mean_cents > 25.0:
            feedback_label = "sharp"
        elif mean_cents < -25.0:
            feedback_label = "flat"
        elif std_cents > 20.0:
            feedback_label = "unstable"
        else:
            feedback_label = "in_tune"

    return {
        "swara_index": cleaned["swara_index"],
        "expected_swara": exp_swara,
        "detected_swara": det_swara,
        "attempt_number": attempt_count,
        "duration_ms": round(duration, 2),
        "mean_cents_deviation": round(mean_cents, 2),
        "cents_std_dev": round(std_cents, 2),
        "is_progression_valid": is_progression_valid,
        "accuracy_score": round(accuracy, 2),
        "stability_score": round(stability, 2),
        "composite_score": round(composite, 2),
        "retry_factor": round(retry_factor, 2),
        "final_score": round(final_score, 2),
        "feedback_label": feedback_label
    }


def evaluate_run(
    total_expected_swaras: int,
    swara_scores: List[float],
    completed_swaras_count: Optional[int] = None
) -> Dict[str, Any]:
    """
    Evaluates an entire practice sequence run, computing the progress-weighted overall score.

    - total_expected_swaras: Total notes in the lesson sequence (N > 0).
    - swara_scores: List of scores for completed/evaluated swara positions.
    - completed_swaras_count: Optional count of completed notes (defaults to len(swara_scores)).

    Sanitizes all incoming scores, clamping finite values to [0.0, 100.0].
    Uncompleted positions contribute zero.
    Returns overall_score, completed_quality_average, and completion status.
    """
    if isinstance(total_expected_swaras, bool) or not isinstance(total_expected_swaras, int) or total_expected_swaras <= 0:
        return {
            "overall_score": 0.0,
            "completed_quality_average": 0.0,
            "total_expected_swaras": max(0, total_expected_swaras if isinstance(total_expected_swaras, int) and not isinstance(total_expected_swaras, bool) else 0),
            "completed_swaras_count": 0,
            "is_complete": False
        }

    if not isinstance(swara_scores, list):
        swara_scores = []

    # Filter and sanitize scores list, strictly clamping finite values to [0.0, 100.0]
    clean_scores = []
    for s in swara_scores:
        if not isinstance(s, bool) and isinstance(s, (int, float)) and not math.isnan(s) and not math.isinf(s):
            clamped = max(0.0, min(100.0, float(s)))
            clean_scores.append(clamped)
        else:
            clean_scores.append(0.0)

    if completed_swaras_count is None or isinstance(completed_swaras_count, bool) or not isinstance(completed_swaras_count, int):
        completed_count = len(clean_scores)
    else:
        completed_count = max(0, completed_swaras_count)

    # Cap completed count at total expected
    completed_count = min(total_expected_swaras, completed_count)

    # Sum scores of completed swaras
    completed_sum = sum(clean_scores[:completed_count])

    # Progress-weighted overall score over all N expected notes
    overall_score = completed_sum / total_expected_swaras

    # Average quality among completed notes only
    if completed_count > 0:
        completed_quality_avg = completed_sum / completed_count
    else:
        completed_quality_avg = 0.0

    is_complete = completed_count >= total_expected_swaras

    return {
        "overall_score": round(overall_score, 2),
        "completed_quality_average": round(completed_quality_avg, 2),
        "total_expected_swaras": total_expected_swaras,
        "completed_swaras_count": completed_count,
        "is_complete": is_complete
    }
