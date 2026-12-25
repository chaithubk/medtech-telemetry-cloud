"""Pinned telemetry contract version, read from contract-pin.json (ADR 0003)."""

import json
import os
from pathlib import Path

from api.contract_compat import pin_version_from_tag

REPO_ROOT = Path(__file__).resolve().parents[1]
# The image copies the pin to /app/contracts/contract-pin.json; a checkout uses the fixture pin.
PIN_CANDIDATES = (
    Path("/app/contracts/contract-pin.json"),
    REPO_ROOT / "tests" / "fixtures" / "contracts" / "contract-pin.json",
)


def pin_path() -> Path:
    explicit = os.environ.get("CONTRACT_PIN")
    for path in ((Path(explicit),) if explicit else ()) + PIN_CANDIDATES:
        if path.is_file():
            return path
    raise FileNotFoundError("contract-pin.json not found (set CONTRACT_PIN)")


def pin_version(contract: str) -> str:
    """Return the pinned version of ``contract`` ("vitals" or "alarms"), e.g. ``3.0.0``.

    Raises FileNotFoundError, KeyError or ValueError when the pin is missing or not
    strict MAJOR.MINOR.PATCH, so the service fails to start rather than ingest unchecked.
    """
    data = json.loads(pin_path().read_text(encoding="utf-8"))
    return pin_version_from_tag(data["pins"][contract]["tag"])


def vitals_pin_version() -> str:
    return pin_version("vitals")
