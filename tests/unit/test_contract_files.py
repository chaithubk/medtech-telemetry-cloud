"""Contract files come from the pinned commit. Needs no network."""

import hashlib
import io
import json
import tarfile
import urllib.error
from pathlib import Path

import pytest

from scripts import contract_files

NAME = "schemas/vitals/vitals.schema.json"
EXAMPLE = "examples/vitals/vitals.example.json"
FILES = {NAME: b'{"type": "object"}', EXAMPLE: b"{}"}
CONTRACTS = Path(__file__).parents[2] / "contracts"


def archive(files):
    """The archive GitHub serves for a commit."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(f"contract-abc123/{name}")
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return out.getvalue()


@pytest.fixture
def github(monkeypatch, tmp_path):
    """An empty cache and a fake GitHub that gives the queued answers in order."""
    answers, urls = [], []

    def urlopen(url, timeout):
        urls.append(url)
        answer = answers.pop(0)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(url, answer, "error", None, None)
        return io.BytesIO(answer)

    pin = {
        "contract_repo": "owner/contract",
        "commit_sha": "abc123",
        "schemas": {"medtech/vitals/latest": NAME},
        "examples": {"medtech/vitals/latest": EXAMPLE},
        "sha256": {name: hashlib.sha256(content).hexdigest() for name, content in FILES.items()},
    }
    monkeypatch.setattr(contract_files, "PIN", pin)
    monkeypatch.setattr(contract_files.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(contract_files.time, "sleep", lambda _: None)
    monkeypatch.setattr(contract_files, "CACHE", tmp_path)
    return answers, urls


def test_downloads_the_pinned_commit_once(github, tmp_path):
    answers, urls = github
    answers.append(archive(FILES))
    assert contract_files.load(NAME) == contract_files.load(NAME) == {"type": "object"}
    assert contract_files.load(EXAMPLE) == {}
    assert urls == ["https://codeload.github.com/owner/contract/tar.gz/abc123"]
    assert contract_files.path(NAME) == tmp_path / "abc123" / NAME


def test_retries_a_short_outage(github):
    answers, urls = github
    answers += [503, 503, archive(FILES)]
    assert contract_files.load(EXAMPLE) == {}
    assert len(urls) == 3


def test_a_long_outage_fails_with_the_reason(github):
    answers, _ = github
    answers += [503] * (len(contract_files.RETRY_DELAYS_S) + 1)
    with pytest.raises(RuntimeError, match="503.*GitHub is not reachable"):
        contract_files.load(NAME)


def test_a_wrong_pin_fails_at_once(github):
    answers, urls = github
    answers.append(404)
    with pytest.raises(RuntimeError, match="check contract-pin.json"):
        contract_files.load(NAME)
    assert len(urls) == 1


def test_a_file_outside_the_pin_is_refused(github):
    with pytest.raises(ValueError, match="not in contract-pin.json"):
        contract_files.load("schemas/other.json")


def test_a_file_missing_from_the_commit_is_named(github):
    answers, _ = github
    answers.append(archive({NAME: b"{}"}))
    with pytest.raises(RuntimeError, match="vitals.example.json is not in owner/contract"):
        contract_files.load(NAME)


def test_a_download_with_another_hash_is_refused(github, tmp_path):
    answers, _ = github
    answers.append(archive({**FILES, NAME: b"{}"}))
    with pytest.raises(RuntimeError, match="vitals.schema.json: SHA-256 .* is not the pinned"):
        contract_files.load(NAME)
    assert not list(tmp_path.rglob("*.json"))


def test_a_changed_local_file_is_replaced(github):
    answers, urls = github
    answers += [archive(FILES)] * 2
    contract_files.path(NAME).write_bytes(b"{}")
    assert contract_files.load(NAME) == {"type": "object"}
    assert len(urls) == 2


def test_a_pin_without_a_hash_is_refused(github):
    contract_files.PIN["sha256"] = {}
    with pytest.raises(RuntimeError, match="no sha256 .*vitals.example.json"):
        contract_files.load(NAME)


def test_update_hashes_follows_a_moved_pin(github, monkeypatch, tmp_path):
    answers, _ = github
    answers.append(archive(FILES))
    expected = dict(contract_files.PIN)
    contract_files.PIN["sha256"] = {"schemas/old.json": "0"}
    pin_file = tmp_path / "contract-pin.json"
    monkeypatch.setattr(contract_files, "PIN_FILE", pin_file)
    contract_files.update_hashes()
    assert json.loads(pin_file.read_text()) == expected


@pytest.mark.parametrize("args", [[], [NAME, EXAMPLE]])
def test_wrong_arguments_print_the_usage(args, capsys):
    with pytest.raises(SystemExit) as exit_info:
        contract_files.main(args)
    assert exit_info.value.code == 2
    usage = "usage: contract_files.py <pinned-file> | --update-hashes\n"
    assert capsys.readouterr() == ("", usage)


def test_repo_keeps_only_the_pin():
    assert [p.name for p in CONTRACTS.rglob("*.json")] == ["contract-pin.json"]
