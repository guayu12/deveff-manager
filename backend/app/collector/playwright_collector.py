from __future__ import annotations

import asyncio
import contextlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qsl, quote, urlparse

import yaml

from app.collector.base import (
    AuthRequiredError,
    BaseShenbingCollector,
    CollectionResult,
    CollectorToolError,
    ScrapedRequirement,
)
from app.collector.inpage_fetch import fetch_json
from app.collector.mcp_client import (
    CollectionTab,
    PlaywrightMcpBridge,
    _parse_json_from_text,
    extract_result_section,
)
from app.core.config import REPO_ROOT, Settings, get_settings
from app.core.constants import (
    STAGE_ORDER,
    VALID_VERSION_STATUSES,
    StageName,
    SyncMode,
    SyncStatus,
    VersionStatus,
)
from app.core.redaction import sanitize_log_text, sanitize_payload, sanitize_url
from app.core.time_utils import BUSINESS_TZ, ensure_utc, utcnow

# Real @playwright/mcp@0.0.87 browser_network_requests format:
#   "12. [GET] https://tracker.example.test/api/requirements => [200] OK"
_NETWORK_LINE_RE = re.compile(r"^\s*(\d+)\.\s+\[[A-Z]+\]\s+(\S+)")


def load_selector_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"Shenbing selector config not found at {path}. "
            "Copy backend/config/shenbing_selectors.example.yaml to "
            "backend/config/shenbing_selectors.yaml first."
        )
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def _api_fetch_enabled(strategies: list[str], config: dict[str, Any]) -> bool:
    return (
        "api_fetch" in strategies and config.get("enabled") is not False
        and bool(str(config.get("endpoint") or "").strip())
    )


def describe_selectors(settings: Settings) -> dict[str, str | bool | None]:
    path = settings.resolved_selectors_path
    info: dict[str, str | bool | None] = {
        "file": sanitize_log_text(path.name), "strategy": None, "project_id": None,
        "include_completed": None,
    }
    try:
        config = load_selector_config(path)
        extraction = config.get("extraction") or {}
        api = extraction.get("api_fetch") or {}
        strategies = list(extraction.get("strategy_order") or ["xhr", "dom_evaluate"])
        use_api = _api_fetch_enabled(strategies, api)
        completed = api.get("include_completed")
        if use_api and isinstance(completed, bool):
            info["include_completed"] = completed
        for strategy in ["api_fetch"] if use_api and completed is True else strategies:
            if strategy == "api_fetch" and use_api:
                project = str(api.get("project_id") or "")
                info.update(strategy="api_fetch", project_id=project if project.isdigit() else None)
                break
            if strategy in {"xhr", "dom_evaluate"}:
                info["strategy"] = "dom" if strategy == "dom_evaluate" else strategy
                break
    except (OSError, ValueError, yaml.YAMLError, AttributeError):
        pass
    return info


def is_sso_redirect(
    current_url: str,
    body_text: str,
    auth_config: dict[str, Any],
) -> tuple[bool, str | None]:
    """Check whether the browser landed on an enterprise SSO / login wall."""
    url_patterns = auth_config.get("sso_url_patterns") or []
    for pattern in url_patterns:
        if current_url and re.search(str(pattern), current_url):
            return True, f"检测到跳转至企业 SSO 登录地址（命中规则 {pattern}）"

    text_markers = auth_config.get("sso_text_markers") or []
    auth_markers = auth_config.get("authenticated_text_markers") or []
    has_auth_marker = any(str(m) in body_text for m in auth_markers) if auth_markers else False
    if not has_auth_marker:
        for marker in text_markers:
            if str(marker) and str(marker) in body_text:
                return True, f"页面出现未登录特征文案「{marker}」"

    return False, None


def _http_origin(url: str) -> tuple[str, str, int] | None:
    try:
        parsed = urlparse(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname or parsed.username or parsed.password
        ):
            return None
        default_port = 443 if parsed.scheme == "https" else 80
        return parsed.scheme, parsed.hostname, parsed.port or default_port
    except ValueError:
        return None


def is_origin_allowed(current_url: str, allowed_origins: list[str]) -> bool:
    """Require an HTTP(S) origin from the configured allowlist."""
    origin = _http_origin(current_url)
    return origin is not None and origin in {_http_origin(url) for url in allowed_origins}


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


def _text_field(
    row: dict[str, Any], fields: dict[str, str | list[str]], field: str, default: str,
) -> str | None:
    value = _get_nested_value(row, fields.get(field, default))
    if value is None:
        return None
    return str(value) if str(value).strip() else None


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

    field_map: dict[str, str | list[str]] = xhr_config.get("field_mapping") or {}
    stage_ids = {str(k): v for k, v in (xhr_config.get("stage_id_mapping") or {}).items()}
    results: list[ScrapedRequirement] = []
    unmapped: list[dict[str, str]] = []

    for row in raw_items:
        if not isinstance(row, dict):
            continue
        ext_id = str(_get_nested_value(row, field_map.get("external_id", "code")) or "").strip()
        title = str(_get_nested_value(row, field_map.get("title", "title")) or "")
        if not ext_id or not title.strip():
            continue

        prefix = str(xhr_config.get("external_id_prefix") or "")
        if prefix and not ext_id.startswith(prefix):
            ext_id = prefix + ext_id

        raw_stage = str(_get_nested_value(row, field_map.get("stage_raw", "status")) or "")
        text_stage = normalize_stage(raw_stage, stage_mapping)
        completed_label = raw_stage.strip() in (xhr_config.get("completed_stage_labels") or [])
        stage_id = _text_field(row, field_map, "stage_id", "stage_id")
        if stage_id is not None and stage_id in stage_ids:
            mapped_stage = normalize_stage(stage_id, stage_ids)
            if mapped_stage == "completed" and raw_stage.strip() and not (
                text_stage == "completed" or (text_stage is None and completed_label)
            ):
                mapped_stage = None
        else:
            mapped_stage = text_stage
        if mapped_stage is None:
            unmapped.append({"external_id": ext_id, "title": title, "raw_stage": raw_stage})

        ver_status_raw = _get_nested_value(row, field_map.get("version_status", "version.status"))
        raw_source_url = str(
            _get_nested_value(row, field_map.get("source_url", "url")) or ""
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
                summary=str(_get_nested_value(row, field_map.get("summary", "description")) or ""),
                stage=mapped_stage,
                stage_raw=raw_stage,
                version_code=(
                    str(_get_nested_value(row, field_map.get("version_code", "version.code")) or "")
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
                    _get_nested_value(row, field_map.get("source_done_at", "completed_at"))
                ),
                source_updated_at=_activity_timestamp(
                    _get_nested_value(row, field_map.get("source_updated_at", "modified_at"))
                ),
                owner_employee_id=(
                    str(
                        _get_nested_value(
                            row, field_map.get("owner_employee_id", "assignee.employeeId")
                        )
                        or ""
                    ).strip()
                    or None
                ),
                code_reviewer_account=(
                    str(
                        _get_nested_value(
                            row, field_map.get("code_reviewer_account", "reviewer.account")
                        )
                        or ""
                    ).strip()
                    or None
                ),
                code_reviewer_name=(
                    str(
                        _get_nested_value(row, field_map.get("code_reviewer_name", "reviewer.name"))
                        or ""
                    ).strip()
                    or None
                ),
                cross_tester_account=(
                    str(
                        _get_nested_value(
                            row, field_map.get("cross_tester_account", "tester.account")
                        )
                        or ""
                    ).strip()
                    or None
                ),
                cross_tester_name=(
                    str(
                        _get_nested_value(row, field_map.get("cross_tester_name", "tester.name"))
                        or ""
                    ).strip()
                    or None
                ),
                planned_start_date=_parse_optional_date(
                    _get_nested_value(row, field_map.get("planned_start_date", "planStartDate"))
                ),
                planned_test_date=_parse_optional_date(
                    _get_nested_value(row, field_map.get("planned_test_date", "planTestDate"),
                                      custom_fields=xhr_config.get("custom_fields"))
                ),
                difficulty=None,
                source_url=sanitize_url(raw_source_url) or None,
                project_id=_text_field(row, field_map, "project_id", "project_id"),
                source_internal_id=_text_field(row, field_map, "source_internal_id", "id"),
                version_name=_text_field(row, field_map, "version_name", "version.name"),
                priority=_text_field(row, field_map, "priority", "priority"),
                estimation=_text_field(row, field_map, "estimation", "estimation"),
                due_date=_parse_optional_date(
                    _get_nested_value(row, field_map.get("due_date", "dueDate"))
                ),
                is_completed_or_archived=(
                    mapped_stage == "completed" or completed_label or text_stage == "completed"
                    or bool(_text_field(row, field_map, "source_done_at", "completed_at"))
                    or any(
                        _get_nested_value(row, path) in (True, "true", "1")
                        for path in xhr_config.get("completed_flags", ["completed", "archived"])
                    )
                ),
                raw_json=sanitize_payload(row, preserve_text=True),
            )
        )
    return results, unmapped, expected_total


def extract_items_from_dom_rows(
    rows: list[dict[str, Any]],
    stage_mapping: dict[str, str | None],
    version_status_mapping: dict[str, str],
) -> tuple[list[ScrapedRequirement], list[dict[str, str]]]:
    results: list[ScrapedRequirement] = []
    unmapped: list[dict[str, str]] = []
    for row in rows:
        ext_id = str(row.get("external_id") or "").strip()
        title = str(row.get("title") or "")
        if not ext_id or not title.strip():
            continue
        raw_stage = str(row.get("stage_raw") or "")
        mapped_stage = normalize_stage(raw_stage, stage_mapping)
        if mapped_stage is None:
            unmapped.append({"external_id": ext_id, "title": title, "raw_stage": raw_stage})
        raw_url = str(row.get("source_url") or "").strip()
        results.append(
            ScrapedRequirement(
                external_id=ext_id,
                title=title,
                summary=str(row.get("summary") or ""),
                stage=mapped_stage,
                stage_raw=raw_stage,
                version_code=str(row.get("version_code") or "").strip() or None,
                version_status=normalize_version_status(
                    str(row.get("version_status") or "") or None,
                    version_status_mapping,
                ),
                owner_account=str(row.get("owner_account") or "").strip() or None,
                owner_name=str(row.get("owner_name") or "").strip() or None,
                code_reviewer_name=str(row.get("code_reviewer_name") or "").strip() or None,
                cross_tester_name=str(row.get("cross_tester_name") or "").strip() or None,
                planned_start_date=_parse_optional_date(row.get("planned_start_date")),
                planned_test_date=_parse_optional_date(row.get("planned_test_date")),
                difficulty=None,
                source_url=sanitize_url(raw_url) or None,
                is_completed_or_archived=(
                    mapped_stage == "completed"
                    or any(row.get(flag) in (True, "true", "1") for flag in (
                        "is_completed_or_archived", "completed", "archived",
                    ))
                ),
                raw_json=sanitize_payload(row, preserve_text=True),
            )
        )
    return results, unmapped


def _build_dom_extract_js(dom_config: dict[str, Any]) -> str:
    row_selector = json.dumps(str(dom_config.get("row_selector", "table tbody tr")))
    fields_spec = json.dumps(dom_config.get("fields") or {})
    return (
        "() => {"
        f"  const rows = Array.from(document.querySelectorAll({row_selector}));"
        f"  const spec = {fields_spec};"
        "  return rows.map((tr) => {"
        "    const out = {};"
        "    for (const [key, cfg] of Object.entries(spec)) {"
        "      const el = cfg && cfg.selector ? tr.querySelector(cfg.selector) : null;"
        "      if (!el) { out[key] = ''; continue; }"
        "      out[key] = cfg.attr"
        "        ? (el.getAttribute(cfg.attr) || '')"
        "        : (el.textContent || '').trim();"
        "    }"
        "    return out;"
        "  });"
        "}"
    )


def _match_network_entries(
    raw_network_text: str, structured: Any, patterns: list[str]
) -> list[int]:
    """Extract 1-based request indices matching URL patterns from Playwright MCP output."""
    matched: list[int] = []
    seen: set[int] = set()

    if isinstance(structured, dict) and isinstance(structured.get("requests"), list):
        for pos, entry in enumerate(structured["requests"], start=1):
            if not isinstance(entry, dict):
                continue
            url = str(entry.get("url", ""))
            raw_idx = entry.get("index", pos)
            try:
                req_idx = int(raw_idx)
            except (TypeError, ValueError):
                continue
            if (
                req_idx >= 1
                and req_idx not in seen
                and any(re.search(pat, url) for pat in patterns)
            ):
                seen.add(req_idx)
                matched.append(req_idx)
        if matched:
            return matched

    section = extract_result_section(raw_network_text)
    for line in section.splitlines():
        m = _NETWORK_LINE_RE.match(line)
        if not m:
            continue
        req_idx = int(m.group(1))
        url = m.group(2)
        if req_idx >= 1 and req_idx not in seen and any(re.search(pat, url) for pat in patterns):
            seen.add(req_idx)
            matched.append(req_idx)
    return matched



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
    for row in rows:
        if not isinstance(row, dict):
            continue
        occurred = _get_nested_value(row, config.get("time_path", "occurredAt"))
        raw_from = _get_nested_value(row, config.get("from_stage_path", "fromStage"))
        raw_to = _get_nested_value(row, config.get("to_stage_path", "toStage"))
        duration = _get_nested_value(row, config.get("duration_path", "duration"))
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


@dataclass(frozen=True, slots=True)
class ActivityWatermark:
    raw_stage: str
    source_internal_id: str | None
    synced_stage: str | None
    synced_at: datetime | None
    error: str | None
    checked_stage: str | None = None
    checked_at: datetime | None = None
    source_updated_at: datetime | None = None

    def covers(self, item: ScrapedRequirement) -> bool:
        return (
            ((self.synced_at is not None and self.synced_stage == item.stage_raw)
             or (self.checked_at is not None and self.checked_stage == item.stage_raw))
            and self.source_updated_at == item.source_updated_at
            and self.raw_stage == item.stage_raw
            and (not item.source_internal_id or self.source_internal_id == item.source_internal_id)
            and self.error is None
        )

    def retry_order(self, item: ScrapedRequirement) -> str:
        return (self.error or "") if self.raw_stage == item.stage_raw else ""


def _has_plan_filter(params: Any) -> bool:
    if isinstance(params, dict):
        return any(_has_plan_filter(key) or _has_plan_filter(value)
                   for key, value in params.items())
    if isinstance(params, list):
        return any(_has_plan_filter(value) for value in params)
    if isinstance(params, str):
        return bool(re.search(
            r"(?i)(?<![a-z])(?:plan|iteration|sprint|version)(?:_?(?:id|code)s?)?(?![a-z])",
            params,
        ))
    return False


def _json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def _request_params(config: dict[str, Any]) -> dict[str, Any]:
    return dict(config.get("params") or config.get("extra_query_params") or {})


def _with_completed_filters(defaults: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    merged = dict(defaults)
    for key, value in extra.items():
        current = merged.get(key)
        current_object, extra_object = _json_object(current), _json_object(value)
        if current_object is not None and extra_object is not None:
            merged[key] = _with_completed_filters(current_object, extra_object)
        elif current != value and _has_plan_filter([key, current]):
            raise ValueError("完成项筛选不能替换已配置的计划或版本条件。")
        else:
            merged[key] = value
    return merged


def _matches_full_scope(config: dict[str, Any], params: dict[str, Any]) -> bool:
    scope = config.get("full_sync_scope")
    if not isinstance(scope, dict):
        return False
    query_field = scope.get("query_field")
    if not isinstance(query_field, str) or not query_field:
        return False
    query = _json_object(params.get(query_field))
    if query is None:
        return False

    def matches(data: dict[str, Any], required: Any, optional: Any) -> bool:
        if not isinstance(required, dict) or not isinstance(optional, dict):
            return False
        allowed = required.keys() | optional.keys()
        if not required.keys() <= data.keys() <= allowed:
            return False
        expected = {**optional, **required}
        return all(
            type(value) is type(expected[key]) and value == expected[key]
            for key, value in data.items()
        )

    endpoint = str(config["endpoint"])
    endpoint_query = parse_qsl(urlparse(endpoint).query, keep_blank_values=True)
    approved_query = scope.get("endpoint_query")
    required_query = scope.get("required_query")
    return (
        isinstance(approved_query, dict)
        and sorted(endpoint_query) == sorted(approved_query.items())
        and bool(required_query) and matches(query, required_query, scope.get("optional_query", {}))
        and matches({k: v for k, v in params.items() if k != query_field},
                    scope.get("required_params", {}), scope.get("optional_params", {}))
        and not _has_plan_filter(endpoint)
    )


class PlaywrightShenbingCollector(BaseShenbingCollector):
    """Real Shenbing intranet collector powered by mcp>=2.0.0 + `@playwright/mcp@0.0.87`."""

    mode: SyncMode = "playwright_mcp"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        bridge: PlaywrightMcpBridge | None = None,
        selector_config: dict[str, Any] | None = None,
        activity_watermarks: dict[str, ActivityWatermark] | None = None,
        include_completed: bool | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.bridge = bridge or PlaywrightMcpBridge(self.settings)
        self._selector_config = selector_config
        self._activity_watermarks = activity_watermarks or {}
        self._include_completed = include_completed

    def _get_config(self) -> dict[str, Any]:
        if self._selector_config is not None:
            return self._selector_config
        return load_selector_config(self.settings.resolved_selectors_path)

    def _resolve_list_url(self, target_cfg: dict[str, Any]) -> str:
        # Prefer explicit .env SHENBING_LIST_URL over example template placeholder
        env_url = self.settings.shenbing_list_url.strip()
        cfg_url = str(target_cfg.get("list_url") or "").strip()
        if env_url and "internal.example.com" not in env_url:
            return env_url
        return cfg_url or env_url

    def _check_auth_and_origin(
        self, page_state: dict[str, str], auth_cfg: dict[str, Any]
    ) -> AuthRequiredError | None:
        current_url = page_state.get("url", "")
        safe_url = sanitize_url(current_url)
        is_sso, reason = is_sso_redirect(
            current_url,
            page_state.get("bodyText", ""),
            auth_cfg,
        )
        if is_sso:
            return AuthRequiredError(
                f"内网 SSO 登录态已失效（{reason}），"
                "请在日常 Chrome 重新登录神兵，或运行 `deveff.bat browser-login` 校验后重试。",
                current_url=safe_url,
            )
        if not is_origin_allowed(current_url, self.settings.allowed_origins_list):
            return AuthRequiredError(
                f"页面跳转至非白名单域名（{safe_url}），采集器已中止同步。"
                "请核对 SSO 登录态与 MCP_ALLOWED_ORIGINS。",
                current_url=safe_url,
            )
        return None

    def _check_collection_page(
        self, state: dict[str, str], auth_cfg: dict[str, Any], tab: CollectionTab | None,
    ) -> AuthRequiredError | CollectorToolError | None:
        auth_error = self._check_auth_and_origin(state, auth_cfg)
        if auth_error is not None:
            return auth_error
        if tab is not None and not tab.matches_navigation(state["url"]):
            return CollectorToolError("browser_tabs", "采集标签已跳转或替换，无法确认本次导航。")
        return None

    async def _get_activities(
        self, client: Any, items: list[ScrapedRequirement], page_url: str,
        cfg: dict[str, Any], stage_mapping: dict[str, str | None],
    ) -> None:
        pending = []
        for item in items:
            prior = self._activity_watermarks.get(item.external_id)
            if item.stage_raw and (prior is None or not prior.covers(item)):
                pending.append((prior.retry_order(item) if prior else "", item))
        # Unattempted rows lead, then the oldest failed attempts. A permanently failing
        # row must not prevent later rows from ever reaching the per-sync budget.
        pending.sort(key=lambda entry: entry[0])
        max_items = int(cfg.get("activity_max_items_per_sync", cfg.get("max_items", 20)))
        limit = max(0, min(100, max_items))
        for _, item in pending[:limit]:
            try:
                item.activity_logs, item.activity_sync_error = await self._fetch_activity(
                    client, item, page_url, cfg, stage_mapping,
                )
                item.activity_checked = item.activity_sync_error is None
            except (CollectorToolError, OSError, TimeoutError, ValueError) as exc:
                item.activity_sync_error = sanitize_log_text(f"{type(exc).__name__}: {exc}")[:1000]

    async def _fetch_activity(
        self, client: Any, item: ScrapedRequirement, page_url: str,
        cfg: dict[str, Any], stage_mapping: dict[str, str | None],
    ) -> tuple[list[dict[str, Any]], str | None]:
        template = str(cfg["endpoint"])
        raw_id = item.source_internal_id or _get_nested_value(
            item.raw_json, str(cfg.get("id_path", "id")),
        )
        tokens = {"{external_id}": item.external_id, "{id}": raw_id, "{source_internal_id}": raw_id}
        params = _request_params(cfg)
        for token, value in tokens.items():
            if value is None and (token in template or token in params.values()):
                raise ValueError("缺少神兵内部编号，无法查询动态。")
            if value is not None:
                template = template.replace(token, quote(str(value), safe=""))
                params = {key: value if field == token else field for key, field in params.items()}

        max_pages = max(1, min(50, int(cfg.get("activity_max_pages", 5))))
        page_size = max(1, int(cfg.get("page_size", 50)))
        page_param = str(cfg.get("page_param", "page"))
        size_param = str(cfg.get("page_size_param", "limit"))
        delay = (
            float(cfg["activity_delay_ms"]) / 1000 if "activity_delay_ms" in cfg
            else float(cfg.get("delay_seconds", 0.15))
        )
        rows_seen: list[Any] = []
        fetched = 0
        events: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            page_params = {
                key: page if field == "{page}" else field for key, field in params.items()
            }
            if cfg.get("page_size") or cfg.get("page_param"):
                page_params.update({page_param: page, size_param: page_size})
            try:
                payload = await fetch_json(
                    self.bridge, client, page_url=page_url, endpoint=template,
                    config=cfg, params=page_params,
                )
            finally:
                await asyncio.sleep(max(0.0, min(2.0, delay)))
            items_path = cfg.get("items_path")
            rows = _get_nested_value(payload, items_path) if items_path else payload
            if not isinstance(rows, list):
                raise CollectorToolError("activity_fetch", "动态接口没有返回条目数组。")
            total = _get_nested_value(payload, str(cfg.get("total_path", "total")))
            fetched += len(rows)
            if not rows and type(total) is int and fetched < total:
                raise CollectorToolError("activity_fetch", "动态分页在声明总数之前返回空页。")
            trusted = rows
            if cfg.get("changes_path") or cfg.get("trusted_log_types"):
                type_path = cfg.get("log_type_field")
                entity_path = cfg.get("entity_id_field")
                allowed_types = cfg.get("trusted_log_types")
                if not type_path or not entity_path or not allowed_types or raw_id is None:
                    raise ValueError("动态缺少类型或实体归属声明。")
                trusted = [
                    row for row in rows if isinstance(row, dict)
                    and _get_nested_value(row, type_path) in allowed_types
                    and str(_get_nested_value(row, entity_path)) == str(raw_id)
                ]
            rows_seen.extend(trusted)
            events = normalize_activity_logs(rows_seen, cfg, stage_mapping)
            has_more = fetched < total if type(total) is int else len(rows) >= page_size
            if events and events[0]["raw_to_stage"] == item.stage_raw.strip():
                newest = datetime.fromisoformat(events[0]["occurred_at"])
                last_timestamp = _activity_timestamp(
                    _get_nested_value(rows[-1], cfg.get("time_path", "occurredAt"))
                    if rows else None
                )
                if not (has_more and last_timestamp == newest and page < max_pages):
                    if newest > utcnow():
                        return events, "动态时间晚于采集时刻，已保留证据并等待核对。"
                    return events, None
            if not has_more:
                if not events:
                    return [], None
                break
        return events, "分页范围内未证实当前状态的最新流转。"

    async def _collect_api(
        self, client: Any, page_url: str, cfg: dict[str, Any], activity: dict[str, Any],
        stage_mapping: dict[str, str | None], version_status_mapping: dict[str, str],
        *, include_completed: bool,
    ) -> CollectionResult | None:
        page_size = min(1000, max(1, int(cfg.get("page_size", 200))))
        params = _request_params(cfg)
        items: dict[str, ScrapedRequirement] = {}
        unmapped: dict[str, dict[str, str]] = {}
        total: int | None = None
        complete = False
        stable_total = True
        note: str | None = None
        for page in range(1, min(1000, max(1, int(cfg.get("max_pages", 50)))) + 1):
            try:
                payload = await fetch_json(
                    self.bridge, client, page_url=page_url, endpoint=str(cfg["endpoint"]),
                    config=cfg, params={
                        **params, str(cfg.get("page_param", "page")): page,
                        str(cfg.get("page_size_param", "limit")): page_size,
                    },
                )
            except (CollectorToolError, OSError, TimeoutError) as exc:
                note = f"列表请求第 {page} 页失败：{sanitize_log_text(str(exc))}"
                if page == 1:
                    return CollectionResult(
                        status="failed", capture_method="api_fetch", note=note,
                    )
                break
            rows = _get_nested_value(payload, cfg.get("items_path", "rows"))
            if not isinstance(rows, list):
                note = f"列表响应第 {page} 页格式无效。"
                if page == 1:
                    return CollectionResult(
                        status="failed", capture_method="api_fetch", note=note,
                    )
                break
            batch, unknown, declared_total = extract_items_from_xhr_payload(
                payload, {"items_path": "rows", "total_path": "total", **cfg},
                stage_mapping, version_status_mapping,
            )
            if page == 1:
                total = declared_total
            elif total != declared_total:
                stable_total = False
            duplicate = False
            for item in batch:
                prior = items.get(item.external_id)
                if prior is not None:
                    if prior.project_id and item.project_id and prior.project_id != item.project_id:
                        raise CollectorToolError(
                            "api_fetch", "同一神兵单号出现在不同项目，已中止同步。",
                        )
                    duplicate = True
                else:
                    items[item.external_id] = item
            unmapped.update((row["external_id"], row) for row in unknown)
            if duplicate or not stable_total or len(batch) != len(rows):
                if duplicate:
                    note = "分页返回重复单号，已保留首次观测，跳过缺失标记。"
                elif not stable_total:
                    note = "分页总数发生变化，已保留所见行，跳过缺失标记。"
                break
            if total is not None and len(items) >= total:
                complete = len(items) == total
                break
            if total is None and len(rows) < page_size:
                complete = True
                break
            if not rows:
                break

        if not items:
            return CollectionResult(
                status="empty" if complete else "partial", capture_method="api_fetch",
                expected_total=total, pagination_complete=complete, note=note,
            )
        if activity.get("endpoint") and activity.get("enabled", True):
            await self._get_activities(
                client, list(items.values()), page_url, activity, stage_mapping,
            )
        project = str(cfg.get("project_id") or "").strip()
        status: SyncStatus = "success" if complete and not unmapped else "partial"
        full_query = _matches_full_scope(cfg, params)
        can_mark_missing = bool(
            status == "success" and stable_total and len(items) == total
            and project and cfg.get("full_project_scope") is True and include_completed
            and full_query
            and all(item.project_id == project for item in items.values())
        )
        return CollectionResult(
            items=list(items.values()), capture_method="api_fetch",
            source_url=sanitize_url(page_url),
            status=status, expected_total=total, pagination_complete=complete,
            can_mark_missing=can_mark_missing, project_scope=project or None,
            unmapped_items=list(unmapped.values()),
            note=note or (None if complete else "分页不完整，保留已采集镜像并跳过缺失标记。"),
        )

    async def collect(self) -> CollectionResult:
        cfg = self._get_config()
        target_cfg = cfg.get("target") or {}
        auth_cfg = cfg.get("auth_detection") or {}
        extract_cfg = cfg.get("extraction") or {}
        stage_mapping: dict[str, str | None] = cfg.get("stage_mapping") or {}
        version_status_mapping: dict[str, str] = cfg.get("version_status_mapping") or {}

        list_url = self._resolve_list_url(target_cfg)
        api_config = extract_cfg.get("api_fetch") or {}
        wait_text = target_cfg.get("wait_for_text")
        wait_timeout_ms = int(target_cfg.get("wait_timeout_ms") or 15000)
        wait_seconds = min(30.0, max(1.0, wait_timeout_ms / 1000.0))
        strategies: list[str] = list(
            extract_cfg.get("strategy_order") or ["xhr", "dom_evaluate", "snapshot_fallback"]
        )

        use_api = _api_fetch_enabled(strategies, api_config)
        completed = (
            self._include_completed if self._include_completed is not None
            else use_api and api_config.get("include_completed") is True
        )
        if completed:
            completed_params = (
                api_config.get("completed_extra_params")
                or api_config.get("include_completed_params")
            )
            if not use_api or not completed_params:
                raise ValueError("同步已完成项需要启用 api_fetch 并配置实际过滤参数。")
            api_config = {
                **api_config,
                "params": _with_completed_filters(_request_params(api_config), completed_params),
            }
            strategies = ["api_fetch"]
        elif self._include_completed is False:
            incomplete_params = api_config.get("incomplete_extra_params")
            if not use_api or not incomplete_params:
                raise ValueError("仅未完成项需要启用 api_fetch 并配置实际过滤参数。")
            api_config = {
                **api_config,
                "params": _with_completed_filters(_request_params(api_config), incomplete_params),
            }
            strategies = ["api_fetch"]
        entry_url = str(target_cfg.get("entry_url") or list_url) if use_api else list_url
        if not is_origin_allowed(entry_url, self.settings.allowed_origins_list):
            raise AuthRequiredError("采集入口已超出 MCP_ALLOWED_ORIGINS。")
        # Capture AuthRequiredError inside session and raise AFTER clean session exit to avoid
        # AnyIO TaskGroup wrapping it in an ExceptionGroup (mcp==2.3.0 P0-03 fix).
        auth_error: AuthRequiredError | CollectorToolError | None = None
        collection_result: CollectionResult | None = None

        async with (
            self.bridge.session(preserve_existing_tabs=use_api) as client,
            self.bridge.collection_tab(client, entry_url if use_api else None) as tab,
        ):
            await self.bridge.verify_required_tools(client)
            if tab is None:
                await self.bridge.navigate(client, entry_url)

            # Immediate SSO & origin check right after navigation
            initial_state = await self.bridge.get_page_state(client)
            auth_error = self._check_collection_page(initial_state, auth_cfg, tab)
            if auth_error is None:
                if wait_text:
                    with contextlib.suppress(CollectorToolError):
                        await self.bridge.wait_for(
                            client, text=str(wait_text), time_seconds=wait_seconds
                        )
                page_state = await self.bridge.get_page_state(client)
                auth_error = self._check_collection_page(page_state, auth_cfg, tab)

            if auth_error is None:
                safe_page_url = sanitize_url(page_state.get("url") or list_url)
                for strategy in strategies:
                    if strategy == "api_fetch":
                        if not use_api:
                            continue
                        try:
                            collection_result = await self._collect_api(
                                client, safe_page_url, api_config,
                                extract_cfg.get("activity_fetch") or {},
                                stage_mapping, version_status_mapping,
                                include_completed=bool(completed),
                            )
                        except AuthRequiredError as exc:
                            auth_error = exc
                            break
                        if collection_result is not None:
                            break
                        if not completed and entry_url != list_url:
                            if not is_origin_allowed(list_url, self.settings.allowed_origins_list):
                                auth_error = AuthRequiredError("列表页已超出 MCP_ALLOWED_ORIGINS。")
                                break
                            if tab is not None:
                                tab.requested_url = list_url
                            await self.bridge.navigate(client, list_url)
                            page_state = await self.bridge.get_page_state(client)
                            auth_error = self._check_collection_page(page_state, auth_cfg, tab)
                            if auth_error is not None:
                                break
                            safe_page_url = sanitize_url(page_state.get("url") or list_url)

                    elif strategy == "xhr":
                        xhr_cfg = extract_cfg.get("xhr") or {}
                        patterns = [str(p) for p in (xhr_cfg.get("url_patterns") or [])]
                        if not patterns:
                            continue
                        try:
                            net_out = await self.bridge.list_network_requests(client)
                        except CollectorToolError:
                            # Controlled degradation to next strategy
                            continue

                        req_indices = _match_network_entries(
                            net_out.text, net_out.structured_content, patterns
                        )
                        dedup_items: dict[str, ScrapedRequirement] = {}
                        all_unmapped: list[dict[str, str]] = []
                        expected_total: int | None = None
                        sanitized_payloads: list[Any] = []
                        duplicate = False

                        for req_idx in req_indices:
                            try:
                                req_detail = await self.bridge.get_network_request(
                                    client, req_idx, part="response-body"
                                )
                            except CollectorToolError:
                                continue
                            payload = (
                                req_detail.structured_content
                                if req_detail.structured_content is not None
                                else _parse_json_from_text(req_detail.text)
                            )
                            if payload is None:
                                continue
                            items, unmapped, batch_total = extract_items_from_xhr_payload(
                                payload, xhr_cfg, stage_mapping, version_status_mapping
                            )
                            if batch_total is not None:
                                expected_total = max(expected_total or 0, batch_total)
                            all_unmapped.extend(unmapped)
                            for it in items:
                                prior = dedup_items.get(it.external_id)
                                if prior is not None:
                                    if (prior.project_id and it.project_id
                                        and prior.project_id != it.project_id):
                                        raise CollectorToolError(
                                            "xhr", "同一神兵单号出现在不同项目，已中止同步。",
                                        )
                                    duplicate = True
                                else:
                                    dedup_items[it.external_id] = it
                            if items or unmapped:
                                sanitized_payloads.append(
                                    sanitize_payload(payload, preserve_text=True),
                                )

                        if dedup_items:
                            items_list = list(dedup_items.values())
                            incomplete = duplicate or bool(all_unmapped) or (
                                expected_total is not None and len(items_list) < expected_total
                            )
                            status_val: SyncStatus = "partial" if incomplete else "success"
                            fetched_n = len(items_list)
                            partial_msg: str | None = None
                            if duplicate:
                                partial_msg = "XHR 返回重复神兵单号，已保留首次观测。"
                            elif all_unmapped:
                                partial_msg = f"存在 {len(all_unmapped)} 条未映射状态"
                            elif expected_total is not None and fetched_n < expected_total:
                                partial_msg = (
                                    f"页面声明总数 {expected_total}，本次仅抓取 {fetched_n} 条"
                                    "（疑似分页未拉全）"
                                )
                            collection_result = CollectionResult(
                                items=items_list,
                                capture_method="xhr",
                                source_url=safe_page_url,
                                status=status_val,
                                raw_payload_json=sanitized_payloads
                                if self.settings.mcp_save_raw_snapshot
                                else None,
                                unmapped_items=all_unmapped,
                                expected_total=expected_total,
                                note=partial_msg,
                            )
                            break

                    elif strategy == "dom_evaluate":
                        dom_cfg = extract_cfg.get("dom_evaluate") or {}
                        js = _build_dom_extract_js(dom_cfg)
                        try:
                            rows = await self.bridge.evaluate_readonly(client, js)
                        except CollectorToolError:
                            continue
                        if isinstance(rows, list):
                            items, unmapped = extract_items_from_dom_rows(
                                [r for r in rows if isinstance(r, dict)],
                                stage_mapping,
                                version_status_mapping,
                            )
                            if items:
                                status_val = "partial" if unmapped else "success"
                                collection_result = CollectionResult(
                                    items=items,
                                    capture_method="dom_evaluate",
                                    source_url=safe_page_url,
                                    status=status_val,
                                    raw_payload_json=sanitize_payload(rows, preserve_text=True)
                                    if self.settings.mcp_save_raw_snapshot
                                    else None,
                                    unmapped_items=unmapped,
                                    note=f"存在 {len(unmapped)} 条未映射状态" if unmapped else None,
                                )
                                break

                    elif strategy == "snapshot_fallback":
                        page_state = await self.bridge.get_page_state(client)
                        auth_error = self._check_auth_and_origin(page_state, auth_cfg)
                        if auth_error is not None:
                            break
                        snap_cfg = extract_cfg.get("snapshot_fallback") or {}
                        save_snapshot = self.settings.mcp_save_raw_snapshot and bool(
                            snap_cfg.get("save_raw_snapshot", False)
                        )
                        safe_snap_text = None
                        raw_payload = None
                        if save_snapshot:
                            snap_out = await self.bridge.snapshot(client)
                            safe_snap_text = sanitize_log_text(snap_out.text)
                            raw_payload = sanitize_payload(snap_out.structured_content)
                            export_rel = str(snap_cfg.get("export_dir") or "data/snapshots")
                            export_dir = (REPO_ROOT / export_rel).resolve()
                            export_dir.mkdir(parents=True, exist_ok=True)
                            stamp = utcnow().strftime("%Y%m%d_%H%M%S")
                            (export_dir / f"fallback_snapshot_{stamp}.txt").write_text(
                                safe_snap_text, encoding="utf-8"
                            )
                        collection_result = CollectionResult(
                            capture_method="snapshot_fallback",
                            source_url=sanitize_url(page_state["url"]),
                            status="empty",
                            raw_payload_json=raw_payload,
                            raw_text=safe_snap_text[:40000] if safe_snap_text else None,
                            note="未提取到有效需求，请检查登录态或页面筛选条件。",
                        )
                        break

        if auth_error is not None:
            raise auth_error

        if collection_result is not None:
            return collection_result

        if completed:
            return CollectionResult(
                capture_method="api_fetch", source_url=sanitize_url(entry_url),
                status="empty", note="含已完成项的分页请求未返回可用需求。",
            )

        return CollectionResult(
            items=[],
            capture_method="snapshot_fallback",
            source_url=sanitize_url(list_url),
            status="empty",
            note=(
                "未提取到有效需求，请检查登录态或页面筛选条件，"
                "或运行 inspect-snapshot。"
            ),
        )

    async def inspect_snapshot(self, url: str | None = None) -> dict[str, Any]:
        """Capture sanitized XHR request list + accessibility snapshot into data/snapshots/."""
        cfg = self._get_config()
        target_cfg = cfg.get("target") or {}
        auth_cfg = cfg.get("auth_detection") or {}
        target_url = (url or self._resolve_list_url(target_cfg)).strip()
        if not is_origin_allowed(target_url, self.settings.allowed_origins_list):
            raise AuthRequiredError("诊断入口已超出 MCP_ALLOWED_ORIGINS。")

        auth_error: AuthRequiredError | None = None
        page_state: dict[str, str] = {}
        net_text = ""
        snap_text = ""

        async with self.bridge.session() as client:
            await self.bridge.verify_required_tools(client)
            await self.bridge.navigate(client, target_url)
            with contextlib.suppress(CollectorToolError):
                await self.bridge.wait_for(client, time_seconds=3.0)
            page_state = await self.bridge.get_page_state(client)
            auth_error = self._check_auth_and_origin(page_state, auth_cfg)
            if auth_error is None:
                net_out = await self.bridge.list_network_requests(client)
                snap_out = await self.bridge.snapshot(client)
                net_text = sanitize_log_text(net_out.text)
                snap_text = sanitize_log_text(snap_out.text)

        if auth_error is not None:
            raise auth_error

        export_dir = (REPO_ROOT / "data" / "snapshots").resolve()
        export_dir.mkdir(parents=True, exist_ok=True)
        stamp = utcnow().strftime("%Y%m%d_%H%M%S")

        xhr_path = export_dir / f"inspect_xhr_{stamp}.txt"
        snap_path = export_dir / f"inspect_a11y_{stamp}.md"
        meta_path = export_dir / f"inspect_meta_{stamp}.json"

        xhr_path.write_text(net_text, encoding="utf-8")
        snap_path.write_text(snap_text, encoding="utf-8")
        meta = {
            "target_url": sanitize_url(target_url),
            "final_url": sanitize_url(page_state.get("url", "")),
            "page_title": sanitize_log_text(page_state.get("title", "")),
            "xhr_file": str(xhr_path),
            "snapshot_file": str(snap_path),
            "captured_at": utcnow().isoformat(),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return meta
