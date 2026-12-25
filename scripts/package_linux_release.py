"""Build an app, Linux aarch64 runtime, or office extension from local inputs."""

from __future__ import annotations

import argparse
import gzip
import json
import re
import tarfile
import tempfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_SCRIPTS = ("scripts/linux-release-common.sh", "scripts/linux-runtime-compat.py")
REQUIREMENTS = "backend/requirements-runtime.txt"
MIGRATIONS = (
    "backend/alembic/versions/20261218_0001_initial_schema.py",
    "backend/alembic/versions/20261224_0002_actual_test_at.py",
)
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


def json_file(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def runtime_spec(pins: bytes) -> tuple[dict[str, str], bytes, dict[str, str]]:
    spec = json.loads((ROOT / "scripts/linux-runtime-build.json").read_bytes())
    check(spec["platform"] == "linux-aarch64", "Unsupported runtime platform")
    check(spec["implementation"] == "cpython", "Unsupported Python implementation")
    check(re.fullmatch(r"3\.12\.[0-9]+", spec["python"]) is not None, "Invalid Python version")
    check(re.fullmatch(r"[0-9a-f]{64}", spec["cpython_sha256"]) is not None, "Invalid Python digest")
    lock = (ROOT / "scripts/linux-runtime-lock.txt").read_bytes()
    records = {}
    for line in lock.decode().splitlines():
        pin, sep, wheel_sha = line.partition(" --hash=sha256:")
        check(bool(sep and re.fullmatch(r"[0-9a-f]{64}", wheel_sha) and pin not in records),
              "Invalid or duplicate runtime lock entry")
        records[pin] = wheel_sha
    required = pins.decode().splitlines()
    check(bool(records) and sorted(required) == sorted(records),
          "Runtime pins differ from the offline lock. Build and verify a matching runtime.")
    spec["lock_sha256"] = digest(lock)
    spec["requirements_sha256"] = digest(pins)
    spec["runtime_id"] = f"linux-aarch64-cpython-{spec['python']}-{digest(json_file(spec))[:16]}"
    return spec, lock, records


def offline_runtime(python_archive: Path, wheelhouse: Path) -> tuple[str, dict[str, bytes]]:
    pins = (ROOT / REQUIREMENTS).read_bytes()
    spec, lock, records = runtime_spec(pins)
    runtime = python_archive.read_bytes()
    check(digest(runtime) == spec["cpython_sha256"], "CPython checksum differs")
    files = {name: (ROOT / name).read_bytes() for name in (
        *RUNTIME_SCRIPTS, "scripts/install-linux-runtime.sh",
    )}
    files.update({
        "RUNTIME.json": json_file(spec), "requirements.txt": pins,
        "requirements-offline.txt": lock, "cpython-aarch64.tar.gz": runtime,
    })
    matched = set()
    for wheel in sorted(wheelhouse.glob("*.whl")):
        name, version, _ = wheel.name.split("-", 2)
        pin = name.replace("_", "-") + "==" + version
        data = wheel.read_bytes()
        check(pin not in matched and digest(data) == records.get(pin), f"Wrong wheel {wheel.name}")
        check(wheel.name.endswith("-none-any.whl") or "aarch64" in wheel.name,
              f"Incompatible wheel {wheel.name}")
        files[f"wheels/{wheel.name}"] = data
        matched.add(pin)
    check(matched == records.keys(), "Missing runtime wheels")
    return spec["runtime_id"], files


def service_files(dist: Path) -> dict[str, bytes]:
    source = sorted((ROOT / "backend/app").rglob("*.py"))
    source += sorted((ROOT / "backend/alembic").rglob("*.py"))
    source += [ROOT / path for path in (
        "backend/alembic.ini", REQUIREMENTS, "deveff", "scripts/deveff.sh",
        "scripts/prepare-linux-release.sh", *RUNTIME_SCRIPTS,
    )]
    check(all(not path.is_symlink() for path in source), "Symlink in service inputs")
    files = {path.relative_to(ROOT).as_posix(): path.read_bytes() for path in source}
    revisions = [path for path in files if path.startswith("backend/alembic/versions/")]
    check(tuple(revisions) == MIGRATIONS, "Unexpected Linux migration chain")
    check((dist / "index.html").is_file(), "Prebuilt frontend index is missing")
    paths = list(dist.rglob("*"))
    check(all(not path.is_symlink() for path in paths), "Symlink in frontend output")
    assets = {path.relative_to(dist).as_posix(): path.read_bytes() for path in paths if path.is_file()}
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


def write_service(path: Path, directory: str, files: dict[str, bytes]) -> None:
    with (
        path.open("xb") as output,
        gzip.GzipFile(fileobj=output, mode="wb", filename="", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as archive,
    ):
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo(f"{directory}/{name}")
            member.mode = 0o755 if name == "deveff" or name.endswith(".sh") else 0o644
            member.size = len(data)
            archive.addfile(member, BytesIO(data))


def write_zip(path: Path, files: dict[str, bytes]) -> None:
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            member = ZipInfo(name)
            member.external_attr = 0o100644 << 16
            archive.writestr(member, data, compress_type=ZIP_DEFLATED)


def build_app(version: str, dist: Path, output: Path) -> Path:
    check(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9]+)?", version) is not None,
          "Use a version such as 0.1.0-rc1")
    destination = output / f"deveff-{version}-app.zip"
    check(not destination.exists(), "App archive already exists")
    service = service_files(dist)
    spec, _, _ = runtime_spec(service[REQUIREMENTS])
    manual = (ROOT / "docs/linux-runtime.md").read_bytes()
    service.update({"RUNTIME.json": json_file(spec), "VERSION": f"{version}\n".encode(),
                    "README.md": manual})
    service["SHA256SUMS"] = checksum_manifest(service)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".deveff-release-", dir=output) as path:
        artifact = Path(path) / f"deveff-{version}-linux-aarch64-app.tar.gz"
        write_service(artifact, version, service)
        artifacts = {artifact.name: artifact.read_bytes(), "README.md": manual}
        build_info = {
            "version": version, "kind": "app", "runtime": spec,
            "artifacts": {
                name: {"bytes": len(data), "sha256": digest(data)}
                for name, data in sorted(artifacts.items())
            },
        }
        artifacts["BUILD.json"] = json_file(build_info)
        artifacts["SHA256SUMS"] = checksum_manifest(artifacts)
        staged = Path(path) / destination.name
        write_zip(staged, artifacts)
        destination.hardlink_to(staged)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=("app", "runtime", "office"), default="app")
    parser.add_argument("--version")
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--python-archive", type=Path)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "release/linux-server")
    args = parser.parse_args()
    if args.kind == "runtime":
        if args.python_archive is None or args.wheelhouse is None or args.version or args.dist:
            parser.error("runtime requires --python-archive and --wheelhouse")
        directory, files = offline_runtime(args.python_archive, args.wheelhouse)
        name = f"deveff-{directory}.tar.gz"
    else:
        if not args.version or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9]+)?", args.version):
            parser.error("app and office require a version such as 0.1.0-rc3")
        if args.python_archive or args.wheelhouse or (args.dist is not None) != (args.kind == "app"):
            parser.error("app requires --dist; office needs only --version")
        if args.kind == "app":
            print(build_app(args.version, args.dist, args.output))
            return
        files = office_files()
        name = f"deveff-{args.version}-office-extension.zip"

    files["SHA256SUMS"] = checksum_manifest(files)
    args.output.mkdir(parents=True, exist_ok=True)
    destination = args.output / name
    if args.kind == "runtime":
        write_service(destination, directory, files)
    else:
        write_zip(destination, files)
    print(destination)


if __name__ == "__main__":
    main()
