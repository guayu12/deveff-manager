from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import stat
import subprocess
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo

import pytest
from sqlalchemy import Engine

from app.collector import cli, probe_env
from app.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "package_windows_bundle", ROOT / "scripts/package_windows_bundle.py",
)
assert spec is not None and spec.loader is not None
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)


def test_probe_env_writes_reports_without_mutating_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    db_path = data / "deveff.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE alembic_version (version_num TEXT)")
        db.execute("INSERT INTO alembic_version VALUES ('20261218_0001')")
    before = db_path.read_bytes()
    kit = tmp_path / "kit"
    cli_path = kit / probe_env.OFFLINE_MCP_JS_ENTRIES["playwright"]
    cli_path.parent.mkdir(parents=True)
    cli_path.touch()
    manifest = kit / probe_env.BRIDGE_MANIFEST
    manifest.parent.mkdir(parents=True)
    manifest.touch()

    called = []
    real_run = subprocess.run

    def version(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        called.append(command)
        assert kwargs.get("shell", False) is False
        assert all("powershell" not in part.lower() and ".ps1" not in part.lower()
                   for part in command)
        if command[0] == "file":
            return real_run(command, **kwargs)
        return subprocess.CompletedProcess(command, 0, "Version 0.0.87\n", "")

    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        cli, "get_settings",
        lambda: Settings(mcp_offline_kit_dir=str(kit), acp_mode="mock_acp"),
    )
    monkeypatch.setattr(probe_env, "resolve_executable", lambda _: sys.executable)
    monkeypatch.setattr(probe_env.subprocess, "run", version)
    monkeypatch.setattr(probe_env, "_non_loopback_ipv4", lambda: ["192.0.2.30"])
    assert cli.main(["probe-env"]) == 0
    assert db_path.read_bytes() == before
    assert not list(data.glob("deveff.db-*"))
    assert not (data / "acp_sandbox").exists()
    report = json.loads((data / "probe_env_report.json").read_text(encoding="utf-8"))
    assert report["sqlite"]["journal_mode"] == "wal"
    assert report["sqlite"]["foreign_keys"] is True
    assert report["sqlite"]["at_head"] is True
    assert report["acp"] == {"mode": "mock_acp", "reachable": True, "protocol_version": 1}
    assert report["offline_kit"]["node_cli"]["version"] == "0.0.87"
    assert [sys.executable, str(cli_path), "--version"] in called
    md = (data / "probe_env_report.md").read_text(encoding="utf-8")
    assert md.startswith("# DevEff") and "SQLite" in md and "ACP initialize" in md


def test_probe_reads_live_wal_revision(tmp_path: Path) -> None:
    path = tmp_path / "deveff.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("CREATE TABLE alembic_version (version_num TEXT)")
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("INSERT INTO alembic_version VALUES ('new_head')")
        db.commit()
        state = probe_env._sqlite_status(path, ("new_head",))
    assert state["at_head"] is True


def sample_payload() -> dict[str, bytes]:
    payload = {
        name: b"{}" if name.endswith(".json") else b"test fixture" for name in bundle.REQUIRED
    }
    for name in ("deveff.bat", "scripts/deveff.sh"):
        payload[name] = (ROOT / name).read_bytes()
    payload["frontend/dist/assets/index.js"] = b""
    for tag in bundle.VERSIONS:
        abi = f"cp{tag[2:]}"
        payload[f"offline-wheels/{tag}/pyyaml-1.0.0-{abi}-{abi}-win_amd64.whl"] = b""
    return payload


def test_validate_windows_bundle(tmp_path: Path) -> None:
    path = tmp_path / "test.zip"
    bundle.write_zip(path, sample_payload())
    with ZipFile(path) as archive:
        assert bundle.validate_zip(archive)["max_path_utf16_units"] <= 205
        assert archive.testzip() is None


@pytest.mark.parametrize("mode", ["delta", "full"])
@pytest.mark.parametrize("damage", [
    None, "backend/app/main.py", "backend/app/collector/cli.py", "frontend/dist/favicon.svg",
    "hash-mismatch", "host-binary",
])
def test_verify_bundle_cli(tmp_path: Path, mode: str, damage: str | None) -> None:
    payload = sample_payload()
    del payload[bundle.MANIFEST]
    asset = "frontend/dist/assets/index.js"
    if mode == "delta":
        allowed = bundle.COMMON_REQUIRED - {bundle.MANIFEST}
        payload = {name: payload[name] for name in allowed}
        payload[asset] = b""
    else:
        wheel = BytesIO()
        with ZipFile(wheel, "w"):
            pass
        for name in payload:
            if name.startswith("offline-wheels/"):
                payload[name] = wheel.getvalue()
    payload["frontend/dist/index.html"] = b'<script src="/assets/index.js"></script>'
    payload[bundle.INITIAL_MIGRATION] = (ROOT / bundle.INITIAL_MIGRATION).read_bytes()
    if damage == "host-binary":
        payload[asset] = b"\x7fELF"
    elif damage is not None and damage != "hash-mismatch":
        del payload[damage]

    manifest = {
        "bundle_mode": mode,
        "file_count": len(payload) + 1,
        "archive_safety": {"upstream_wheel_executables": {}},
        "payload_files": {
            f"deveff/{name}": {"size_bytes": len(content), "sha256": bundle.sha256(content)}
            for name, content in payload.items()
        },
    }
    if damage == "hash-mismatch":
        payload[asset] = b"changed after manifest creation"
    payload[bundle.MANIFEST] = bundle.json_bytes(manifest)
    path = tmp_path / "bundle.zip"
    bundle.write_zip(path, payload)
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/package_windows_bundle.py"),
         "--verify", str(path), "--expected-mode", mode],
        capture_output=True, text=True, check=False,
    )
    if damage is None:
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["file_count"] == len(payload)
    else:
        assert result.returncode == 1
        if damage == "hash-mismatch":
            assert f"Embedded manifest size or hash differs for deveff/{asset}" in result.stderr
        elif damage == "host-binary":
            assert f"Non-Windows binary in ZIP: deveff/{asset}" in result.stderr
        else:
            assert "Missing ZIP entrypoints" in result.stderr
            assert f"deveff/{damage}" in result.stderr


@pytest.mark.parametrize("name", [
    "node_modules/nested/node_modules/.bin/tool",
    "backend/.env", "backend/config/shenbing_selectors.yaml", "backend/.venv/pyvenv.cfg",
    "backend/tests/test_app.py", "backend/app/tests/test_app.py",
    "data/deveff.db-wal", "data/browser_profile/Cookies",
    "frontend/node_modules/test/package.json", "docs/.DS_Store", "docs/bad.ps1",
    "docs/browse.exe", "docs/browse-darwin-arm64/index.js", "docs/browse-windows-x64/index.js",
    "docs/../escape", "docs/" + "a" * 200,
])
def test_bundle_rejects_forbidden_paths(tmp_path: Path, name: str) -> None:
    payload = sample_payload()
    payload[name] = b"synthetic contamination"
    path = tmp_path / "bad.zip"
    bundle.write_zip(path, payload)
    with ZipFile(path) as archive, pytest.raises(ValueError, match="Forbidden or unsafe"):
        bundle.validate_zip(archive)


def test_bundle_rejects_symlinks(tmp_path: Path) -> None:
    path = tmp_path / "linked.zip"
    bundle.write_zip(path, sample_payload())
    with ZipFile(path, "a") as archive:
        link = ZipInfo("deveff/docs/link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(link, "target")
    with ZipFile(path) as archive, pytest.raises(ValueError, match="not a regular file"):
        bundle.validate_zip(archive)


@pytest.mark.parametrize("damage", ["missing MCP", "mixed line endings"])
def test_bundle_rejects_incomplete_payload(tmp_path: Path, damage: str) -> None:
    payload = sample_payload()
    if damage == "missing MCP":
        del payload[bundle.MCP_CLI]
    else:
        payload["deveff.bat"] += b"echo mixed\n"
    path = tmp_path / "incomplete.zip"
    bundle.write_zip(path, payload)
    with ZipFile(path) as archive, pytest.raises(ValueError, match="Missing ZIP|pure CRLF"):
        bundle.validate_zip(archive)


def test_prebuilt_home_and_legacy_favicon(
    db_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text('<link rel="icon" href="/favicon.svg">', encoding="utf-8")
    icon = '<svg xmlns="http://www.w3.org/2000/svg"/>'
    (dist / "favicon.svg").write_text(icon, encoding="utf-8")
    monkeypatch.setenv("SERVE_FRONTEND_DIST", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(Settings, "frontend_dist_dir", property(lambda _self: dist))
    with TestClient(create_app(db_engine=db_engine)) as web:
        assert web.get("/").status_code == 200
        for path in ("/favicon.ico", "/favicon.svg"):
            response = web.get(path)
            assert response.status_code == 200 and response.text == icon


def test_prebuilt_home_serves_new_assets_after_same_size_overlay(
    db_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.staticfiles import StaticFiles
    from fastapi.testclient import TestClient

    from app.core.config import get_settings
    from app.main import create_app

    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    index = dist / "index.html"
    old_html = '<script type="module" src="/assets/index-old.js"></script>'
    new_html = old_html.replace("index-old", "index-new")
    archive_mtime = 315532800  # ZIP timestamp shared by both releases.
    index.write_text(old_html, encoding="utf-8")
    os.utime(index, (archive_mtime, archive_mtime))

    old_home = TestClient(StaticFiles(directory=dist, html=True)).get("/")
    assert old_home.status_code == 200 and old_home.text == old_html
    cached_headers = {
        "If-None-Match": old_home.headers["etag"],
        "If-Modified-Since": old_home.headers["last-modified"],
    }

    index.write_text(new_html, encoding="utf-8")
    os.utime(index, (archive_mtime, archive_mtime))
    (assets / "index-new.js").write_text("export {};", encoding="utf-8")
    monkeypatch.setenv("SERVE_FRONTEND_DIST", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(Settings, "frontend_dist_dir", property(lambda _self: dist))

    with TestClient(create_app(db_engine=db_engine)) as web:
        for path in ("/", "/index.html"):
            home = web.get(path, headers=cached_headers)
            assert home.status_code == 200, (path, home.status_code, home.headers)
            assert home.text == new_html
            assert home.headers["cache-control"] == "no-store"
            head = web.head(path, headers=cached_headers)
            assert head.status_code == 200 and not head.content
            assert head.headers["cache-control"] == "no-store"

        asset = web.get("/assets/index-new.js")
        assert asset.status_code == 200 and asset.text == "export {};"
        assert web.get(
            "/assets/index-new.js", headers={"If-None-Match": asset.headers["etag"]},
        ).status_code == 304


def test_build_delta_overlay_preserves_existing_runtime_files(tmp_path: Path) -> None:
    from hashlib import sha256
    from shutil import copy2, copytree

    source = tmp_path / "source"
    # Use the real packager and runtime source tree with a minimal prebuilt Vite payload.
    for name in bundle.DELTA_SOURCES:
        path = ROOT / name
        if name == "frontend/dist":
            continue
        target = source / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.is_dir():
            copytree(path, target)
        else:
            copy2(path, target)
    dist = source / "frontend/dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<script src="/assets/index.js"></script>', encoding="utf-8")
    (dist / "assets/index.js").write_text("window.devEffBundle = true;", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")

    parent = tmp_path / "installed"
    sentinels = {
        parent / "deveff" / name: b"original-runtime-data\0" + name.encode()
        for name in (
            "backend/.env", "data/deveff.db", "backend/.venv/sentinel",
            "agent-browser-offline-kit/sentinel", "backend/config/shenbing_selectors.yaml",
        )
    }
    for path, content in sentinels.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    old_runner = parent / "deveff/deveff.bat"
    old_runner.write_bytes(b"old")
    release = tmp_path / "release"
    release.mkdir()
    checksum_file = release / "SHA256SUMS.txt"
    baseline = "0" * 64 + "  release/windows-local/old-probe.zip\n"
    checksum_file.write_text(baseline, encoding="ascii")

    bundle.build(source, release, delta=True)
    artifact, = release.glob("*delta-*.zip")
    with ZipFile(artifact) as zip_file:
        app_files = {
            path.relative_to(ROOT).as_posix() for path in (ROOT / "backend/app").rglob("*.py")
        }
        assert {f"deveff/{name}" for name in app_files} <= set(zip_file.namelist())
        assert bundle.verify_archive(zip_file, expected_mode="delta")["file_count"] > 25
        with pytest.raises(ValueError, match="mode mismatch"):
            bundle.verify_archive(zip_file, expected_mode="full")
        assert zip_file.testzip() is None
        assert all("shenbing_rescue_service" not in name for name in zip_file.namelist())
        zip_file.extractall(parent)
    for scenario, match in [
        (bundle.INITIAL_MIGRATION, "Missing ZIP entrypoints"),
        ("extra-revision", "Unexpected Alembic revision files"),
    ]:
        with ZipFile(artifact) as original:
            manifest = json.loads(original.read("deveff/BUNDLE_MANIFEST.json"))
            payload = {
                name.removeprefix("deveff/"): original.read(name)
                for name in manifest["payload_files"]
            }
        if scenario == "extra-revision":
            payload["backend/alembic/versions/20260101_0001_extra.py"] = b"# extra revision"
        else:
            payload.pop(scenario)
        manifest["payload_files"] = {
            f"deveff/{name}": {"size_bytes": len(content), "sha256": sha256(content).hexdigest()}
            for name, content in payload.items()
        }
        manifest["file_count"] = len(payload) + 1
        payload[bundle.MANIFEST] = bundle.json_bytes(manifest)
        broken = tmp_path / "missing.zip"
        bundle.write_zip(broken, payload)
        with ZipFile(broken) as zip_file, pytest.raises(ValueError, match=match):
            bundle.verify_archive(zip_file, expected_mode="delta")
    for path, content in sentinels.items():
        assert path.read_bytes() == content
    assert old_runner.read_bytes() == (source / "deveff.bat").read_bytes()
    checksums = checksum_file.read_text(encoding="ascii")
    assert checksums.startswith(baseline)
    assert (
        f"{sha256(artifact.read_bytes()).hexdigest()}  release/windows-local/{artifact.name}\n"
        in checksums
    )
