"""Pydantic models for MQTT payload validation."""

from typing import Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

# Vitals contract v2.1.1 (chaithubk/medtech-telemetry-contract, schemas/vitals/vitals.schema.json)
VALID_QUALITY = {"good", "degraded", "poor"}

# Risk tiers emitted by medtech-edge-analytics (src/inference/sepsis_scorer.py::_classify_risk)
VALID_RISK_LEVELS = {"LOW", "MODERATE", "HIGH"}


class VitalPayload(BaseModel):
    """Vital signs reading from medtech device."""

    model_config = ConfigDict(protected_namespaces=())

    timestamp: int
    hr: Optional[float] = None
    bp_sys: Optional[float] = None
    bp_dia: Optional[float] = None
    o2_sat: Optional[float] = None
    temperature: Optional[float] = None
    quality: Optional[str] = None
    source: str = "device"
    # v2 contract fields persisted for context; remaining contract fields are ignored.
    patient_id: Optional[str] = None
    version: Optional[str] = None
    respiratory_rate: Optional[float] = None
    sepsis_stage: Optional[str] = None

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_be_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("timestamp must be non-negative")
        return v

    @field_validator("quality")
    @classmethod
    def quality_valid(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in VALID_QUALITY:
            raise ValueError(f"quality must be one of {sorted(VALID_QUALITY)}")
        return v

    @field_validator("hr")
    @classmethod
    def hr_range(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and not (0 < v < 300):
            raise ValueError("hr must be between 0 and 300")
        return v

    @field_validator("o2_sat")
    @classmethod
    def o2_sat_range(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and not (0 <= v <= 100):
            raise ValueError("o2_sat must be between 0 and 100")
        return v


class PredictionPayload(BaseModel):
    """Sepsis prediction from edge analytics (telemetry-contract predictions v2.2.0)."""

    model_config = ConfigDict(protected_namespaces=(), populate_by_name=True)

    # Edge publishes `timestamp_ms`; stored as `timestamp` to match the predictions table.
    timestamp: int = Field(validation_alias=AliasChoices("timestamp_ms", "timestamp"))
    risk_score: float
    risk_level: str
    confidence: float
    model_latency_ms: Optional[float] = None
    patient_id: Optional[str] = None
    vitals_version: Optional[str] = None
    vitals_timestamp: Optional[int] = None
    features_used: Optional[int] = None
    # Contract version the edge published against; absent on pre-2.2.0 payloads.
    version: Optional[str] = None

    @field_validator("timestamp")
    @classmethod
    def timestamp_must_be_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("timestamp must be non-negative")
        return v

    @field_validator("risk_score")
    @classmethod
    def risk_score_range(cls, v: float) -> float:
        if not (0 <= v <= 100):
            raise ValueError("risk_score must be between 0 and 100")
        return v

    @field_validator("confidence")
    @classmethod
    def confidence_range(cls, v: float) -> float:
        if not (0 <= v <= 1):
            raise ValueError("confidence must be between 0 and 1")
        return v

    @field_validator("risk_level")
    @classmethod
    def risk_level_valid(cls, v: str) -> str:
        if v.upper() not in VALID_RISK_LEVELS:
            raise ValueError(f"risk_level must be one of {sorted(VALID_RISK_LEVELS)}")
        return v.upper()
