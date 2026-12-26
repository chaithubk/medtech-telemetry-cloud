#!/usr/bin/env python3
"""Download schemas and examples from medtech-telemetry-contract at the pinned commit.

This repo keeps no copy. contract-pin.json names the commit, the files the tests use and their
SHA-256.

    python3 scripts/contract_files.py examples/vitals/vitals.example.json   print the local path
    python3 scripts/contract_files.py --update-hashes   write the hashes after the pin has moved

The files are downloaded once into .contract-schemas/<commit>/. A file already there is used only
if its hash matches the pin. The API itself never downloads anything.
"""

import hashlib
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
PIN_FILE = REPO / "contracts/contract-pin.json"
PIN = json.loads(PIN_FILE.read_text(encoding="utf-8"))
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


def _names() -> set[str]:
    return {*PIN["schemas"].values(), *PIN["examples"].values()}


def _read() -> dict[str, bytes]:
    """Every pinned file, by its path in the contract repo."""
    repo, commit = PIN["contract_repo"], PIN["commit_sha"]
    archive = _download(f"https://codeload.github.com/{repo}/tar.gz/{commit}")
    contents = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        root = f"{repo.split('/')[1]}-{commit}"
        for name in sorted(_names()):
            try:
                contents[name] = tar.extractfile(f"{root}/{name}").read()
            except KeyError as exc:
                raise RuntimeError(f"{name} is not in {repo} at {commit} ({PIN_HINT})") from exc
            json.loads(contents[name])
    return contents


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _fetch(dest: Path) -> None:
    contents = _read()
    for name, content in contents.items():
        actual, expected = _sha256(content), PIN["sha256"][name]
        if actual != expected:
            raise RuntimeError(f"{name}: SHA-256 {actual} is not the pinned {expected}")
    for name, content in contents.items():
        local = dest / name
        local.parent.mkdir(parents=True, exist_ok=True)
        partial = local.with_suffix(f".{os.getpid()}.partial")
        partial.write_bytes(content)
        os.replace(partial, local)  # an interrupted download never looks complete


def path(name: str) -> Path:
    """Local path of a pinned contract file, e.g. ``schemas/alarms/alarm-event.schema.json``."""
    if name not in _names():
        raise ValueError(f"{name} is not in contract-pin.json")
    missing = _names() - set(PIN.get("sha256", {}))
    if missing:
        raise RuntimeError(f"no sha256 in contract-pin.json for {', '.join(sorted(missing))}")
    dest = CACHE / PIN["commit_sha"]
    local = dest / name
    if not local.is_file() or _sha256(local.read_bytes()) != PIN["sha256"][name]:
        _fetch(dest)
    return local


def load(name: str) -> dict:
    return json.loads(path(name).read_text(encoding="utf-8"))


def update_hashes() -> None:
    """Write the hashes of the pinned commit into contract-pin.json."""
    pin = {**PIN, "sha256": {name: _sha256(content) for name, content in _read().items()}}
    PIN_FILE.write_text(json.dumps(pin, indent=2) + "\n", encoding="utf-8")


def main(args: list[str]) -> None:
    if len(args) != 1:
        print("usage: contract_files.py <pinned-file> | --update-hashes", file=sys.stderr)
        sys.exit(2)
    if args[0] == "--update-hashes":
        update_hashes()
    else:
        print(path(args[0]))


if __name__ == "__main__":
    main(sys.argv[1:])
