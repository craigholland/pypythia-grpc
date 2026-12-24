# pypythia-grpc

The 1.1.0 release candidate builds `pypythia_grpc-1.1.0-py3-none-any.whl`.
The wheel provides `pythia_api.v1` Python bindings, four protobuf schemas
and three synthetic fixtures. It contains no application runtime. The wire
packages remain `pythia.v1` and `pythia.worker.v1`.

The [market read contract](docs/market.md) adds a separate `MarketData`
service. It lists authorized versions, keeps quality inspection separate
and requests synchronized bars for up to six clocks in one window.
RPC consumers can import `from pythia_api.v1 import market_pb2_grpc`.
Install only the approved 1.0.0 release in existing applications until
the Owner publishes 1.1.0 and its verified digest.

## Verify a build

Use Windows, PowerShell 7.4+, CPython 3.15 and uv 0.10.10. The pinned
`uv_build` backend is bundled with that uv version. Start in a clean checkout
with a writable temporary directory outside Git. The locked dependencies must
already be cached for the offline check.

```powershell
pwsh -NoProfile -File .\tools\check.ps1 -Offline
```

Run without `-Offline` only when a cache fill is permitted. The script syncs
the compiler and checks from `uv.lock`. It calls `grpc_tools.protoc` 1.86.1
in fresh staging directories and generates the message classes, Python type
stubs and RPC bindings there. Use the script as the build entry point.
A direct build at the repository root lacks that generated package.

The check compares two clean builds byte for byte, validates the wheel
contents, and rejects a wrong name, digest or changed artifact. It prints the
SHA-256 and leaves the verified wheel under ignored `dist/`. Three disposable
environments exercise a worker, a loopback RPC consumer and an offline RPC
reinstall. The tests run outside the checkout with isolated Python imports.
They verify installed resource bytes, complete serialized descriptors,
deterministic fixture decoding, optional presence and integers above 2⁵³.
The market tests exercise all three RPCs on loopback with synthetic replies,
including a repeated step, continuation conflicts, cancellation and
status-only denials. These tests cover the contract. Authorization, storage
and replay calculations belong to the consuming application.

## Install a verified artifact

Obtain the published wheel and expected SHA-256 from the approved release.
Set `$wheel` to its absolute filename and `$sha256` to the trusted digest.
From the matching library revision, verify it against a clean build before
installation. This also repeats the clean installs and offline reinstall
with the supplied artifact.

```powershell
pwsh -NoProfile -File .\tools\check.ps1 -Offline -Wheel $wheel -Sha256 $sha256
```

For a clean local trial from this checkout, set `$env:UV_PROJECT_ENVIRONMENT`
in a fresh shell to a new absolute environment directory outside Git.
Choose one block per environment. The first command seeds only the selected
locked dependencies. Keep the wheel and locked dependencies available for
offline reinstalls.

```powershell
# Bindings only
uv sync --locked --no-dev --no-install-project --offline --python 3.15 --no-python-downloads
uv pip install --offline --python "$env:UV_PROJECT_ENVIRONMENT\Scripts\python.exe" $wheel
```

```powershell
# RPC client or server
uv sync --locked --no-dev --no-install-project --offline --extra grpc --python 3.15 --no-python-downloads
uv pip install --offline --python "$env:UV_PROJECT_ENVIRONMENT\Scripts\python.exe" "$wheel[grpc]"
```

Workers import `from pythia_api.v1 import worker_pb2` with protobuf alone.
RPC consumers install the `grpc` extra and can also import
`from pythia_api.v1 import platform_pb2_grpc`. Applications pin the exact
released artifact and digest in their own locks. They need no sibling checkout
or compiler.

## Extract resources

Run inside the verified environment in an empty disposable directory. This
keeps the original paths for tools that consume schemas and JSON. Use a fresh
destination for each version to prevent stale inputs.

```python
from importlib.resources import files
from pathlib import Path

source = files("pythia_api").joinpath("contracts")
target = Path("contracts")
target.mkdir()
for folder in ("proto/pythia_api/v1", "fixtures"):
    destination = target / folder
    destination.mkdir(parents=True)
    for item in source.joinpath(folder).iterdir():
        (destination / item.name).write_bytes(item.read_bytes())
```

## Provenance and compatibility

The extraction baseline is [PyPythia 0.3.0](https://github.com/craigholland/pypythia/tree/9c1d88cc7c3209c7849576604a70137c676642ea/contracts).
Only the changes to the five files under `contracts/` were replayed, with
their original authors and dates. Each filtered commit names its source
commit. No application parents are required. Use `git log --reverse --name-status -- contracts`
to inspect this history.

The original inputs remain unchanged. `tests/market.json` records the
additional resource and descriptor hashes. For its wire digest, serialize
each request then its response deterministically, prefix each with its
four-byte big-endian length and hash the concatenation with SHA-256.
Process catalog and quality first, then reads and error requests in
lexicographic case order within each group. Errors have no response.
The `legacy_package` fingerprint covers all 16 regular files under
`pythia_api/` from the released 1.0.0 wheel at
`1493f3543ddb2a341a151f4e0e86f2fa0c851833` (wheel SHA-256
`ccc2f455d2b70086c874600e53506d883fc5ed9e26ed0b0fb0e0536608de463e`).
In sorted path order hash the UTF-8 archive path, one zero byte and the
binary SHA-256 of the file contents into one SHA-256 digest.

`tests/baseline.json` records the original SHA-256 fingerprints. To audit
them independently, generate the tagged application's Python bindings with
its locked `tools/generate.py`. Hash each input as raw bytes and each
`*_pb2.DESCRIPTOR.serialized_pb` as bytes. Decode `health-mixed.json` as
`Health` and `runtime-events.json` as `RuntimeEventPage` with
`google.protobuf.json_format.Parse`. Hash each message's
`SerializeToString(deterministic=True)` output. A mismatch requires
investigation before updating any reference.

Keep existing field numbers, protobuf packages, paths and wire behavior
stable. Add compatible capabilities in a reviewed minor release. Reserve a
new major version for incompatible changes. Release reviews cover the schema
delta, regenerated bindings, consumer compatibility, wheel bytes and digest.
Publish only the verified wheel from the approved annotated release. Check
the downloaded artifact again before updating consumers.

## Local pre-push hook

Inspect existing hooks first. In a fresh clone without a conflicting hook,
enable the tracked hook with `git config --local core.hooksPath .githooks`.
It requires a clean checked-out branch tip and runs the offline check before
a branch push. Keep generated files, local logs and wheel artifacts out of
Git. Submit reviewed topic branches to `development`. The Owner controls
promotion to `main`, tagging and publication.
