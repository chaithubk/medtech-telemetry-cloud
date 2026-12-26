#!/usr/bin/env python3
"""Download schemas and examples from medtech-telemetry-contract at the pinned commit.

This repo keeps no copy. contract-pin.json names the commit and the files the tests use.

    python3 scripts/contract_files.py examples/vitals/vitals.example.json

prints the local path. The files are downloaded once into .contract-schemas/<commit>/. A commit
never changes, so a downloaded file stays valid. The API itself never downloads anything.
"""

import http.client
import io
import json
import os
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PIN = json.loads((REPO / "contracts/contract-pin.json").read_text(encoding="utf-8"))
CACHE = REPO / ".contract-schemas"
RETRY_DELAYS_S = (2, 5, 10, 20, 40)
PIN_HINT = "check contract-pin.json"


def _download(url: str) -> bytes:
    """Try again for about 80 seconds when GitHub is busy."""
    for delay in (*RETRY_DELAYS_S, None):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return resp.read()
        except (OSError, http.client.HTTPException) as exc:
            missing = isinstance(exc, urllib.error.HTTPError) and exc.code == 404
            if missing or delay is None:
                hint = PIN_HINT if missing else "GitHub is not reachable"
                raise RuntimeError(f"cannot download {url}: {exc} ({hint})") from exc
            time.sleep(delay)
    raise AssertionError("unreachable")


def _fetch(names: set[str], dest: Path) -> None:
    repo, commit = PIN["contract_repo"], PIN["commit_sha"]
    archive = _download(f"https://codeload.github.com/{repo}/tar.gz/{commit}")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        root = f"{repo.split('/')[1]}-{commit}"
        for name in names:
            try:
                content = tar.extractfile(f"{root}/{name}").read()
            except KeyError as exc:
                raise RuntimeError(f"{name} is not in {repo} at {commit} ({PIN_HINT})") from exc
            json.loads(content)
            local = dest / name
            local.parent.mkdir(parents=True, exist_ok=True)
            partial = local.with_suffix(f".{os.getpid()}.partial")
            partial.write_bytes(content)
            os.replace(partial, local)  # an interrupted download never looks complete


def path(name: str) -> Path:
    """Local path of a pinned contract file, e.g. ``schemas/alarms/alarm-event.schema.json``."""
    names = {*PIN["schemas"].values(), *PIN["examples"].values()}
    if name not in names:
        raise ValueError(f"{name} is not in contract-pin.json")
    dest = CACHE / PIN["commit_sha"]
    if not (dest / name).is_file():
        _fetch(names, dest)
    return dest / name


def load(name: str) -> dict:
    return json.loads(path(name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    print(path(sys.argv[1]))
