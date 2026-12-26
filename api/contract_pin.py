"""Pinned telemetry contract version, read from contract-pin.json (ADR 0003)."""

import json
import os
from pathlib import Path

from api.contract_compat import pin_version_from_tag

# Same place in the image and in a checkout.
DEFAULT_PIN = Path(__file__).resolve().parents[1] / "contracts" / "contract-pin.json"


def pin_path() -> Path:
    return Path(os.environ.get("CONTRACT_PIN") or DEFAULT_PIN)


def pin_version() -> str:
    """Return the pinned contract version, e.g. ``3.0.0``. It covers every topic.

    Raises FileNotFoundError, KeyError or ValueError when the pin is missing or not
    strict MAJOR.MINOR.PATCH, so the service fails to start rather than ingest unchecked.
    """
    return pin_version_from_tag(json.loads(pin_path().read_text(encoding="utf-8"))["tag"])
