# Telemetry contract pin

[medtech-telemetry-contract](https://github.com/chaithubk/medtech-telemetry-contract) owns the
message schemas and examples. This repo keeps no copy, only `contract-pin.json`: the release tag,
its commit and the files the tests use.

`scripts/contract_files.py` downloads those files at the pinned commit, once, into
`.contract-schemas/`, which git ignores, and checks each against its SHA-256 in the pin. The API
image contains the pin but no schemas.

Do not edit the pin by hand. A contract release starts the **Update Telemetry Contract** workflow,
which opens a PR.
