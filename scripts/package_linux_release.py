"""Build the versioned Linux aarch64 service and matching office kit from local inputs."""

from __future__ import annotations

import argparse
import gzip
import json
import re
import shutil
import tarfile
import tempfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ARCHIVE_SHA = "9844dfc037d82628e9fe6b22de720a920f978dce497481a234107c8531f5f787"
CPYTHON_SHA = "377068f63325422b75679c9c1b3f9a73d5630ea545b289cfe4bc6b969dfd1c20"
MIGRATION = "backend/alembic/versions/20261218_0001_initial_schema.py"
EXTENSION = (
    "address.js", "manifest.json", "popup.css", "popup.html", "popup.js",
    "projection.js", "protocol.js", "site.json", "source.js", "worker.js",
)
WINDOWS_MODULES = (
    "__init__",
    "core/__init__",
    "core/config",
    "core/constants",
    "core/database",
    "core/redaction",
    "core/security",
    "core/time_utils",
    "core/version_utils",
    "models/__init__",
    "models/accounts",
    "models/base",
    "models/entities",
    "schemas/__init__",
    "schemas/accounts",
    "schemas/insights",
    "schemas/push",
    "services/__init__",
    "services/stage_diff_service",
    "shenbing/__init__",
    "shenbing/extension_config",
    "shenbing/identity",
    "shenbing/parser",
    "shenbing/push_config",
    "shenbing/records",
)


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def checksum_manifest(files: dict[str, bytes]) -> bytes:
    return "".join(f"{digest(data)}  {name}\n" for name, data in sorted(files.items())).encode()


def offline_runtime(source: Path) -> dict[str, bytes]:
    check(digest(source.read_bytes()) == RUNTIME_ARCHIVE_SHA, "Unexpected RDMC-006 archive")
    with tarfile.open(source, "r:gz") as archive:
        def read(name: str) -> bytes:
            member = archive.getmember("rdmc006-probe/" + name)
            check(member.isfile(), "Non-regular runtime member")
            entry = archive.extractfile(member)
            if entry is None:
                raise ValueError(f"Missing runtime member {name}")
            with entry:
                return entry.read()

        runtime = read("cpython-aarch64.tar.gz")
        check(digest(runtime) == CPYTHON_SHA, "CPython checksum differs")
        locked = read("requirements.txt")
        pins = (ROOT / "backend/requirements-runtime.txt").read_text().splitlines()
        records = dict(line.split(" --hash=sha256:") for line in locked.decode().splitlines())
        check(set(pins) == set(records) and len(records) == 21, "Runtime pins differ")
        matched: set[str] = set()
        files = {"cpython-aarch64.tar.gz": runtime, "requirements-offline.txt": locked}
        for member in archive.getmembers():
            if not (member.name.startswith("rdmc006-probe/wheels/")
                    and member.name.endswith(".whl")):
                continue
            path = member.name.removeprefix("rdmc006-probe/")
            name, version, _ = Path(path).name.split("-", 2)
            pin = name.replace("_", "-") + "==" + version
            data = read(path)
            check(pin not in matched and digest(data) == records.get(pin), f"Wrong wheel {path}")
            check(path.endswith("-none-any.whl") or "aarch64" in path, f"Incompatible wheel {path}")
            files[path] = data
            matched.add(pin)
        check(matched == set(pins), "Missing runtime wheels")
    return {"runtime/" + name: data for name, data in files.items()}


def service_files(dist: Path) -> dict[str, bytes]:
    source = sorted((ROOT / "backend/app").rglob("*.py"))
    source += sorted((ROOT / "backend/alembic").rglob("*.py"))
    source += [ROOT / path for path in (
        "backend/alembic.ini", "backend/requirements-runtime.txt",
        "scripts/deveff.sh", "scripts/install-linux-runtime.sh",
    )]
    check(all(not path.is_symlink() for path in source), "Symlink in service inputs")
    files = {path.relative_to(ROOT).as_posix(): path.read_bytes() for path in source}
    revisions = [path for path in files if path.startswith("backend/alembic/versions/")]
    check(revisions == [MIGRATION], "Expected one initial migration")
    check((dist / "index.html").is_file(), "Prebuilt frontend index is missing")
    assets = {path.relative_to(dist).as_posix(): path.read_bytes()
              for path in dist.rglob("*") if path.is_file()}
    check(any(path.endswith(".js") for path in assets), "Prebuilt frontend JavaScript is missing")
    check(all(path in {"index.html", "favicon.svg"} or (
        path.startswith("assets/") and Path(path).suffix in {".js", ".css"}
    ) for path in assets), "Unexpected frontend build output")
    files.update({"frontend/dist/" + name: data for name, data in assets.items()})
    return files


def office_files() -> dict[str, bytes]:
    files = {
        f"backend/app/{name}.py": (ROOT / f"backend/app/{name}.py").read_bytes()
        for name in WINDOWS_MODULES
    }
    for name in EXTENSION:
        files[f"chrome-extension/{name}"] = (ROOT / f"chrome-extension/{name}").read_bytes()
    check(json.loads(files["chrome-extension/site.json"]) is None, "Generic site must be null")
    files["configure.cmd"] = (ROOT / "scripts/configure-extension.cmd").read_bytes()
    files["tools/configure_shenbing.py"] = (ROOT / "scripts/configure_shenbing.py").read_bytes()
    return files


def write_service(path: Path, version: str, files: dict[str, bytes]) -> None:
    with (
        path.open("xb") as output,
        gzip.GzipFile(fileobj=output, mode="wb", filename="", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as archive,
    ):
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo(f"{version}/{name}")
            member.mode = 0o755 if name.endswith(".sh") else 0o644
            member.size = len(data)
            archive.addfile(member, BytesIO(data))


def write_office(path: Path, files: dict[str, bytes]) -> None:
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            member = ZipInfo(name)
            member.external_attr = 0o100644 << 16
            archive.writestr(member, data, compress_type=ZIP_DEFLATED)


def build(version: str, source: Path, dist: Path, manual: Path, output: Path) -> None:
    check(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9]+)?", version) is not None,
          "Use a version such as 0.1.0-rc1")
    destination = output / version
    check(not destination.exists(), "Release version already exists")
    service = service_files(dist) | offline_runtime(source)
    office = office_files()
    service["SHA256SUMS"] = checksum_manifest(service)
    office["SHA256SUMS"] = checksum_manifest(office)

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".deveff-release-", dir=output) as path:
        staging = Path(path) / version
        staging.mkdir()
        write_service(staging / f"deveff-{version}-linux-aarch64.tar.gz", version, service)
        write_office(staging / f"deveff-{version}-office-extension.zip", office)
        shutil.copyfile(manual, staging / "README.md")
        artifacts = {item.name: item.read_bytes() for item in staging.iterdir()}
        build_info = {
            "version": version, "runtime_source_sha256": RUNTIME_ARCHIVE_SHA,
            "cpython_sha256": CPYTHON_SHA, "wheels": 21,
            "artifacts": {
                name: {"bytes": len(data), "sha256": digest(data)}
                for name, data in sorted(artifacts.items())
            },
        }
        metadata = (json.dumps(build_info, indent=2) + "\n").encode()
        (staging / "BUILD.json").write_bytes(metadata)
        checksums = checksum_manifest(artifacts | {"BUILD.json": metadata})
        (staging / "SHA256SUMS").write_bytes(checksums)
        staging.rename(destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--runtime-source", type=Path, required=True)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--manual", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "release/linux-server")
    args = parser.parse_args()
    build(args.version, args.runtime_source, args.dist, args.manual, args.output)


if __name__ == "__main__":
    main()
