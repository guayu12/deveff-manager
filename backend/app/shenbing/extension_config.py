"""Create a machine-local unpacked extension from the validated source settings."""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

import yaml

from app.shenbing.push_config import (
    PushConfigError,
    decode_object,
    effective_params,
    parse_push_config,
    read_selector_document,
)

EXTENSION = Path(__file__).resolve().parents[3] / "chrome-extension"
FILES = (
    "address.js", "manifest.json", "popup.css", "popup.html", "popup.js",
    "projection.js", "protocol.js", "source.js", "worker.js",
)


def business_params(value: Any) -> None:
    value = decode_object(value)
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise PushConfigError("SOURCE_REQUEST_INVALID")
            name = re.sub(r"[^a-z0-9]", "", key.lower())
            if name in {
                "auth", "authorization", "cookie", "session", "sessionid",
                "credential", "credentials", "csrf", "signature",
            } or name.endswith(("token", "password", "passwd", "apikey", "secret")):
                raise PushConfigError("SOURCE_AUTH_FIELD_FORBIDDEN")
            business_params(child)
    elif isinstance(value, list):
        for child in value:
            business_params(child)


def site_url(value: Any, base: str = "") -> tuple[str, str]:
    if not isinstance(value, str) or not value or re.search(r"[\\#\x00-\x20\x7f]", value):
        raise PushConfigError("SOURCE_URL_INVALID")
    resolved = urlsplit(urljoin(base, value))
    if (
        resolved.scheme not in ("http", "https") or not resolved.hostname
        or resolved.username is not None or resolved.password is not None
        or "%" in resolved.netloc or resolved.path.startswith("//")
    ):
        raise PushConfigError("SOURCE_URL_INVALID")
    host = resolved.hostname.encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    port = resolved.port
    if port is not None and port != (443 if resolved.scheme == "https" else 80):
        host = f"{host}:{port}"
    for key, entry in parse_qsl(resolved.query, keep_blank_values=True):
        business_params({key: entry})
    return (
        f"{resolved.scheme}://{host}",
        urlunsplit(("", "", resolved.path or "/", resolved.query, "")),
    )


def request_settings(
    settings: dict[str, Any],
    entry: str,
    origin: str,
    params: dict[str, Any],
    page_size: int,
    *,
    default_items: str | None,
) -> dict[str, Any]:
    endpoint_origin, path = site_url(settings["endpoint"], entry)
    if endpoint_origin != origin:
        raise PushConfigError("SOURCE_ENDPOINT_ORIGIN_MISMATCH")
    method = str(settings.get("method", "GET")).upper()
    content_type = settings.get("content_type") or "form"
    headers = settings.get("headers") or {}
    page = settings.get("page_param") or "page"
    size = settings.get("page_size_param") or "limit"
    items = settings.get("items_path", default_items)
    total = settings.get("total_path", "total")
    if (
        method not in ("GET", "POST") or content_type not in ("form", "json")
        or not isinstance(headers, dict)
        or any(
            not isinstance(key, str) or key.lower() != "x-requested-with"
            or value != "XMLHttpRequest"
            for key, value in headers.items()
        )
        or not all(isinstance(key, str) and key for key in (page, size, total))
        or page == size or (items is not None and not isinstance(items, str))
        or not isinstance(params, dict)
    ):
        raise PushConfigError("SOURCE_REQUEST_INVALID")
    business_params(params)
    business_params({page: None, size: None})
    return {
        "path": path, "method": method, "content_type": content_type,
        "xhr_header": bool(headers), "items_path": items or None, "total_path": total,
        "page_param": page, "page_size_param": size, "page_size": page_size,
        "paginate": default_items is not None or bool(settings.get("page_size")
                                                     or settings.get("page_param")),
        "params": params,
    }


def has_internal_id_template(value: Any) -> bool:
    if isinstance(value, str):
        return "{source_internal_id}" in value or "{id}" in value
    if isinstance(value, dict):
        return any(has_internal_id_template(item) for item in value.values())
    if isinstance(value, list):
        return any(has_internal_id_template(item) for item in value)
    return False


def site_configuration(selectors: Path, source_entry: str | None) -> dict[str, Any]:
    # Use the same YAML parser and effective parameter overlay as the push service.
    # A private copy is projected into the unpacked installation without field mappings.
    document = read_selector_document(selectors)
    config = parse_push_config(document)
    target = document.get("target") or {}
    if not isinstance(target, dict):
        raise PushConfigError("SOURCE_URL_INVALID")
    base = target.get("base_url") or ""
    selected_entry = source_entry or target.get("entry_url") or target.get("list_url") or base
    origin, path = site_url(selected_entry, base)
    if base and site_url(base)[0] != origin:
        raise PushConfigError("SOURCE_ENTRY_ORIGIN_MISMATCH")
    entry = origin + path
    listing, activity = config.list_settings, config.activity_settings
    activity_request = request_settings(
        activity, entry, origin, activity.get("params") or activity.get("extra_query_params") or {},
        config.activity_page_size, default_items=None,
    )
    if not has_internal_id_template([activity_request["path"], activity_request["params"]]):
        raise PushConfigError("ACTIVITY_INTERNAL_ID_TEMPLATE_MISSING")
    return {
        "origin": origin, "entry": path,
        "project_id": config.project_id, "scope_id": config.scope_id,
        "list": {
            **request_settings(listing, entry, origin, effective_params(listing),
                               config.list_page_size, default_items="rows"),
            "max_pages": config.list_max_pages,
        },
        "activity": activity_request,
    }


def configure(selectors: Path, output: Path, source_entry: str | None = None) -> None:
    output = output.resolve()
    if output.is_relative_to(EXTENSION.parent):
        raise PushConfigError("INSTALL_OUTSIDE_SOURCE_REQUIRED")
    settings = site_configuration(selectors, source_entry)
    serialized = json.dumps(settings, ensure_ascii=False, allow_nan=False) + "\n"
    output.mkdir()
    try:
        for name in FILES:
            shutil.copyfile(EXTENSION / name, output / name)
        (output / "site.json").write_text(serialized, encoding="utf-8")
    except OSError:
        shutil.rmtree(output)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selectors", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source-entry", help="Override the source entry URL if absent in YAML")
    args = parser.parse_args()
    try:
        configure(args.selectors, args.output, args.source_entry)
    except PushConfigError as exc:
        parser.exit(1, f"配置失败 {exc}\n")
    except (OSError, TypeError, ValueError, yaml.YAMLError):
        parser.exit(1, "配置失败 SOURCE_INSTALL_INVALID\n")
    print("已生成本地扩展。")


if __name__ == "__main__":
    main()
