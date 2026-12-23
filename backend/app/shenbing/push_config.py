from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import yaml

from app.core.constants import STAGE_ORDER
from app.schemas.push import FieldKeys
from app.shenbing.parser import ACTIVITY_FIELD_PATHS, _api_fetch_enabled, list_field_paths

FILTER_KEYS = {
    "rules",
    "conditions",
    "status",
    "stage_id",
    "assignee_id",
    "version_id",
    "keyword",
    "search",
}
FILTER_CONTAINERS = {"filter", "filters"}
FILTER_FLAGS = {"published", "shared"}
COMPLETED_SWITCHES = {"with_closed", "include_completed", "includeCompleted"}
EMPTY_CONDITIONS: tuple[object, ...] = (None, "", {}, [])


class PushConfigError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PushConfig:
    project_id: str
    scope_id: str
    list_settings: dict[str, Any]
    activity_settings: dict[str, Any]
    stages: dict[str, str | None]
    version_status: dict[str, str]
    field_keys: FieldKeys
    list_page_size: int
    list_max_pages: int
    activity_page_size: int
    activity_max_pages: int
    activity_budget: int


def mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise PushConfigError("SELECTOR_CONFIG_INVALID")
    return value


def flag_limit(value: Any, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise PushConfigError("SELECTOR_CONFIG_INVALID")
    return value


def decode_object(value: Any) -> Any:
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def merge_params(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in overlay.items():
        before = decode_object(result.get(key))
        after = decode_object(value)
        result[key] = (
            merge_params(before, after)
            if isinstance(before, dict) and isinstance(after, dict)
            else value
        )
    return result


def effective_params(listing: dict[str, Any]) -> dict[str, Any]:
    params = mapping(listing.get("params") or listing.get("extra_query_params") or {})
    completed = mapping(
        listing.get("completed_extra_params") or listing.get("include_completed_params") or {},
    )
    return merge_params(params, completed)


def scope_is_filtered(value: Any, *, in_filter: bool = False) -> bool:
    value = decode_object(value)
    if not isinstance(value, dict):
        if isinstance(value, list) and not in_filter:
            return any(scope_is_filtered(item) for item in value)
        return in_filter and value not in EMPTY_CONDITIONS

    for name, condition in value.items():
        if name in COMPLETED_SWITCHES:
            if condition not in (True, "true", "1"):
                return True
        elif name in FILTER_FLAGS and in_filter and type(condition) is bool:
            continue
        elif name in FILTER_KEYS:
            if condition not in EMPTY_CONDITIONS:
                return True
        elif scope_is_filtered(condition, in_filter=in_filter or name in FILTER_CONTAINERS):
            return True
    return False


def field_paths(values: list[Any]) -> list[str]:
    paths: set[str] = set()
    for value in values:
        for path in value if isinstance(value, list) else [value]:
            if not isinstance(path, str) or not path or any(not part for part in path.split(".")):
                raise PushConfigError("SELECTOR_CONFIG_INVALID")
            paths.add(path)
    return sorted(paths)


def read_selector_document(path: Path | None) -> dict[str, Any]:
    if path is None:
        raise PushConfigError("PUSH_NOT_CONFIGURED")
    try:
        return mapping(yaml.safe_load(path.read_text(encoding="utf-8")))
    except OSError as exc:
        raise PushConfigError("PUSH_NOT_CONFIGURED") from exc
    except (yaml.YAMLError, UnicodeError) as exc:
        raise PushConfigError("SELECTOR_CONFIG_INVALID") from exc


def load_push_config(path: Path | None) -> PushConfig:
    return parse_push_config(read_selector_document(path))


def parse_push_config(doc: dict[str, Any]) -> PushConfig:
    extraction = mapping(doc.get("extraction"))
    listing = mapping(extraction.get("api_fetch"))
    activity = mapping(extraction.get("activity_fetch"))
    strategies = extraction.get("strategy_order")
    if not isinstance(strategies, list) or "api_fetch" not in strategies:
        raise PushConfigError("API_FETCH_NOT_SELECTED")
    if listing.get("enabled") is False:
        raise PushConfigError("API_FETCH_DISABLED")
    if not _api_fetch_enabled(strategies, listing):
        raise PushConfigError("API_FETCH_ENDPOINT_MISSING")
    if listing.get("full_project_scope") is not True:
        raise PushConfigError("FULL_PROJECT_SCOPE_UNCONFIRMED")
    if listing.get("include_completed") is not True:
        raise PushConfigError("INCLUDE_COMPLETED_REQUIRED")
    try:
        query = urlsplit(str(listing["endpoint"])).query
    except ValueError as exc:
        raise PushConfigError("SELECTOR_CONFIG_INVALID") from exc
    if scope_is_filtered(effective_params(listing)) or any(
        scope_is_filtered({key: value}) for key, value in parse_qsl(query, keep_blank_values=True)
    ):
        raise PushConfigError("FULL_PROJECT_SCOPE_FILTERED")
    project = listing.get("project_id")
    if type(project) not in (str, int) or not 1 <= len(str(project).strip()) <= 64:
        raise PushConfigError("PROJECT_ID_MISSING")
    project = str(project).strip()
    scope = doc.get("scope_id", project)
    if not isinstance(scope, str) or not 1 <= len(scope) <= 64 or scope != scope.strip():
        raise PushConfigError("SELECTOR_CONFIG_INVALID")
    if (
        activity.get("enabled", True) is not True
        or not str(activity.get("endpoint") or "").strip()
        or not activity.get("entity_id_field")
        or not activity.get("log_type_field")
        or not isinstance(activity.get("trusted_log_types"), list)
        or not activity["trusted_log_types"]
        or not all(isinstance(entry, str) for entry in activity["trusted_log_types"])
    ):
        raise PushConfigError("ACTIVITY_OWNERSHIP_UNCONFIRMED")
    try:
        if activity.get("changes_path"):
            regex = activity.get("status_change_regex")
            if not isinstance(regex, str):
                raise PushConfigError("SELECTOR_CONFIG_INVALID")
            pattern = re.compile(regex)
            if not {"old", "new"} <= pattern.groupindex.keys():
                raise PushConfigError("SELECTOR_CONFIG_INVALID")
        if activity.get("status_change_hint"):
            re.compile(activity["status_change_hint"])
        duration = activity.get("duration_regex")
        if duration is not None and (
            not isinstance(duration, str) or not re.compile(duration).groups
        ):
            raise PushConfigError("SELECTOR_CONFIG_INVALID")
    except (TypeError, re.error) as exc:
        raise PushConfigError("SELECTOR_CONFIG_INVALID") from exc

    mapping(listing.get("field_mapping", {}))
    primary = listing.get("owner_primary_path")
    if primary is not None and not isinstance(primary, str):
        raise PushConfigError("SELECTOR_CONFIG_INVALID")
    completed_flags = listing.get("completed_flags", ["completed", "archived"])
    if not isinstance(completed_flags, list):
        raise PushConfigError("SELECTOR_CONFIG_INVALID")
    list_paths = field_paths(
        [
            *list_field_paths(listing).values(),
            *completed_flags,
            *([primary] if primary else []),
        ]
    )
    projection = {key: activity.get(key, default) for key, default in ACTIVITY_FIELD_PATHS.items()}
    activity_paths = field_paths(
        [
            *projection.values(),
            activity["entity_id_field"],
            activity["log_type_field"],
            *([activity["changes_path"]] if activity.get("changes_path") else []),
        ]
    )
    custom = listing.get("custom_fields")
    if custom is not None:
        custom = mapping(custom)
        if set(custom) != {"collection", "label", "value"} or not all(
            isinstance(value, str) and value and "." not in value for value in custom.values()
        ):
            raise PushConfigError("SELECTOR_CONFIG_INVALID")
    if not custom and any(path.startswith("custom_value:") for path in list_paths):
        raise PushConfigError("SELECTOR_CONFIG_INVALID")
    stages = mapping(doc.get("stage_mapping", {}))
    stage_ids = listing.get("stage_id_mapping", {})
    if not isinstance(stage_ids, dict) or not all(type(key) in (str, int) for key in stage_ids):
        raise PushConfigError("SELECTOR_CONFIG_INVALID")
    for value in (*stages.values(), *stage_ids.values()):
        if value is not None and value not in STAGE_ORDER:
            raise PushConfigError("SELECTOR_CONFIG_INVALID")
    version_status = mapping(doc.get("version_status_mapping", {}))
    return PushConfig(
        project,
        scope,
        listing,
        activity,
        stages,
        version_status,
        FieldKeys(
            list=list_paths, activity=activity_paths, custom=custom, owner_primary_path=primary
        ),
        flag_limit(listing.get("page_size", 200), 1, 1000),
        flag_limit(listing.get("max_pages", 50), 1, 250),
        flag_limit(activity.get("page_size", 50), 1, 1000),
        flag_limit(activity.get("activity_max_pages", 5), 1, 50),
        flag_limit(
            activity.get("activity_max_items_per_sync", activity.get("max_items", 20)), 1, 100
        ),
    )


def project_paths(row: dict[str, Any], paths: list[str], presence: str | None = None) -> dict:
    result: dict[str, Any] = {}
    for path in paths:
        if not path:
            continue
        source: Any = row
        keys = path.split(".")
        for key in keys:
            source = source.get(key) if isinstance(source, dict) else None
        if source is None:
            continue
        if isinstance(source, (dict, list)):
            if not source or path != presence:
                continue
            source = {"_present": True}
        node = result
        for key in keys[:-1]:
            if not isinstance(node.get(key), dict):
                node[key] = {}
            node = node[key]
        if not isinstance(node.get(keys[-1]), dict):
            node[keys[-1]] = source
    return result


def project_list_row(row: dict[str, Any], fields: FieldKeys) -> dict:
    by_label: dict[str, list[str]] = {}
    plain_paths = []
    for path in fields.list:
        if path.startswith("custom_value:"):
            label, _, subpath = path.removeprefix("custom_value:").partition(".")
            by_label.setdefault(label, []).append(subpath)
        else:
            plain_paths.append(path)
    result = project_paths(row, plain_paths, fields.owner_primary_path)
    if fields.custom is None:
        return result
    collection, label_key, value_key = (fields.custom[k] for k in ("collection", "label", "value"))
    entries = row.get(collection)
    if not isinstance(entries, list):
        return result
    projected_entries = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(raw_label := entry.get(label_key), str):
            continue
        paths = by_label.get(raw_label)
        if paths is None:
            continue
        value = entry.get(value_key)
        projected_entries.append(
            {
                label_key: raw_label,
                value_key: [project_custom_value(item, paths) for item in value]
                if isinstance(value, list)
                else project_custom_value(value, paths),
            }
        )
    result[collection] = projected_entries
    return result


def project_custom_value(value: Any, paths: list[str]) -> Any:
    if isinstance(value, dict):
        projected = project_paths(value, paths)
        return projected or ({"_present": True} if value and "" in paths else {})
    return value if "" in paths and not isinstance(value, list) else None
