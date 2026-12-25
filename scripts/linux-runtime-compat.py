"""Verify the interpreter and backend dependencies in a shared offline runtime."""

import hashlib
import importlib
import importlib.metadata
import json
import platform
import sys
from pathlib import Path


def verify(root: Path, spec_file: Path, requirements: Path) -> int:
    spec = json.loads(spec_file.read_bytes())
    runtime_id = spec.pop("runtime_id")
    spec_bytes = (json.dumps(spec, indent=2, sort_keys=True) + "\n").encode()
    expected_id = (
        f"{spec['platform']}-{spec['implementation']}-{spec['python']}-"
        f"{hashlib.sha256(spec_bytes).hexdigest()[:16]}"
    )
    pins = requirements.read_bytes()
    if runtime_id != expected_id or hashlib.sha256(pins).hexdigest() != spec["requirements_sha256"]:
        raise ValueError("Runtime ID or pinned requirements differ")
    platform_tag = f"{platform.system().lower()}-{platform.machine()}"
    if (platform_tag, sys.implementation.name, platform.python_version()) != (
        spec["platform"], spec["implementation"], spec["python"],
    ):
        raise ValueError(f"Expected {spec['platform']} {spec['implementation']} {spec['python']}")
    root = root.resolve(strict=True)
    if any(Path(path).resolve() != root for path in (sys.prefix, sys.base_prefix)):
        raise ValueError("Interpreter prefix is outside the shared Python directory")
    if not Path(sys.executable).resolve(strict=True).is_relative_to(root):
        raise ValueError("Interpreter resolves outside the shared Python directory")

    requirements_list = pins.decode().splitlines()
    for pin in requirements_list:
        name, version = pin.split("==")
        dist = importlib.metadata.distribution(name)
        if dist.version != version or not dist.locate_file("").resolve().is_relative_to(root):
            raise ValueError(f"Expected {pin} in the shared Python directory")
    for name in ("sqlite3", "ssl", "fastapi", "uvicorn", "sqlalchemy", "alembic",
                 "pydantic_settings", "yaml"):
        module = importlib.import_module(name)
        if not Path(module.__file__).resolve().is_relative_to(root):
            raise ValueError(f"{name} resolves outside the shared Python directory")
    return len(requirements_list)


if __name__ == "__main__":
    try:
        count = verify(*(Path(value) for value in sys.argv[1:]))
    except (OSError, ValueError, KeyError, ImportError) as error:
        sys.exit(f"Incompatible runtime: {error}")
    print(f"Runtime verified: {count} pinned dependencies.")
