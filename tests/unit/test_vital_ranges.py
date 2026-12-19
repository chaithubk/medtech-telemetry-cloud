"""Boundary tests for the shared vitals validity ranges.

Limits mirror medtech-telemetry-contract docs/adr/0002-vitals-validity-ranges.md. Each limit is
accepted (inclusive) and the value just outside it is rejected.
"""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from api.models.mqtt_payload import VITAL_RANGES, VitalPayload

ADR_LIMITS = {
    "hr": (20, 300),
    "bp_sys": (30, 300),
    "bp_dia": (10, 200),
    "o2_sat": (30, 100),
    "temperature": (25, 45),
    "respiratory_rate": (2, 80),
    "wbc": (0.1, 500),
    "lactate": (0.1, 30),
    "creatinine": (0.1, 30),
    "sirs_score": (0, 4),
    "qsofa_score": (0, 3),
}
EPS = 0.01
EXAMPLE = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "contracts" / "vitals.example.json").read_text()
)


def _build(**overrides) -> VitalPayload:
    return VitalPayload(**{**EXAMPLE, **overrides})


def test_ranges_match_adr():
    assert {k: tuple(v) for k, v in VITAL_RANGES.items()} == ADR_LIMITS


@pytest.mark.parametrize("field", sorted(ADR_LIMITS))
def test_limits_inclusive(field):
    lo, hi = ADR_LIMITS[field]
    _build(**{field: lo})
    _build(**{field: hi})


@pytest.mark.parametrize("field", sorted(ADR_LIMITS))
def test_below_min_rejected(field):
    with pytest.raises(ValidationError, match="out of range"):
        _build(**{field: ADR_LIMITS[field][0] - EPS})


@pytest.mark.parametrize("field", sorted(ADR_LIMITS))
def test_above_max_rejected(field):
    with pytest.raises(ValidationError, match="out of range"):
        _build(**{field: ADR_LIMITS[field][1] + EPS})


@pytest.mark.parametrize("hr", [181, 220, 250])
def test_sepsis_tachycardia_accepted(hr):
    assert _build(hr=hr).hr == hr


def test_nan_rejected():
    with pytest.raises(ValidationError, match="out of range"):
        _build(hr=float("nan"))


def test_missing_optional_vitals_still_accepted():
    assert VitalPayload(timestamp=1000).hr is None


def test_non_numeric_reports_type_error_not_range():
    with pytest.raises(ValidationError) as exc:
        _build(hr="fast")
    assert "out of range" not in str(exc.value)
