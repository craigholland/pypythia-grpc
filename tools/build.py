"""Stage and compile a wheel from the unchanged v1 inputs and reviewed additions."""

import json
import os
import sys
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from subprocess import run
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def inventory() -> dict[str, dict[str, str]]:
    """Keep the original fingerprints immutable and disallow replacing them with additions."""
    baseline = json.loads((ROOT / "tests/baseline.json").read_bytes())
    additions = json.loads((ROOT / "tests/market.json").read_bytes())
    for group in ("resources", "descriptors"):
        if baseline[group].keys() & additions[group].keys():
            raise ValueError("Additions cannot replace existing contracts")
        baseline[group].update(additions[group])
    return {kind: baseline[kind] for kind in ("resources", "descriptors")}


def stage(folder: Path) -> None:
    """Copy only approved resources and generate modules in a fresh directory."""
    expected = inventory()["resources"]
    sources = {
        p.relative_to(ROOT).as_posix() for p in (ROOT / "contracts").rglob("*") if p.is_file()
    }
    if sources != expected.keys():
        raise ValueError("Unexpected contract paths")
    copyfile(ROOT / "pyproject.toml", folder / "pyproject.toml")
    package = folder / "src/pythia_api"
    (package / "v1").mkdir(parents=True)
    for directory in (package, package / "v1"):
        (directory / "__init__.py").touch()
    for name, digest in expected.items():
        data = (ROOT / name).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Baseline mismatch for {name}")
        destination = package / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    run(
        [
            sys.executable,
            "-I",
            "-m",
            "grpc_tools.protoc",
            "-Icontracts/proto",
            "--python_out=..",
            "--pyi_out=..",
            "--grpc_python_out=..",
            *(p for p in expected if p.endswith(".proto")),
        ],
        cwd=package,
        check=True,
    )


def build(output: Path) -> Path:
    """Build in isolation with the pinned uv backend. Return the single wheel."""
    with TemporaryDirectory() as scratch:
        folder = Path(scratch)
        stage(folder)
        run(
            ["uv", "build", "--wheel", "--out-dir", output.resolve(), "--no-python-downloads"],
            cwd=folder,
            env={**os.environ, "SOURCE_DATE_EPOCH": "1735689600"},
            check=True,
        )
    (wheel,) = output.glob("*.whl")
    return wheel


if __name__ == "__main__":
    print(build(ROOT / "dist"))
