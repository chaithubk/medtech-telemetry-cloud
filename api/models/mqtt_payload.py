"""Pydantic models for MQTT payload validation."""

from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

# Vitals contract v2.1.1 (chaithubk/medtech-telemetry-contract, schemas/vitals/vitals.schema.json)
VALID_QUALITY = {"good", "degraded", "poor"}

# Plausibility limits, inclusive (field: (min, max)). Reject only values that cannot be a real
# measurement. A 0 can be: no heartbeat, breath or pulse (contract 3.2.0). Source of truth:
# medtech-telemetry-contract docs/adr/0002-vitals-validity-ranges.md; keep in step with it.
VITAL_RANGES = {
    "hr": (0.0, 300.0),
    "bp_sys": (0.0, 300.0),
    "bp_dia": (0.0, 200.0),
    "o2_sat": (0.0, 100.0),
    "temperature": (25.0, 45.0),
    "respiratory_rate": (0.0, 80.0),
    "wbc": (0.1, 500.0),
    "lactate": (0.1, 30.0),
    "creatinine": (0.1, 30.0),
    "sirs_score": (0.0, 4.0),
    "qsofa_score": (0.0, 3.0),
}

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

    @model_validator(mode="before")
    @classmethod
    def vitals_in_plausible_range(cls, data):
        """Apply the shared limits to every contract vital, including fields not stored here."""
        if not isinstance(data, dict):
            return data
        for field, (lo, hi) in VITAL_RANGES.items():
            raw = data.get(field)
            if raw is None or isinstance(raw, bool):
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue  # type errors are reported by the field's own validation
            if not (lo <= value <= hi):
                raise ValueError(f"{field} out of range [{lo}, {hi}]: {raw}")
        return data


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


class AlarmEventPayload(BaseModel):
    """One alarm transition, decided on the device (telemetry-contract alarm-event v3.1.0)."""

    version: str
    writer_session_id: str = Field(min_length=1, max_length=64)
    sequence: int = Field(ge=0)
    timestamp_ms: int = Field(ge=0)
    event: Literal["RAISED", "CLEARED", "ACKNOWLEDGED", "ENDED", "ACK_REJECTED"]
    alarm_id: str = Field(min_length=1, max_length=64)
    # An open code: the contract lets the device add conditions.
    condition: Optional[str] = Field(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")
    priority: Optional[Literal["HIGH", "MEDIUM", "LOW"]]
    patient_id: Optional[str] = Field(min_length=1)
    ack_id: Optional[str] = Field(min_length=1, max_length=64)
    actor_id: Optional[str] = Field(min_length=1, max_length=64)
    reason: Optional[Literal["UNKNOWN_ALARM", "PATIENT_MISMATCH", "EXPIRED", "ALREADY_ACKED"]]

    @model_validator(mode="after")
    def fields_match_the_event(self) -> "AlarmEventPayload":
        """The contract's conditional rules: who acknowledged, and why it was refused."""
        by_user = self.event in ("ACKNOWLEDGED", "ACK_REJECTED")
        rejected = self.event == "ACK_REJECTED"
        if any((value is not None) != by_user for value in (self.ack_id, self.actor_id)):
            raise ValueError(f"ack_id and actor_id do not fit {self.event}")
        if (self.reason is not None) != rejected:
            raise ValueError(f"reason does not fit {self.event}")
        if not rejected and (self.condition is None or self.priority is None):
            raise ValueError(f"{self.event} needs condition and priority")
        return self
