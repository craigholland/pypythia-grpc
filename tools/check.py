"""Check reproducible wheel bytes and isolated consumer installations."""

import os
import sys
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from subprocess import run
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from tools.build import ROOT, build, inventory

NAME = "pypythia_grpc-1.1.0-py3-none-any.whl"


def verify(wheel: Path, digest: str) -> None:
    """Reject version, hash and file-set drift before installation."""
    if wheel.name != NAME or sha256(wheel.read_bytes()).hexdigest() != digest:
        raise ValueError("Wheel name or SHA-256 mismatch")
    baseline = inventory()
    expected = {"pythia_api/__init__.py", "pythia_api/v1/__init__.py"}
    expected.update("pythia_api/" + path for path in baseline["resources"])
    for schema in baseline["descriptors"]:
        for suffix in ("_pb2.py", "_pb2.pyi", "_pb2_grpc.py"):
            expected.add(schema.removesuffix(".proto") + suffix)
    expected.update("pypythia_grpc-1.1.0.dist-info/" + n for n in ("WHEEL", "METADATA", "RECORD"))
    with ZipFile(wheel) as archive:
        actual = [i.filename for i in archive.infolist() if not i.is_dir()]
        if sorted(actual) != sorted(expected) or archive.testzip() is not None:
            raise ValueError("Unexpected wheel contents")


def consume(directory: Path, wheel: Path, rpc: bool, offline: bool) -> None:
    """Install locked dependencies and the wheel, then run tests outside the checkout."""
    directory.mkdir()
    prefix = directory / "venv"
    python = prefix / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(prefix), "UV_LINK_MODE": "copy"}
    if offline:
        env["UV_OFFLINE"] = "true"
    sync = [
        "uv",
        "sync",
        "--locked",
        "--no-dev",
        "--no-install-project",
        "--python",
        sys.executable,
        "--no-python-downloads",
    ]
    if rpc:
        sync.extend(["--extra", "grpc"])
    run(sync, env=env, cwd=ROOT, check=True)
    package = str(wheel) + ("[grpc]" if rpc else "")
    run(["uv", "pip", "install", "--python", python, package], env=env, cwd=directory, check=True)
    run(["uv", "pip", "check", "--python", python], env=env, cwd=directory, check=True)
    for name in ("baseline.json", "market.json", "consumer.py", "market_consumer.py"):
        copyfile(ROOT / "tests" / name, directory / name)
    for suite in ("consumer.py", "market_consumer.py"):
        run([python, "-I", "-B", suite, "grpc" if rpc else "worker"], cwd=directory, check=True)


def main() -> None:
    """Verify an optional released wheel against a fresh build and its trusted digest."""
    if len(sys.argv) not in (1, 3):
        raise ValueError("Provide a wheel and its expected SHA-256 together")
    with TemporaryDirectory() as scratch:
        folder = Path(scratch)
        if folder.is_relative_to(ROOT):
            raise ValueError("Select a temporary directory outside the repository")
        first = build(folder / "first")
        digest = sha256(first.read_bytes()).hexdigest()
        verify(first, digest)
        published = len(sys.argv) == 3
        if published:
            source = Path(sys.argv[1])
            candidate = folder / source.name
            copyfile(source, candidate)
            verify(candidate, sys.argv[2])
        else:
            candidate = build(folder / "second")
        verify(candidate, digest)
        altered = folder / "altered" / NAME
        altered.parent.mkdir()
        altered.write_bytes(candidate.read_bytes() + b"x")
        for wrong, expected in (
            (candidate, "0" * 64),
            (candidate.with_name("wrong.whl"), digest),
            (altered, digest),
        ):
            try:
                verify(wrong, expected)
            except ValueError:
                continue
            raise AssertionError("Mismatched artifact accepted")
        consume(folder / "worker", candidate, rpc=False, offline=False)
        consume(folder / "rpc", candidate, rpc=True, offline=False)
        consume(folder / "reinstall", candidate, rpc=True, offline=True)
        if not published:
            output = ROOT / "dist" / NAME
            output.parent.mkdir(exist_ok=True)
            copyfile(first, output)
            verify(output, digest)
        print(f"Verified {NAME} SHA-256 {digest}")


if __name__ == "__main__":
    main()
