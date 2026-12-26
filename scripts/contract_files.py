#!/usr/bin/env python3
"""Download schemas and examples from medtech-telemetry-contract at the pinned commit.

This repo keeps no copy. contract-pin.json names the commit and the files the tests use.

    python3 scripts/contract_files.py examples/vitals/vitals.example.json

prints the local path. Each file is downloaded once into .contract-schemas/<commit>/. A commit
never changes, so a downloaded file stays valid. The API itself never downloads anything.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PIN = json.loads((REPO / "contracts/contract-pin.json").read_text(encoding="utf-8"))
CACHE = REPO / ".contract-schemas"
RETRY_DELAYS_S = (2, 5, 10, 20)


def _download(url: str) -> bytes:
    for delay in (*RETRY_DELAYS_S, None):
        try:
            with urllib.request.urlopen(url, timeout=15) as resp:
                return resp.read()
        except OSError as exc:
            missing = isinstance(exc, urllib.error.HTTPError) and exc.code == 404
            if missing or delay is None:
                hint = "check contract-pin.json" if missing else "GitHub is not reachable"
                raise RuntimeError(f"cannot download {url}: {exc} ({hint})") from exc
            time.sleep(delay)
    raise AssertionError("unreachable")


def path(name: str) -> Path:
    """Local path of a pinned contract file, e.g. ``schemas/alarms/alarm-event.schema.json``."""
    if name not in {*PIN["schemas"].values(), *PIN["examples"].values()}:
        raise ValueError(f"{name} is not in contract-pin.json")
    local = CACHE / PIN["commit_sha"] / name
    if not local.is_file():
        url = f"https://raw.githubusercontent.com/{PIN['contract_repo']}/{PIN['commit_sha']}/{name}"
        content = _download(url)
        json.loads(content)
        local.parent.mkdir(parents=True, exist_ok=True)
        partial = local.with_suffix(f".{os.getpid()}.partial")
        partial.write_bytes(content)
        os.replace(partial, local)  # an interrupted download never looks complete
    return local


def load(name: str) -> dict:
    return json.loads(path(name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    print(path(sys.argv[1]))
