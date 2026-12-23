from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from app.core.config import BACKEND_DIR
from app.shenbing.parser import (
    _api_fetch_enabled,
    extract_items_from_xhr_payload,
    normalize_activity_logs,
)
from app.shenbing.records import ScrapedRequirement

FIXTURES = BACKEND_DIR / "tests/fixtures"


@pytest.fixture()
def config() -> dict[str, Any]:
    filters = {"rules": [], "with_closed": False, "shared": True, "published": True}
    return {
        "extraction": {
            "api_fetch": {
                "endpoint": "/api/demo/items", "method": "POST", "content_type": "form",
                "project_id": "9901", "full_project_scope": True,
                "page_size": 300, "page_param": "batch", "page_size_param": "capacity",
                "items_path": "entries", "total_path": "count", "external_id_prefix": "#",
                "params": {"filters": filters, "record_kind": "task", "order": "newest"},
                "completed_stage_labels": ["完成"],
                "stage_id_mapping": {"700": "completed"},
                "custom_fields": {"collection": "attributes", "label": "label", "value": "data"},
                "owner_primary_path": "custom_value:engineers",
                "completed_flags": ["in_archive", "discarded", "declined"],
                "field_mapping": {
                    "external_id": "number", "source_internal_id": "key", "title": "caption",
                    "stage_raw": ["phase_name", "phase.label"], "stage_id": "phase.key",
                    "project_id": "scope.key", "version_code": "edition.label",
                    "owner_account": ["custom_value:engineers.login", "handler.login"],
                    "owner_name": ["custom_value:engineers.display", "handler.display"],
                    "planned_start_date": "starts", "planned_test_date": "custom_value:checks",
                    "due_date": "due", "source_done_at": "finished", "source_updated_at": "touched",
                },
            },
            "activity_fetch": {
                "endpoint": "/api/demo/history", "method": "POST", "content_type": "form",
                "items_path": "entries", "total_path": "count",
                "time_path": "event_time", "changes_path": "message",
                "status_change_regex": r"route\[(?P<old>[^\]]+)\]=>\[(?P<new>[^\]]+)\]",
                "status_change_hint": r"route\[", "duration_regex": r"hold\[([^\]]+)\]",
                "log_type_field": "kind", "entity_id_field": "subject",
                "trusted_log_types": ["transition", "detail"],
                "page_size": 50, "page_param": "batch", "page_size_param": "capacity",
                "params": {"record": "{source_internal_id}", "category": "task"},
            },
        },
        "stage_mapping": {
            "新建": "new", "技术方案评审中": "tech_review", "研发中": "development",
            "开发自测中": "development", "交叉测试中": "development", "代码评审中": "development",
            "代码评审修改中": "development", "UAT测试中": "uat_test",
            "UAT验收中": "uat_acceptance", "完成": "completed",
            "生产部署中": "completed", "生产验收中": "completed", "待上线": None,
        },
    }

@pytest.fixture()
def sample_row() -> dict[str, Any]:
    return json.loads((FIXTURES / "sample_tracker_row.json").read_text(encoding="utf-8"))

def parse(row: dict[str, Any], config: dict[str, Any]) -> ScrapedRequirement:
    items, _, total = extract_items_from_xhr_payload(
        {"count": 1, "entries": [row]},
        config["extraction"]["api_fetch"], config["stage_mapping"], {},
    )
    assert total == 1
    item, = items
    return item

def test_parse_observed_row_with_custom_fields(config: dict[str, Any], sample_row: dict) -> None:
    row = parse(sample_row, config)
    assert (row.external_id, row.source_internal_id, row.project_id) == ("#9001", "90001", "9901")
    assert row.title == sample_row["caption"] and row.raw_json == sample_row
    assert row.version_code == "DEMO-SYS1.48.0"
    assert (row.owner_account, row.owner_name) == ("sample-dev-01", "示例研发")
    assert row.planned_start_date == row.planned_test_date == date(2024, 2, 1)
    assert row.due_date == date(2024, 2, 9)
    assert row.source_done_at.isoformat() == "2024-02-03T01:07:05+00:00"
    assert (row.owner_source, row.developer_count) == ("custom_developer", 1)
    assert row.stage == "completed" and row.is_completed_or_archived
    developer = next(value for value in sample_row["attributes"] if value["label"] == "engineers")
    developer["data"] = developer["data"][0]
    assert parse(sample_row, config).owner_name == "示例研发"
    developer["data"] = [{"login": "sample-dev-01"}]
    assert parse(sample_row, config).owner_name is None
    developer["data"] = []
    sample_row["number"] = "#9001"
    fallback = parse(sample_row, config)
    assert fallback.external_id == "#9001"
    assert (fallback.owner_account, fallback.owner_name) == ("sample-oncall", "示例处理人")
    assert (fallback.owner_source, fallback.developer_count) == ("current_owner_fallback", 0)

@pytest.mark.parametrize(("label", "stage"), [
    ("新建", "new"), ("技术方案评审中", "tech_review"), ("研发中", "development"),
    ("开发自测中", "development"), ("交叉测试中", "development"), ("代码评审中", "development"),
    ("代码评审修改中", "development"), ("UAT测试中", "uat_test"), ("完成", "completed"),
    ("生产部署中", "completed"), ("生产验收中", "completed"), ("UAT验收中", "uat_acceptance"),
    ("待上线", None), ("未知状态", None),
    ("未完成", None), ("完成待验收", None),
])
def test_tracker_stage_mapping(
    config: dict[str, Any], sample_row: dict, label: str, stage: str | None,
) -> None:
    sample_row.update(phase_name="", phase={"key": 42, "label": label}, finished=None)
    item = parse(sample_row, config)
    assert item.stage_raw == label and item.stage == stage
    assert item.is_completed_or_archived == (stage == "completed")
    sample_row["phase"]["key"] = 700
    assert parse(sample_row, config).stage == ("completed" if stage == "completed" else None)

@pytest.mark.parametrize("completion_field", ["finished", "in_archive", "discarded", "declined"])
def test_completed_archive_flags(
    config: dict[str, Any], sample_row: dict, completion_field: str,
) -> None:
    sample_row.update(phase_name="研发中", phase={}, finished=None)
    sample_row[completion_field] = "2024-02-03 09:07:05" if completion_field == "finished" else True
    assert parse(sample_row, config).is_completed_or_archived

def activity_log(when: str, change: str, kind: str = "detail") -> dict[str, str]:
    return {"event_time": when, "message": change, "kind": kind}

def test_captured_activity_text_dedup_and_seconds(config: dict[str, Any]) -> None:
    activity = config["extraction"]["activity_fetch"]
    logs = json.loads((FIXTURES / "sample_tracker_changelog.json").read_text(encoding="utf-8"))
    events = normalize_activity_logs(logs, activity, config["stage_mapping"])
    assert len(events) == 1 and events[0]["duration"] == "3.0d"
    assert events[0]["occurred_at"] == "2024-02-03T01:07:05+00:00"
    assert events[0]["raw"]["key"] == 1002
    events = normalize_activity_logs([
        activity_log("2024-02-05 10:16:02", "route[技术方案评审中]=>[研发中]"),
        activity_log("2024-02-05 10:16:06", "route[研发中]=>[UAT测试中]"),
    ], activity, config["stage_mapping"])
    assert [event["occurred_at"] for event in events] == [
        "2024-02-05T02:16:06+00:00", "2024-02-05T02:16:02+00:00",
    ]
    assert [event["to_stage"] for event in events] == ["uat_test", "development"]


@pytest.mark.parametrize(("strategies", "options", "enabled"), [
    (["api_fetch"], {"endpoint": " /sample "}, True),
    (["api_fetch"], {"endpoint": "/sample", "enabled": True}, True),
    (["api_fetch"], {"endpoint": "/sample", "enabled": False}, False),
    (["api_fetch"], {"endpoint": " "}, False),
    ([], {"endpoint": "/sample"}, False),
])
def test_api_fetch_enabled_default(
    strategies: list[str], options: dict[str, Any], enabled: bool,
) -> None:
    assert _api_fetch_enabled(strategies, options) is enabled
