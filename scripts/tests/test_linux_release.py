"""Targeted release compatibility checks. Run with unittest discovery."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


packer = load("packer", "package_linux_release.py")
compat = load("compat", "linux-runtime-compat.py")


class LinuxRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.pins = packer.ROOT / packer.REQUIREMENTS
        self.spec, _, self.records = packer.runtime_spec(self.pins.read_bytes())
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.spec_path = self.root / "RUNTIME.json"
        self.spec_path.write_bytes(packer.json_file(self.spec))
        self.binary = self.root / "python3.12"
        self.binary.touch()
        self.module_path = self.root / "module.py"
        self.module_path.touch()

    def test_changed_requirements_require_new_runtime_lock(self):
        pins = self.pins.read_bytes().replace(b"uvicorn==0.57.0", b"uvicorn==0.58.0")
        self.assertNotEqual(pins, self.pins.read_bytes())
        with self.assertRaisesRegex(ValueError, "pins differ"):
            packer.runtime_spec(pins)

    def test_darwin_and_wrong_python_patch_rejected(self):
        with (
            patch.object(compat.platform, "system", return_value="Darwin"),
            patch.object(compat.platform, "machine", return_value="arm64"),
            patch.object(compat.platform, "python_version", return_value=self.spec["python"]),
            self.assertRaisesRegex(ValueError, "Expected linux-aarch64 cpython"),
        ):
            compat.verify(self.root, self.spec_path, self.pins)
        with (
            patch.object(compat.platform, "system", return_value="Linux"),
            patch.object(compat.platform, "machine", return_value="aarch64"),
            patch.object(compat.platform, "python_version", return_value="3.12.0"),
            self.assertRaisesRegex(ValueError, "Expected linux-aarch64 cpython"),
        ):
            compat.verify(self.root, self.spec_path, self.pins)

    def test_matching_versions_and_location_required(self):
        versions = dict(pin.split("==") for pin in self.records)
        imported = SimpleNamespace(__file__=str(self.module_path))

        def distribution(name):
            return SimpleNamespace(version=versions[name], locate_file=lambda _: self.root)

        with (
            patch.object(compat.platform, "system", return_value="Linux"),
            patch.object(compat.platform, "machine", return_value="aarch64"),
            patch.object(compat.platform, "python_version", return_value=self.spec["python"]),
            patch.object(compat.sys, "prefix", str(self.root)),
            patch.object(compat.sys, "base_prefix", str(self.root)),
            patch.object(compat.sys, "executable", str(self.binary)),
            patch.object(compat.importlib.metadata, "distribution", side_effect=distribution),
            patch.object(compat.importlib, "import_module", return_value=imported),
        ):
            self.assertEqual(compat.verify(self.root, self.spec_path, self.pins), len(self.records))
            imported.__file__ = __file__
            with self.assertRaisesRegex(ValueError, "resolves outside"):
                compat.verify(self.root, self.spec_path, self.pins)
            versions["uvicorn"] = "0"
            with self.assertRaisesRegex(ValueError, "Expected uvicorn=="):
                compat.verify(self.root, self.spec_path, self.pins)

    def test_changed_runtime_metadata_rejected(self):
        self.spec["python"] = "3.12.0"
        self.spec_path.write_bytes(packer.json_file(self.spec))
        with self.assertRaisesRegex(ValueError, "Runtime ID or pinned requirements differ"):
            compat.verify(self.root, self.spec_path, self.pins)
