from __future__ import annotations

import json
from copy import deepcopy
from datetime import date
from subprocess import run
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector import playwright_collector, sync_runner
from app.collector.base import CollectionResult, CollectorToolError, ScrapedRequirement
from app.collector.playwright_collector import (
    PlaywrightShenbingCollector,
    _with_completed_filters,
    extract_items_from_xhr_payload,
    normalize_activity_logs,
)
from app.core.config import BACKEND_DIR
from app.models import ShenbingMirrorItem

ORIGIN = "https://tracker.example.test"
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
                "full_sync_scope": {
                    "query_field": "filters", "endpoint_query": {},
                    "required_query": {**filters, "with_closed": True},
                    "required_params": {"record_kind": "task", "order": "newest"},
                },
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


async def test_real_form_contract_runs_in_page_js(
    config: dict[str, Any], sample_row: dict,
) -> None:
    api = deepcopy(config["extraction"]["api_fetch"])
    condition = [{"label": "plan", "ops": "IN", "data": [91002]}]
    original = {**api["params"]["filters"], "rules": condition}
    api["params"] = _with_completed_filters(
        {**api["params"], "filters": json.dumps(original)}, {"filters": '{"with_closed":true}'},
    )
    expected_query = {**original, "with_closed": True}
    assert api["params"]["filters"] == expected_query

    captured = []
    class ReplayBridge:
        async def evaluate_readonly(self, _client: Any, js: str) -> dict[str, Any]:
            setup = '''
global.window = {location: new URL("https://tracker.example.test/")};
global.fetch = async (url, options) => {
  console.log(JSON.stringify({url: url.href, method: options.method,
    credentials: options.credentials, contentType: options.headers["Content-Type"],
    data: Object.fromEntries(new URLSearchParams(options.body))}));
  const start = options.body.get("batch") === "1" ? 9001 : 9301;
  const count = start === 9001 ? 300 : 83;
  const sample = SAMPLE;
  const rows = Array.from({length: count}, (_, i) => ({
    ...sample, number: start + i, key: sample.key + start + i - 9001
  }));
  return Response.json({entries: rows, count: 383});
};
'''.replace("SAMPLE", json.dumps(sample_row))
            program = setup + f"({js})().then(value => console.log(JSON.stringify(value)))"
            output = run(["node", "-e", program], check=True, capture_output=True, text=True)
            request, result = map(json.loads, output.stdout.splitlines())
            captured.append(request)
            return result

    collector = PlaywrightShenbingCollector(bridge=ReplayBridge())
    result = await collector._collect_api(
        None, ORIGIN, api, {}, config["stage_mapping"], {}, include_completed=True,
    )
    assert result is not None and result.pagination_complete and not result.can_mark_missing
    assert len(result.items) == 383 and result.items[0].external_id == "#9001"
    for page, req in enumerate(captured, start=1):
        assert req["url"] == f"{ORIGIN}/api/demo/items"
        assert (req["method"], req["credentials"]) == ("POST", "include")
        assert req["contentType"] == "application/x-www-form-urlencoded; charset=UTF-8"
        assert req["data"] == {
            "filters": req["data"]["filters"], "capacity": "300", "batch": str(page),
            "record_kind": "task", "order": "newest",
        }
        assert json.loads(req["data"]["filters"]) == expected_query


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


async def test_activity_paginated_form_finds_transition_on_page_two(
    config: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests = []
    async def fetch(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        params = kwargs["params"]
        requests.append(params)
        assert kwargs["endpoint"] == "/api/demo/history"
        assert kwargs["config"]["method"] == "POST"
        assert kwargs["config"]["content_type"] == "form"
        assert params == {
            "category": "task", "record": "fixture-internal-id",
            "batch": len(requests), "capacity": 50,
        }
        rows = [{"message": "备注被修改"}] * (50 if len(requests) == 1 else 8)
        if len(requests) == 2:
            rows[0] = {"subject": "fixture-internal-id", **activity_log(
                "2024-02-04 09:30:11",
                'route[研发中]=>[UAT测试中] hold[4.7d]',
            )}
        return {"count": 58, "entries": rows}

    monkeypatch.setattr(playwright_collector, "fetch_json", fetch)
    item = ScrapedRequirement(
        "#9004", "示例用户故事", "uat_test",
        stage_raw="UAT测试中", source_internal_id="fixture-internal-id",
    )
    activity = {**config["extraction"]["activity_fetch"], "activity_delay_ms": 0}
    collector = PlaywrightShenbingCollector()
    await collector._get_activities(None, [item], ORIGIN, activity, config["stage_mapping"])
    assert len(requests) == 2 and item.activity_sync_error is None
    assert item.activity_logs and item.activity_logs[0]["duration"] == "4.7d"
    assert item.activity_logs[0]["occurred_at"] == "2024-02-04T01:30:11+00:00"


async def test_activity_watermark_catches_up_and_throttles_failure(
    config: dict[str, Any], db_session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    delays: list[float] = []
    fail_first = True
    stage = "UAT测试中"
    api = config["extraction"]["api_fetch"]
    activity = config["extraction"]["activity_fetch"]

    async def fetch(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        if kwargs["endpoint"] == api["endpoint"]:
            return {"count": 22, "entries": [
                {"number": n, "key": n + 100, "caption": f"样本 {n}", "phase_name": stage,
                 "scope": {"key": 9901}}
                for n in range(1, 23)
            ]}
        item_id = kwargs["params"]["record"]
        calls.append(item_id)
        if fail_first and item_id == "101":
            raise CollectorToolError("api_fetch", "transient token=fixture-secret")
        return {"count": 1, "entries": [{"subject": item_id, **activity_log(
            "2024-02-02 10:00:01", 'route[研发中]=>[UAT测试中]',
        )}]}

    async def sleep(seconds: float) -> None:
        delays.append(seconds)

    class ReplayCollector(PlaywrightShenbingCollector):
        async def collect(self) -> CollectionResult:
            result = await self._collect_api(
                None, ORIGIN, api, activity, config["stage_mapping"], {}, include_completed=True,
            )
            assert result is not None
            return result

    monkeypatch.setattr(playwright_collector, "fetch_json", fetch)
    monkeypatch.setattr(playwright_collector.asyncio, "sleep", sleep)
    monkeypatch.setattr(sync_runner, "PlaywrightShenbingCollector", ReplayCollector)

    first_run = await sync_runner.execute_sync_run(db_session)
    assert first_run.status == "success"
    mirrors = {row.external_id: row for row in db_session.scalars(select(ShenbingMirrorItem))}
    assert calls == [str(i) for i in range(101, 121)] and delays == [0.15] * 20
    assert mirrors["#1"].activity_synced_at is None and mirrors["#1"].activity_sync_error
    assert "fixture-secret" not in mirrors["#1"].activity_sync_error
    assert mirrors["#2"].activity_synced_stage == "UAT测试中"
    assert mirrors["#2"].activity_synced_at is not None
    assert mirrors["#21"].activity_synced_at is None

    fail_first = False
    await sync_runner.execute_sync_run(db_session)
    db_session.expire_all()
    assert calls[20:] == ["121", "122", "101"]
    assert delays == [0.15] * 23
    assert all(row.activity_synced_at is not None for row in mirrors.values())
    assert all(row.activity_sync_error is None for row in mirrors.values())

    stage = "研发中"
    await sync_runner.execute_sync_run(db_session)
    db_session.expire_all()
    assert mirrors["#1"].raw_activity_json and mirrors["#1"].activity_sync_error
    assert mirrors["#1"].activity_synced_at is None
    assert mirrors["#21"].raw_activity_json is None and mirrors["#21"].activity_synced_at is None


async def test_activity_deduplicates_across_page_boundary(
    config: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    when = "2024-02-03 09:07:05"
    change = 'route[生产验收中]=>[完成]'

    async def fetch(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        if kwargs["params"]["batch"] == 1:
            rows = [activity_log(when, change, "transition")] + [
                activity_log(when, "修改备注", "transition"),
            ] * 49
        else:
            rows = [activity_log(when, change + ' hold[3.0d]')]
        return {"count": 51, "entries": [{"subject": 90001, **row} for row in rows]}

    monkeypatch.setattr(playwright_collector, "fetch_json", fetch)
    collector = PlaywrightShenbingCollector()
    item = ScrapedRequirement(
        "#9001", "样本", "completed", stage_raw="完成", source_internal_id="90001",
    )
    activity = {**config["extraction"]["activity_fetch"], "activity_delay_ms": 0}
    await collector._get_activities(None, [item], ORIGIN, activity, config["stage_mapping"])
    assert item.activity_logs and len(item.activity_logs) == 1
    assert item.activity_logs[0]["duration"] == "3.0d"


async def test_checked_without_transition_reused_until_source_message(
    config: dict[str, Any], db_session: Session, monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested_pages = []
    updated = "2024-02-04 09:30:11"
    api = config["extraction"]["api_fetch"]
    activity = {**config["extraction"]["activity_fetch"], "activity_delay_ms": 0}

    async def fetch(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        if kwargs["endpoint"] == api["endpoint"]:
            return {"count": 1, "entries": [{
                "number": 31, "key": 1031, "caption": "样本", "phase_name": "研发中",
                "scope": {"key": 9901}, "touched": updated,
            }]}
        page = kwargs["params"]["batch"]
        requested_pages.append(page)
        return {"count": 67, "entries": [
            {"subject": 1031, "kind": "transition", "message": "修改备注"},
        ] * (50 if page == 1 else 17)}

    class ReplayCollector(PlaywrightShenbingCollector):
        async def collect(self) -> CollectionResult:
            result = await self._collect_api(
                None, ORIGIN, api, activity, config["stage_mapping"], {}, include_completed=True,
            )
            assert result is not None
            return result

    monkeypatch.setattr(playwright_collector, "fetch_json", fetch)
    monkeypatch.setattr(sync_runner, "PlaywrightShenbingCollector", ReplayCollector)
    for _ in range(3):
        assert (await sync_runner.execute_sync_run(db_session)).status == "success"
    assert requested_pages == [1, 2]
    mirror = db_session.scalar(select(ShenbingMirrorItem))
    assert mirror.activity_checked_at and mirror.activity_checked_stage == "研发中"
    assert mirror.activity_synced_stage is None and mirror.activity_sync_error is None
    updated = "2024-02-04 10:30:11"
    await sync_runner.execute_sync_run(db_session)
    assert requested_pages == [1, 2, 1, 2]


@pytest.mark.parametrize(
    "case", ["comment", "missing_entity", "wrong_entity", "multiple", "invalid-time", "future"],
)
async def test_activity_trust_and_future_evidence(
    config: dict[str, Any], db_session: Session, monkeypatch: pytest.MonkeyPatch, case: str,
) -> None:
    from app.services.mirror_merge_service import upsert_mirror_ledger

    change = 'route[研发中]=>[完成]'
    when = {"future": "2099-12-17 10:00:00", "invalid-time": "unknown"}.get(
        case, "2024-02-03 09:07:05",
    )
    raw = activity_log(
        when,
        change + f"，{change}" if case == "multiple" else change,
        "Comment" if case == "comment" else "detail",
    )
    if case != "missing_entity":
        raw["subject"] = "1" if case == "wrong_entity" else "90001"

    async def fetch(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"count": 1, "entries": [raw]}

    monkeypatch.setattr(playwright_collector, "fetch_json", fetch)
    collector = PlaywrightShenbingCollector()
    item = ScrapedRequirement(
        "#33", "样本", "completed", stage_raw="完成", source_internal_id="90001",
    )
    activity = {**config["extraction"]["activity_fetch"], "activity_delay_ms": 0}
    await collector._get_activities(None, [item], ORIGIN, activity, config["stage_mapping"])
    upsert_mirror_ledger(
        db_session, [item], sync_run_id=None, synced_at=playwright_collector.utcnow(),
    )
    mirror = db_session.scalar(select(ShenbingMirrorItem))
    assert mirror.activity_synced_at is None
    if case == "future":
        assert mirror.raw_activity_json[0]["occurred_at"] == "2099-12-17T02:00:00+00:00"
        assert "晚于" in mirror.activity_sync_error
    elif case == "multiple":
        assert "多个状态" in mirror.activity_sync_error and mirror.activity_checked_stage is None
    elif case == "invalid-time":
        assert "时间无效" in mirror.activity_sync_error and mirror.activity_checked_stage is None
    else:
        assert mirror.raw_activity_json == [] and mirror.activity_checked_stage == "完成"


@pytest.mark.parametrize("status", [400, 500, 401, 403, 200])
@pytest.mark.parametrize("media_type", ["text/html", "application/json"])
async def test_http_status_takes_precedence_over_html_sniffing(
    status: int, media_type: str, config: dict[str, Any],
) -> None:
    from app.collector.base import AuthRequiredError

    class ReplayBridge:
        async def evaluate_readonly(self, _client: Any, js: str) -> dict[str, Any]:
            body = "<html>login</html>" if media_type == "text/html" else '{"entries":[],"count":0}'
            setup = (
                f"global.window = {{location:new URL({json.dumps(ORIGIN)})}};\n"
                f"global.fetch = async () => new Response({json.dumps(body)}, {{"
                f"status:{status}, headers:{{'Content-Type':{json.dumps(media_type)}}}}});\n"
            )
            program = setup + f"({js})().then(value => console.log(JSON.stringify(value)))"
            output = run(["node", "-e", program], check=True, capture_output=True, text=True)
            return json.loads(output.stdout)

    collector = PlaywrightShenbingCollector(bridge=ReplayBridge())
    api = config["extraction"]["api_fetch"]
    if status in (401, 403) or (status == 200 and media_type == "text/html"):
        with pytest.raises(AuthRequiredError):
            await collector._collect_api(None, ORIGIN, api, {}, {}, {}, include_completed=False)
    else:
        result = await collector._collect_api(
            None, ORIGIN, api, {}, {}, {}, include_completed=False,
        )
        assert result is not None
        assert result.status == ("empty" if status == 200 else "failed")
        if status != 200:
            assert f"HTTP {status}" in result.note
