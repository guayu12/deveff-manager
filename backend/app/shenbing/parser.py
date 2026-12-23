from __future__ import annotations

import re
from datetime import date, datetime
from functools import partial
from typing import Any, cast

from app.core.constants import (
    STAGE_ORDER,
    VALID_VERSION_STATUSES,
    StageName,
    VersionStatus,
)
from app.core.redaction import sanitize_payload, sanitize_url
from app.core.time_utils import BUSINESS_TZ, ensure_utc
from app.shenbing.records import ScrapedRequirement

LIST_FIELD_PATHS = {
    "code_reviewer_account": "reviewer.account",
    "code_reviewer_name": "reviewer.name",
    "cross_tester_account": "tester.account",
    "cross_tester_name": "tester.name",
    "due_date": "dueDate",
    "estimation": "estimation",
    "external_id": "code",
    "owner_account": "assignee.account",
    "owner_employee_id": "assignee.employeeId",
    "owner_name": "assignee.name",
    "planned_start_date": "planStartDate",
    "planned_test_date": "planTestDate",
    "priority": "priority",
    "project_id": "project_id",
    "source_done_at": "completed_at",
    "source_internal_id": "id",
    "source_updated_at": "modified_at",
    "source_url": "url",
    "stage_id": "stage_id",
    "stage_raw": "status",
    "summary": "description",
    "title": "title",
    "version_code": "version.code",
    "version_name": "version.name",
    "version_status": "version.status",
}

ACTIVITY_FIELD_PATHS = {
    "time_path": "occurredAt",
    "from_stage_path": "fromStage",
    "to_stage_path": "toStage",
    "duration_path": "duration",
}


def list_field_paths(config: dict[str, Any]) -> dict[str, str | list[str]]:
    configured = config.get("field_mapping") or {}
    return {key: configured.get(key, default) for key, default in LIST_FIELD_PATHS.items()}


def _api_fetch_enabled(strategies: list[str], config: dict[str, Any]) -> bool:
    return (
        "api_fetch" in strategies and config.get("enabled") is not False
        and bool(str(config.get("endpoint") or "").strip())
    )

def normalize_stage(raw_stage: str, stage_mapping: dict[str, str | None]) -> StageName | None:
    """Map raw Shenbing stage string to the canonical enum without silent fallback.

    Match priority:
    1. Exact match in `stage_mapping`
    2. Exact match in canonical `STAGE_ORDER` (case-insensitive)
    3. Longest-key-first substring match in `stage_mapping` (prevents "UAT测试中" -> "测试中"
       or "代码评审修改中" -> "代码评审" collisions)
    4. Returns None if unmapped. Completed aliases require exact matches.
    """
    cleaned = (raw_stage or "").strip()
    if not cleaned:
        return None
    if cleaned in stage_mapping:
        mapped = stage_mapping[cleaned]
        return mapped if mapped in STAGE_ORDER else None
    lowered = cleaned.lower()
    if lowered in STAGE_ORDER:
        return lowered

    # Longest key first to avoid shorter substrings shadowing specific stage names
    ordered_keys = sorted(
        ((k, v) for k, v in stage_mapping.items() if k and (v is None or v in STAGE_ORDER)),
        key=lambda kv: len(kv[0]),
        reverse=True,
    )
    for key, target in ordered_keys:
        if target != "completed" and key in cleaned:
            return target
    return None

def normalize_version_status(
    raw_status: str | None, mapping: dict[str, str]
) -> VersionStatus | None:
    if not raw_status:
        return None
    cleaned = raw_status.strip()
    if cleaned in mapping and mapping[cleaned] in VALID_VERSION_STATUSES:
        return cast(VersionStatus, mapping[cleaned])
    lowered = cleaned.lower()
    if lowered in VALID_VERSION_STATUSES:
        return cast(VersionStatus, lowered)
    return None

def _get_nested_value(
    obj: Any, dotted_path: str | list[str], *, first_custom: bool = True,
    custom_fields: dict[str, str] | None = None,
) -> Any:
    if isinstance(dotted_path, list):
        for path in dotted_path:
            value = _get_nested_value(obj, path, custom_fields=custom_fields)
            if value not in (None, "", [], {}):
                return value
        return None

    keys = dotted_path.split(".")
    current = obj
    if keys[0].startswith("custom_value:"):
        name = keys.pop(0).removeprefix("custom_value:")
        if not custom_fields or not isinstance(obj, dict):
            return None
        values = obj.get(custom_fields["collection"])
        if not isinstance(values, list):
            return None
        current = next(
            (entry.get(custom_fields["value"]) for entry in values
             if isinstance(entry, dict) and entry.get(custom_fields["label"]) == name),
            None,
        )
        if first_custom and isinstance(current, list):
            current = next(iter(current), None)
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current

def _parse_optional_date(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, date):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            return None
    return None

def _text_field(value: Any) -> str | None:
    return str(value) if value is not None and str(value).strip() else None


def _owner_field(
    row: dict[str, Any], config: dict[str, Any],
    fields: dict[str, str | list[str]], field: str,
) -> str | None:
    path = fields.get(f"owner_{field}", f"assignee.{field}")
    primary_path = config.get("owner_primary_path")
    custom_fields = config.get("custom_fields")
    if primary_path and _get_nested_value(
        row, primary_path, custom_fields=custom_fields,
    ) and isinstance(path, list):
        # Keep account and display name from the same person, even if one field is missing.
        path = path[:1]
    value = _get_nested_value(row, path, custom_fields=custom_fields)
    return (str(value).strip() or None) if value is not None else None

def extract_items_from_xhr_payload(
    payload: Any,
    xhr_config: dict[str, Any],
    stage_mapping: dict[str, str | None],
    version_status_mapping: dict[str, str],
) -> tuple[list[ScrapedRequirement], list[dict[str, str]], int | None]:
    items_path = str(xhr_config.get("items_path", "")).strip()
    raw_items = _get_nested_value(payload, items_path) if items_path else payload
    if not isinstance(raw_items, list):
        return [], [], None

    total_path = str(xhr_config.get("total_path", "data.total")).strip()
    raw_total = _get_nested_value(payload, total_path) if total_path else None
    expected_total = raw_total if type(raw_total) is int and raw_total >= 0 else None

    field_map = list_field_paths(xhr_config)
    stage_ids = {str(k): v for k, v in (xhr_config.get("stage_id_mapping") or {}).items()}
    results: list[ScrapedRequirement] = []
    unmapped: list[dict[str, str]] = []

    for row in raw_items:
        if not isinstance(row, dict):
            continue
        read = partial(_get_nested_value, row, custom_fields=xhr_config.get("custom_fields"))
        ext_id = str(read(field_map["external_id"]) or "").strip()
        title = str(read(field_map["title"]) or "")
        if not ext_id or not title.strip():
            continue

        prefix = str(xhr_config.get("external_id_prefix") or "")
        if prefix and not ext_id.startswith(prefix):
            ext_id = prefix + ext_id

        raw_stage = str(read(field_map["stage_raw"]) or "")
        text_stage = normalize_stage(raw_stage, stage_mapping)
        completed_label = raw_stage.strip() in (xhr_config.get("completed_stage_labels") or [])
        stage_id = _text_field(read(field_map["stage_id"]))
        if stage_id is not None and stage_id in stage_ids:
            mapped_stage = normalize_stage(stage_id, stage_ids)
            if raw_stage.strip() and mapped_stage != text_stage and not (
                mapped_stage == "completed" and text_stage is None and completed_label
            ):
                mapped_stage = None
        else:
            mapped_stage = text_stage
        if mapped_stage is None:
            unmapped.append({"external_id": ext_id, "title": title, "raw_stage": raw_stage})

        ver_status_raw = read(field_map["version_status"])
        raw_source_url = str(
            read(field_map["source_url"]) or ""
        ).strip()

        primary_path = xhr_config.get("owner_primary_path")
        developer = (
            _get_nested_value(
                row, primary_path, first_custom=False,
                custom_fields=xhr_config.get("custom_fields"),
            ) if primary_path else None
        )
        owner_account = _owner_field(row, xhr_config, field_map, "account")
        owner_name = _owner_field(row, xhr_config, field_map, "name")
        owner_source = None
        if primary_path and (owner_account or owner_name):
            owner_source = "custom_developer" if developer else "current_owner_fallback"
        developer_count = (
            len(developer) if isinstance(developer, list)
            else int(isinstance(developer, dict))
        ) if primary_path and (owner_account or owner_name or developer) else None
        results.append(
            ScrapedRequirement(
                external_id=ext_id,
                title=title,
                summary=str(read(field_map["summary"]) or ""),
                stage=mapped_stage,
                stage_raw=raw_stage,
                version_code=(
                    str(read(field_map["version_code"]) or "")
                    .strip()
                    or None
                ),
                version_status=normalize_version_status(
                    str(ver_status_raw) if ver_status_raw is not None else None,
                    version_status_mapping,
                ),
                owner_account=owner_account,
                owner_name=owner_name,
                owner_source=owner_source,
                developer_count=developer_count,
                source_done_at=_activity_timestamp(
                    read(field_map["source_done_at"])
                ),
                source_updated_at=_activity_timestamp(
                    read(field_map["source_updated_at"])
                ),
                owner_employee_id=(
                    str(
                        read(field_map["owner_employee_id"])
                        or ""
                    ).strip()
                    or None
                ),
                code_reviewer_account=(
                    str(
                        read(field_map["code_reviewer_account"])
                        or ""
                    ).strip()
                    or None
                ),
                code_reviewer_name=(
                    str(
                        read(field_map["code_reviewer_name"])
                        or ""
                    ).strip()
                    or None
                ),
                cross_tester_account=(
                    str(
                        read(field_map["cross_tester_account"])
                        or ""
                    ).strip()
                    or None
                ),
                cross_tester_name=(
                    str(
                        read(field_map["cross_tester_name"])
                        or ""
                    ).strip()
                    or None
                ),
                planned_start_date=_parse_optional_date(
                    read(field_map["planned_start_date"])
                ),
                planned_test_date=_parse_optional_date(
                    read(field_map["planned_test_date"])
                ),
                difficulty=None,
                source_url=sanitize_url(raw_source_url) or None,
                project_id=_text_field(read(field_map["project_id"])),
                source_internal_id=_text_field(read(field_map["source_internal_id"])),
                version_name=_text_field(read(field_map["version_name"])),
                priority=_text_field(read(field_map["priority"])),
                estimation=_text_field(read(field_map["estimation"])),
                due_date=_parse_optional_date(
                    read(field_map["due_date"])
                ),
                is_completed_or_archived=(
                    mapped_stage == "completed" or completed_label or text_stage == "completed"
                    or bool(_text_field(read(field_map["source_done_at"])))
                    or any(
                        read(path) in (True, "true", "1")
                        for path in xhr_config.get("completed_flags", ["completed", "archived"])
                    )
                ),
                raw_json=sanitize_payload(row, preserve_text=True),
            )
        )
    return results, unmapped, expected_total

def _activity_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=BUSINESS_TZ)
    return ensure_utc(stamp)

def normalize_activity_logs(
    rows: list[Any], config: dict[str, Any], stage_mapping: dict[str, str | None],
) -> list[dict[str, Any]]:
    events: dict[tuple[str, str | None, str], dict[str, Any]] = {}
    changes_path = config.get("changes_path")
    status_pattern = re.compile(config["status_change_regex"]) if changes_path else None
    hint = config.get("status_change_hint")
    duration_pattern = config.get("duration_regex")
    paths = {key: config.get(key, default) for key, default in ACTIVITY_FIELD_PATHS.items()}
    for row in rows:
        if not isinstance(row, dict):
            continue
        occurred = _get_nested_value(row, paths["time_path"])
        raw_from = _get_nested_value(row, paths["from_stage_path"])
        raw_to = _get_nested_value(row, paths["to_stage_path"])
        duration = _get_nested_value(row, paths["duration_path"])
        if changes_path and status_pattern is not None:
            changes = _get_nested_value(row, changes_path)
            if not isinstance(changes, str):
                continue
            matches = list(status_pattern.finditer(changes))
            if not matches:
                if hint and re.search(hint, changes):
                    raise ValueError("无法解析神兵动态的状态变更。")
                continue
            if len(matches) > 1:
                raise ValueError("单条神兵动态含多个状态变更，待人工核对。")
            change = matches[0]
            raw_from, raw_to = change["old"].strip(), change["new"].strip()
            if duration_pattern and (dwell := re.search(duration_pattern, changes)):
                duration = dwell[1]
        timestamp = _activity_timestamp(occurred)
        if not isinstance(raw_to, str) or not raw_to.strip():
            continue
        if timestamp is None:
            raise ValueError("动态含状态流转，但流转时间无效。")
        time_utc = timestamp.isoformat()
        source = raw_from.strip() if isinstance(raw_from, str) else None
        target = raw_to.strip()
        key = (time_utc, source, target)
        if key in events and (events[key]["duration"] or not duration):
            continue
        events[key] = {
            "occurred_at": time_utc,
            "raw_from_stage": source,
            "raw_to_stage": target,
            "to_stage": normalize_stage(target, stage_mapping),
            "duration": duration,
            "raw": sanitize_payload(row, preserve_text=True),
        }
    return sorted(events.values(), key=lambda event: datetime.fromisoformat(event["occurred_at"]),
                  reverse=True)
