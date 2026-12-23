"""Generate the two machine-local parts of the DevEff office extension and server projection."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from hashlib import sha256
from pathlib import Path

import yaml

# The office kit places a fixed module subset alongside tools/.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.redaction import SENSITIVE_KEY_NAMES  # noqa: E402
from app.shenbing.extension_config import EXTENSION, FILES, site_configuration  # noqa: E402
from app.shenbing.parser import ACTIVITY_FIELD_PATHS, LIST_FIELD_PATHS  # noqa: E402
from app.shenbing.push_config import (  # noqa: E402
    PushConfigError,
    mapping,
    parse_push_config,
    read_selector_document,
)

LIST_KEYS = (
    "owner_primary_path", "custom_fields", "stage_id_mapping", "completed_flags",
    "completed_stage_labels",
)
ACTIVITY_KEYS = (
    *ACTIVITY_FIELD_PATHS, "entity_id_field", "log_type_field", "trusted_log_types",
    "changes_path", "status_change_regex", "status_change_hint", "duration_regex",
)


class SelectorSnapshot:
    def __init__(self, path: Path) -> None:
        self.text = path.read_text(encoding="utf-8-sig")

    def read_text(self, *, encoding: str) -> str:
        return self.text


def keep(settings: dict, keys: tuple[str, ...]) -> dict:
    return {key: settings[key] for key in keys if key in settings}


def server_projection(source: dict) -> dict:
    config = parse_push_config(source)
    listing = config.list_settings
    fields = {name: value for name, value in listing.get("field_mapping", {}).items()
              if name in LIST_FIELD_PATHS}
    for path in [*config.field_keys.list, *config.field_keys.activity,
                 *(config.field_keys.custom or {}).values()]:
        for key in path.removeprefix("custom_value:").split("."):
            if key.casefold() in SENSITIVE_KEY_NAMES:
                raise PushConfigError("CREDENTIAL_FIELD_MAPPING_FORBIDDEN")
    # The formal selector loader requires endpoint values. The server never requests
    # source URLs in the push workflow, so only the browser keeps the actual routes.
    projected = {
        "scope_id": config.scope_id,
        "extraction": {
            "strategy_order": ["api_fetch"],
            "api_fetch": {
                "endpoint": "/__server_projection__/list",
                "project_id": config.project_id,
                "full_project_scope": True,
                "include_completed": True,
                "page_size": config.list_page_size,
                "max_pages": config.list_max_pages,
                "field_mapping": fields,
                **keep(listing, LIST_KEYS),
            },
            "activity_fetch": {
                "endpoint": "/__server_projection__/activity",
                "page_size": config.activity_page_size,
                "activity_max_pages": config.activity_max_pages,
                "activity_max_items_per_sync": config.activity_budget,
                **keep(config.activity_settings, ACTIVITY_KEYS),
            },
        },
        "stage_mapping": config.stages,
        "version_status_mapping": config.version_status,
    }
    parsed = parse_push_config(projected)
    if parsed.field_keys != config.field_keys:
        raise PushConfigError("FIELD_PROJECTION_MISMATCH")
    return projected


def generate(selectors: Path, output: Path, entry: str | None) -> str:
    output = output.resolve()
    if output.is_relative_to(ROOT) or selectors.resolve().is_relative_to(output):
        raise PushConfigError("OUTPUT_OUTSIDE_KIT_REQUIRED")
    if output.exists():
        raise PushConfigError("OUTPUT_ALREADY_EXISTS")
    snapshot = SelectorSnapshot(selectors)
    site = site_configuration(snapshot, entry)
    source = mapping(read_selector_document(snapshot))
    server = server_projection(source)
    client_bytes = (json.dumps(site, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    server_bytes = yaml.safe_dump(server, allow_unicode=True, sort_keys=False).encode("utf-8")
    output.mkdir(mode=0o700)
    try:
        extension = output / "extension"
        extension.mkdir(mode=0o700)
        for name in FILES:
            shutil.copyfile(EXTENSION / name, extension / name)
        (extension / "site.json").write_bytes(client_bytes)
        (output / "server-selectors.yaml").write_bytes(server_bytes)
    except OSError:
        shutil.rmtree(output)
        raise
    return sha256(server_bytes).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selectors", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source-entry")
    args = parser.parse_args()
    try:
        digest = generate(args.selectors, args.output, args.source_entry)
    except PushConfigError as error:
        parser.exit(2, f"DEVEFF_CONFIG_ERROR {error}\n")
    except (OSError, TypeError, ValueError, yaml.YAMLError):
        parser.exit(2, "DEVEFF_CONFIG_ERROR CONFIG_IO_OR_FORMAT_INVALID\n")
    print("DEVEFF_CONFIG_OK")
    print("server-selectors.yaml SHA-256 " + digest)


if __name__ == "__main__":
    main()
