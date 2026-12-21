"""Build and validate the self-contained Windows x64 deployment ZIP."""

from __future__ import annotations

import argparse
import ast
import base64
import hashlib
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
KIT = "agent-browser-offline-kit"
MODULES = f"{KIT}/offline-packages/runtime/node_modules"
MCP_CLI = f"{MODULES}/@playwright/mcp/cli.js"
BRIDGE = f"{KIT}/extensions/playwright-mcp-bridge-unpacked"
EXTENSION_ID = "mmlmfjhmonkocbjadbfplnigmagldckm"
VERSIONS = {"py312": "3.12", "py311": "3.11"}
MANIFEST = "BUNDLE_MANIFEST.json"
REQUIREMENTS = "backend/requirements-runtime.txt"
MAX_PATH = 205

# Both layouts must ship the complete runtime, regardless of their embedded inventories.
REQUIRED_APP_FILES = {
    f"backend/app/{path}" for path in (
        "__init__.py",
        "main.py",
        "ai/__init__.py",
        "ai/acp_client.py",
        "ai/report_service.py",
        "api/__init__.py",
        "api/ai.py",
        "api/defects.py",
        "api/health.py",
        "api/insights.py",
        "api/merge_queue.py",
        "api/requirements.py",
        "api/sync.py",
        "api/uat_support.py",
        "api/versions.py",
        "api/workbench.py",
        "collector/__init__.py",
        "collector/base.py",
        "collector/cli.py",
        "collector/identity.py",
        "collector/inpage_fetch.py",
        "collector/mcp_client.py",
        "collector/mock_collector.py",
        "collector/playwright_collector.py",
        "collector/probe_env.py",
        "collector/sync_runner.py",
        "core/__init__.py",
        "core/config.py",
        "core/constants.py",
        "core/database.py",
        "core/platform_utils.py",
        "core/redaction.py",
        "core/security.py",
        "core/time_utils.py",
        "core/version_utils.py",
        "models/__init__.py",
        "models/base.py",
        "models/entities.py",
        "schemas/__init__.py",
        "services/__init__.py",
        "services/mirror_merge_service.py",
        "services/quality_service.py",
        "services/schedule_service.py",
        "services/stage_diff_service.py",
        "services/uat_support_service.py",
        "services/workload_service.py",
    )
}

DELTA_SOURCES = (
    "WINDOWS_PROBE_QUICKSTART.md", "deveff.bat", "scripts/deveff.sh",
    "frontend/dist", "backend/app", "backend/alembic", "backend/alembic.ini",
    "backend/pyproject.toml", "backend/uv.lock", REQUIREMENTS, "backend/.env.example",
    "backend/config/shenbing_selectors.example.yaml",
)
INITIAL_REVISION = "20261218_0001"
INITIAL_MIGRATION = f"backend/alembic/versions/{INITIAL_REVISION}_initial_schema.py"
COMMON_REQUIRED = REQUIRED_APP_FILES | {
    INITIAL_MIGRATION,
    "WINDOWS_PROBE_QUICKSTART.md", MANIFEST, "deveff.bat", "scripts/deveff.sh",
    "frontend/dist/index.html", "backend/alembic/env.py", "backend/alembic.ini",
    "backend/pyproject.toml", "backend/uv.lock", REQUIREMENTS, "backend/.env.example",
    "backend/config/shenbing_selectors.example.yaml",
}
DELTA_REQUIRED = COMMON_REQUIRED | {"frontend/dist/favicon.svg"}
REQUIRED = COMMON_REQUIRED | {
    "README.md", "data/.gitkeep", f"{KIT}/manifest.json", MCP_CLI, f"{BRIDGE}/manifest.json",
}


SKIP_NAMES = {
    ".bin", ".ds_store", ".git", ".venv", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "__pycache__", ".npmrc", ".netrc", "thumbs.db", "browse-darwin-arm64",
    "browse-windows-x64", "npm-cache", "tarballs", "repos", "backups", "browser_profile",
    "acp_sandbox", "snapshots", "shenbing_selectors.yaml", "shenbing_selectors.local.yaml",
    "credentials.json", "auth.json", "secrets.json", "token.json",
}
SKIP_SUFFIXES = {
    ".exe", ".dll", ".dylib", ".so", ".node", ".ps1", ".pyc", ".pyo", ".pem", ".key",
    ".pfx", ".p12", ".sqlite", ".log",
}
FLAT_PIN = re.compile(r"^[a-z0-9][a-z0-9_-]*==[^\s;]+$")
MACH_O_HEADERS = {
    bytes.fromhex(magic) for magic in (
        "feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca",
        "cafebabf", "bfbafeca",
    )
}


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def forbidden(name: str) -> bool:
    if name in {"backend/.env.example", "backend/config/shenbing_selectors.example.yaml"}:
        return False
    parts = PurePosixPath(name.lower()).parts
    return (
        any(
            part in SKIP_NAMES or part.startswith((".env", "shenbing_selectors"))
            or ".db" in part or ".sqlite" in part
            or PurePosixPath(part).suffix in SKIP_SUFFIXES
            for part in parts
        )
        or parts[:2] == ("backend", "tests")
        or parts[:2] == ("frontend", "node_modules")
        or (parts[0] == "data" and parts != ("data", ".gitkeep"))
    )


def safe_path(name: str) -> bool:
    return (
        name.startswith("deveff/")
        and len(name.encode("utf-16-le")) // 2 <= MAX_PATH
        and all(
            part and not part.endswith((".", " "))
            and not re.search(r'[<>:"\\|?*\x00-\x1f]', part)
            and not re.fullmatch(
                r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", part.split(".")[0], re.IGNORECASE,
            )
            for part in name.split("/")
        )
    )


def collect_payload(root: Path, *, delta: bool = False) -> dict[str, bytes]:
    payload: dict[str, bytes] = {}

    def collect(name: str) -> None:
        path = root / name
        if forbidden(name) or path.is_symlink():
            return
        if path.is_dir():
            for child in sorted(path.iterdir()):
                collect(f"{name}/{child.name}")
        elif path.is_file():
            content = path.read_bytes()
            if content[:4] in MACH_O_HEADERS or content.startswith(b"\x7fELF"):
                return
            payload[name] = content

    sources = DELTA_SOURCES if delta else DELTA_SOURCES + (
        "README.md", "docs", BRIDGE,
        f"{MODULES}/@playwright/mcp", f"{MODULES}/playwright", f"{MODULES}/playwright-core",
    )
    for source in sources:
        if any((root / parent).is_symlink() for parent in PurePosixPath(source).parents):
            raise ValueError(f"Symlink in a required input directory: {source}")
        collect(source)
    if delta:
        return payload
    payload["data/.gitkeep"] = b""
    extension = json.loads(payload[f"{BRIDGE}/manifest.json"])
    digest = sha256(base64.b64decode(extension["key"], validate=True))
    actual_id = digest[:32].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    if actual_id != EXTENSION_ID:
        raise ValueError(f"Invalid Playwright extension ID: {actual_id}")
    mcp_package = json.loads(payload[f"{MODULES}/@playwright/mcp/package.json"])
    if mcp_package["version"] != "0.0.87":
        raise ValueError("The offline kit must provide @playwright/mcp@0.0.87")

    # The deployment kit has its own inventory for the bundled Playwright subset.
    payload[f"{KIT}/manifest.json"] = json_bytes({
        "provider": "@playwright/mcp", "version": mcp_package["version"],
        "cli": MCP_CLI.removeprefix(f"{KIT}/"), "extension": BRIDGE.removeprefix(f"{KIT}/"),
        "extension_id": EXTENSION_ID,
    })
    payload[f"{KIT}/docs/README.md"] = (
        "# Playwright MCP 离线运行时\n\n"
        "安装说明见部署根目录的 WINDOWS_PROBE_QUICKSTART.md。\n"
    ).encode()
    return payload


def resolve_wheels(root: Path, scratch: Path) -> dict[str, bytes]:
    """Resolve Windows markers with uv, fetch binary artifacts with pip, then resolve offline."""
    requirement_file = root / REQUIREMENTS
    project = tomllib.loads((root / "backend/pyproject.toml").read_text(encoding="utf-8"))
    declared = {
        line.strip() for line in requirement_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    timezone_pins = {line for line in declared if line.startswith("tzdata==")}
    project_deps = set(project["project"]["dependencies"])
    if len(timezone_pins) != 1 or declared - timezone_pins != project_deps:
        raise ValueError("Synchronize requirements-runtime.txt with backend/pyproject.toml")

    env = os.environ.copy()
    env.setdefault("UV_CACHE_DIR", str(scratch / "uv-cache"))

    def run(*args: str, capture: bool = False) -> str:
        return subprocess.run(
            args, cwd=root, env=env, check=True, text=True, capture_output=capture,
        ).stdout or ""

    constraints = scratch / "uv-lock-constraints.txt"
    constraints.write_text(run(
        "uv", "export", "--project", "backend", "--locked", "--no-dev", "--no-emit-project",
        "--no-hashes", "--no-header", "--no-annotate", capture=True,
    ), encoding="utf-8")

    lock = tomllib.loads((root / "backend/uv.lock").read_text(encoding="utf-8"))
    locked_hashes = {
        wheel["url"].rsplit("/", 1)[-1]: wheel["hash"]
        for entry in lock["package"] for wheel in entry.get("wheels", [])
    }
    payload = {}
    for tag, version in VERSIONS.items():
        print(f"Resolving Windows x64 runtime for CPython {version}", flush=True)
        wheel_dir = scratch / tag
        wheel_dir.mkdir()
        compile_args = (
            "uv", "pip", "compile", "--no-python-downloads", "--only-binary=:all:",
            "--python-platform", "x86_64-pc-windows-msvc", "--python-version", version,
            "--no-header", "--no-annotate", "-c", str(constraints), str(requirement_file),
        )
        pins = run(*compile_args, capture=True)
        if not pins.strip() or not all(FLAT_PIN.fullmatch(line) for line in pins.splitlines()):
            raise ValueError(f"Expected flat pinned Windows requirements for Python {version}")
        pinned_file = scratch / f"{tag}.txt"
        pinned_file.write_text(pins, encoding="utf-8")
        run(
            sys.executable, "-m", "pip", "--isolated", "download", "--no-cache-dir",
            "--only-binary=:all:", "--no-deps", "--platform", "win_amd64", "--implementation", "cp",
            "--abi", f"cp{version.replace('.', '')}", "--python-version", version, "--dest",
            str(wheel_dir), "-r", str(pinned_file),
        )
        for path in sorted(wheel_dir.glob("*.whl")):
            content = path.read_bytes()
            expected = locked_hashes.get(path.name)
            if not path.name.startswith("tzdata-") and expected != "sha256:" + sha256(content):
                raise ValueError(f"Wheel hash differs from backend/uv.lock: {path.name}")
            payload[f"offline-wheels/{tag}/{path.name}"] = content

        # Drop lock constraints on the second resolution: this models the offline installer.
        offline_pins = run(
            *compile_args[:-3], "--offline", "--no-index", "--find-links", str(wheel_dir),
            str(requirement_file), capture=True,
        )
        if set(offline_pins.splitlines()) != set(pins.splitlines()):
            raise ValueError(f"Offline wheel closure differs for CPython {version}")
        print(f"Verified offline dependency closure for {tag} ({len(pins.splitlines())} packages)")
    return payload


def validate_zip(
    archive: ZipFile, *, require_wheels: bool = True, require_manifest: bool = True,
    delta: bool = False,
) -> dict[str, int]:
    names: set[str] = set()
    max_units = 0
    for item in archive.infolist():
        name = item.filename
        rel = name.removeprefix("deveff/")
        if not safe_path(name) or forbidden(rel):
            raise ValueError(f"Forbidden or unsafe ZIP path: {name}")
        if delta and rel != MANIFEST and not any(
            rel == root or rel.startswith(root + "/") for root in DELTA_SOURCES
        ):
            raise ValueError(f"Unexpected delta archive member: {name}")
        if name.casefold() in names:
            raise ValueError(f"Duplicate Windows ZIP path: {name}")
        names.add(name.casefold())
        if not stat.S_ISREG(item.external_attr >> 16):
            raise ValueError(f"ZIP member is not a regular file: {name}")
        max_units = max(max_units, len(name.encode("utf-16-le")) // 2)
    exact_names = set(archive.namelist())
    required = DELTA_REQUIRED if delta else REQUIRED
    if not require_manifest:
        required = required - {MANIFEST}
    missing = {f"deveff/{entry}" for entry in required} - exact_names
    if missing or not any(name.startswith("deveff/frontend/dist/assets/") for name in exact_names):
        raise ValueError(f"Missing ZIP entrypoints or frontend assets: {sorted(missing)}")
    batch = archive.read("deveff/deveff.bat")
    stripped = batch.replace(b"\r\n", b"")
    if b"\r\n" not in batch or b"\n" in stripped or b"\r" in stripped:
        raise ValueError("deveff.bat must use pure CRLF")
    if re.search(rb"enabledelayedexpansion|--reload|powershell(?:\.exe)?\s+-|\.ps1\b"
                 rb"|^\s*set\s+[^\r\n]*&&", batch, re.IGNORECASE | re.MULTILINE):
        raise ValueError("deveff.bat contains a prohibited command or option")
    if b"\r" in archive.read("deveff/scripts/deveff.sh"):
        raise ValueError("scripts/deveff.sh must use LF")
    info = {"file_count": len(exact_names), "max_path_utf16_units": max_units}
    if require_wheels:
        for tag in VERSIONS:
            prefix = f"deveff/offline-wheels/{tag}/"
            names = {name.removeprefix(prefix) for name in exact_names if name.startswith(prefix)}
            abi = f"cp{tag[2:]}"
            if not names or any(
                "/" in name or name.startswith("uvloop-")
                or not name.endswith(("-none-any.whl", "-win_amd64.whl"))
                for name in names
            ) or not any(f"-{abi}-" in name and name.endswith("-win_amd64.whl") for name in names):
                raise ValueError(f"Invalid Windows wheel inventory for {tag}")
            info[tag] = len(names)
    return info


def write_zip(path: Path, payload: dict[str, bytes]) -> None:
    # ZIP member times are fixed to keep the archive stable for identical inputs.
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in sorted(payload.items()):
            item = ZipInfo(f"deveff/{name}")
            item.create_system = 3
            mode = 0o755 if name == "scripts/deveff.sh" else 0o644
            item.external_attr = (stat.S_IFREG | mode) << 16
            archive.writestr(item, data, compress_type=ZIP_DEFLATED, compresslevel=9)


def audit_wheels(payload: dict[str, bytes]) -> dict[str, list[str]]:
    bundled_tools: dict[str, list[str]] = {}
    for path, content in payload.items():
        if not path.startswith("offline-wheels/"):
            continue
        with ZipFile(BytesIO(content)) as wheel:
            for entry in wheel.infolist():
                if stat.S_ISLNK(entry.external_attr >> 16):
                    raise ValueError(f"Symlink in wheel: {path}: {entry.filename}")
                name = entry.filename.lower()
                if name.endswith((".ps1", "/browse.exe")) or name == "browse.exe":
                    raise ValueError(f"Prohibited tool in wheel: {path}: {entry.filename}")
                if name.endswith(".exe"):
                    # These two helper binaries ship in the locked PyWin32 dependency of MCP.
                    if not PurePosixPath(path).name.startswith("pywin32-") or name not in {
                        "pythonwin/pythonwin.exe", "win32/pythonservice.exe",
                    }:
                        raise ValueError(f"Unexpected wheel executable: {path}: {entry.filename}")
                    bundled_tools.setdefault(path, []).append(entry.filename)
    return bundled_tools


def validate_migrations(archive: ZipFile) -> None:
    revisions = {
        path.removeprefix("deveff/") for path in archive.namelist()
        if path.startswith("deveff/backend/alembic/versions/")
        and path.endswith(".py")
    }
    if revisions != {INITIAL_MIGRATION}:
        raise ValueError("Unexpected Alembic revision files in Windows bundle")
    source = archive.read(f"deveff/{INITIAL_MIGRATION}").decode("utf-8")
    declared = {}
    for node in ast.parse(source, filename=INITIAL_MIGRATION, feature_version=(3, 11)).body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if (
                isinstance(target, ast.Name) and target.id in {"revision", "down_revision"}
                and node.value is not None
            ):
                declared[target.id] = ast.literal_eval(node.value)
    if declared != {"revision": INITIAL_REVISION, "down_revision": None}:
        raise ValueError(f"Invalid Alembic initial revision at {INITIAL_MIGRATION}")


# Application-owned assets have a small set of public dependencies. Wheel and
# vendor metadata is checked by its separate inventory rather than this gate.
_PUBLIC_HOSTS = {
    "opencode.ai", "pypi.org", "files.pythonhosted.org", "registry.npmjs.org",
    "github.com", "www.w3.org", "react.dev", "tailwindcss.com", "localhost",
}
_HTTP_URL = re.compile(r"""https?://[A-Za-z0-9][^\s"'<>;\x60\\]+""", re.IGNORECASE)
_CONTRACT_MARKERS = re.compile(
    r"/[a-z]{3}/(?:project/[^/\s]+/issue\b|change[a-z]+/logs\b)|"
    r"/[a-z]+/requirement/list\b|\b(?:quer[y]Lis[t]|simple[A-Z][a-zA-Z]+Dto)\b",
    re.IGNORECASE,
)
_PRIVATE_IPV4 = re.compile(
    r"(?<![\d.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)"
    r"(?:\.\d{1,3}){2}(?![\d.])",
)
_KEY_BLOCK = re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----")
_LOCAL_PATH = re.compile(
    r"(?<!\w)/(?:Users|home|Volumes|private/(?:tmp|var/folders)|tmp)/[^\s/<>'\x22\x60]+"
    r"|(?<!\w)[a-z]:[\\/]+(?:Users|Documents and Settings|local_dev)(?:[\\/]+|\b)",
    re.IGNORECASE,
)
_TOKEN_KEYS = {"deveff_manager_token", "deveff_ingest_token", "playwright_mcp_extension_token"}
_TOKEN_KEY_PATTERN = "|".join(sorted(_TOKEN_KEYS))
_TOKEN_ASSIGNMENT = re.compile(
    rf"""(?:\b(?:{_TOKEN_KEY_PATTERN})\b["']?[ \t]*="""
    rf"""|(?P<quote>["'])(?:{_TOKEN_KEY_PATTERN})(?P=quote)[ \t]*:)[ \t]*"""
    r"""(?P<value>"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'"""
    r"""|<[^>\r\n]*>|[^ \t\r\n"';,\x60<>]+)?""",
    re.IGNORECASE,
)
_TOKEN_PLACEHOLDERS = {"[redacted]", "changeme", "placeholder", "your_token_here", "example_token"}


def _is_plaintext_token(value: str) -> bool:
    value = value.strip()
    return bool(
        value and value.casefold() not in _TOKEN_PLACEHOLDERS
        and not (value.startswith("<") and value.endswith(">"))
    )


def _has_token_assignment(text: str) -> bool:
    for assignment in _TOKEN_ASSIGNMENT.finditer(text):
        value = assignment["value"] or ""
        if value.startswith(("'", '"')) and value[-1] == value[0]:
            value = value[1:-1]
        if _is_plaintext_token(value):
            return True
    return False


def _json_has_plaintext_token(text: str, name: str) -> bool:
    try:
        # Preserve repeated object keys so every value is checked, including overwritten ones.
        pending = [json.loads(text, object_pairs_hook=tuple)]
    except (ValueError, RecursionError):
        raise ValueError(f"Invalid JSON in public member: {name}") from None
    while pending:
        node = pending.pop()
        if isinstance(node, tuple):
            for key, value in node:
                if (
                    key.casefold() in _TOKEN_KEYS and isinstance(value, str)
                    and _is_plaintext_token(value)
                ):
                    return True
                pending.extend((key, value))
        elif isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, str) and _has_token_assignment(node):
            return True
    return False


def check_public_content(name: str, content: bytes) -> None:
    rel = name.removeprefix("deveff/")
    is_json = rel.lower().endswith(".json")
    vendor_file = rel.startswith((f"{KIT}/", "offline-wheels/"))
    if vendor_file and not is_json:
        return
    text = content.decode("utf-8")
    has_token = _json_has_plaintext_token(text, name) if is_json else _has_token_assignment(text)
    if has_token:
        raise ValueError(f"Plaintext token assignment in public member: {name}")
    if vendor_file:
        return
    if _CONTRACT_MARKERS.search(text) or _PRIVATE_IPV4.search(text) or _KEY_BLOCK.search(text):
        raise ValueError(f"Private configuration or contract in public member: {name}")
    if _LOCAL_PATH.search(text):
        raise ValueError(f"Local machine path in public member: {name}")
    for literal in _HTTP_URL.findall(text):
        url = urlsplit(literal.rstrip("]),."))
        host = url.hostname
        if not host or url.username or url.password:
            raise ValueError(f"Private URL in public member: {name}")
        if host in _PUBLIC_HOSTS or host.endswith(
            (".test", ".example", ".invalid", ".example.com")
        ):
            continue
        if host == "example.com":
            continue
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError(f"Unapproved origin in public member: {name}")


def verify_archive(
    archive: ZipFile, *, expected_mode: Literal["delta", "full"] | None = None,
) -> dict[str, int]:
    manifest_name = f"deveff/{MANIFEST}"
    manifest_content = archive.read(manifest_name)
    check_public_content(manifest_name, manifest_content)
    embedded = json.loads(manifest_content)
    # Historical archives without a mode use the full layout.
    mode = embedded.get("bundle_mode", "full")
    if mode not in ("delta", "full") or (expected_mode is not None and expected_mode != mode):
        raise ValueError(f"Windows bundle mode mismatch: expected {expected_mode}, got {mode}")
    delta = mode == "delta"
    summary = validate_zip(archive, delta=delta, require_wheels=not delta)
    validate_migrations(archive)
    if delta:
        index = archive.read("deveff/frontend/dist/index.html").decode("utf-8")
        assets = set(re.findall(r"""(?:src|href)=["']\.?/(assets/[^"'?#]+)""", index))
        if not assets or any(f"deveff/frontend/dist/{asset}" not in archive.namelist()
                             for asset in assets):
            raise ValueError("Frontend index references a missing or unrecognized asset")
    inventory = embedded["payload_files"]
    if set(inventory) != set(archive.namelist()) - {manifest_name}:
        raise ValueError("Embedded manifest file list does not match ZIP")
    if embedded["file_count"] != summary["file_count"]:
        raise ValueError("Embedded manifest file count does not match ZIP")
    for name, record in inventory.items():
        content = archive.read(name)
        check_public_content(name, content)
        if len(content) != record["size_bytes"] or sha256(content) != record["sha256"]:
            raise ValueError(f"Embedded manifest size or hash differs for {name}")
    wheel_tools = audit_wheels({
        name.removeprefix("deveff/"): archive.read(name) for name in inventory
        if name.startswith("deveff/offline-wheels/")
    })
    if wheel_tools != embedded["archive_safety"]["upstream_wheel_executables"]:
        raise ValueError("Embedded manifest wheel executable inventory does not match ZIP")
    return summary


def write_checksums(scratch: Path, release: Path, checksums: dict[str, str]) -> None:
    current = release / "SHA256SUMS.txt"
    lines = current.read_text(encoding="ascii").splitlines() if current.is_file() else []
    entries = {
        path: digest
        for line in lines if "  " in line
        for digest, path in (line.split("  ", 1),)
    }
    entries.update({f"release/{name}": digest for name, digest in checksums.items()})
    (scratch / current.name).write_text(
        "".join(f"{digest}  {path}\n" for path, digest in entries.items()),
        encoding="ascii",
    )


def build(root: Path, release: Path, *, delta: bool = False) -> None:
    release.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".windows-build-", dir=release) as tmp:
        scratch = Path(tmp)
        wheels = {} if delta else resolve_wheels(root, scratch)
        payload = collect_payload(root, delta=delta)
        payload.update(wheels)
        wheel_tools = audit_wheels(wheels)
        epoch = os.getenv("SOURCE_DATE_EPOCH")
        built_at = (
            datetime.fromtimestamp(int(epoch), UTC) if epoch
            else datetime.now(UTC)
        )
        slug = "delta" if delta else "probe-bundle"
        name = f"deveff-windows-{slug}-{built_at:%Y%m%d}.zip"
        bundle = scratch / name
        # Validate the payload before embedding the manifest and publishing the finished archive.
        write_zip(bundle, payload)
        with ZipFile(bundle) as archive:
            summary = validate_zip(
                archive, require_manifest=False, require_wheels=not delta, delta=delta,
            )
        manifest = {
            "bundle_mode": "delta" if delta else "full",
            "built_at_utc": built_at.isoformat(timespec="seconds"),
            "archive_name": name,
            "file_count": summary["file_count"] + 1,
            "payload_uncompressed_bytes": sum(map(len, payload.values())),
            "max_path_utf16_units": max(summary["max_path_utf16_units"], len(f"deveff/{MANIFEST}")),
            "wheel_coverage": {
                tag: {"python": version, "platform": "win_amd64", "count": summary[tag],
                      "offline_resolver_verified": True}
                for tag, version in VERSIONS.items() if not delta
            },
            "archive_safety": {
                "symlinks": 0, "forbidden_paths": 0, "bin_directories": 0, "zip_exe_entries": 0,
                "upstream_wheel_executables": wheel_tools,
                "max_allowed_path_utf16_units": MAX_PATH,
            },
            "payload_files": {
                f"deveff/{entry}": {"size_bytes": len(data), "sha256": sha256(data)}
                for entry, data in sorted(payload.items())
            },
        }
        payload[MANIFEST] = json_bytes(manifest)
        write_zip(bundle, payload)
        with ZipFile(bundle) as archive:
            verify_archive(archive, expected_mode="delta" if delta else "full")
        if delta:
            if bundle.stat().st_size >= 2_000_000:
                raise ValueError("Windows delta bundle exceeds 2 MB")
            write_checksums(scratch, release, {name: sha256(bundle.read_bytes())})
            bundle.replace(release / name)
            (scratch / "SHA256SUMS.txt").replace(release / "SHA256SUMS.txt")
            print(f"Created {release / name} ({(release / name).stat().st_size} bytes)")
            return
        external = {
            **manifest,
            "archive_size_bytes": bundle.stat().st_size,
            "archive_sha256": sha256(bundle.read_bytes()),
        }
        (scratch / MANIFEST).write_bytes(json_bytes(external))
        write_checksums(scratch, release, {
            name: external["archive_sha256"],
            MANIFEST: sha256((scratch / MANIFEST).read_bytes()),
        })
        for item in (name, MANIFEST, "SHA256SUMS.txt"):
            (scratch / item).replace(release / item)
        print(f"Created {release / name} ({external['archive_size_bytes']} bytes)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, help="Validate an existing Windows deployment ZIP")
    parser.add_argument("--delta", action="store_true", help="Build a code-only Windows overlay")
    parser.add_argument("--expected-mode", choices=("delta", "full"), help="Require this ZIP mode")
    args = parser.parse_args()
    if args.expected_mode and not args.verify:
        parser.error("--expected-mode requires --verify")
    try:
        if args.verify:
            with ZipFile(args.verify) as archive:
                summary = verify_archive(archive, expected_mode=args.expected_mode)
                print(json.dumps(summary, indent=2))
        else:
            build(ROOT, ROOT / "release", delta=args.delta)
    except (OSError, ValueError, KeyError, BadZipFile, subprocess.CalledProcessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            print(exc.stderr, file=sys.stderr)
        print(f"Windows bundle failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
