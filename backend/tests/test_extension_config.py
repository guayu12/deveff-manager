from pathlib import Path

import pytest
import yaml

from app.shenbing.extension_config import configure, site_configuration
from app.shenbing.push_config import PushConfigError

FIXTURE = Path(__file__).parent / "fixtures/shenbing_push.yaml"
ENTRY = "http://source.example.test/fictional/entry"


@pytest.fixture()
def local_selectors(tmp_path):
    document = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    document["extraction"]["activity_fetch"]["params"] = {"object": "{source_internal_id}"}
    path = tmp_path / "synthetic.yaml"

    def save() -> None:
        path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")

    save()
    return path, document, save


def test_machine_local_extension_uses_effective_request_only(tmp_path, local_selectors):
    selectors, document, save = local_selectors
    listing = document["extraction"]["api_fetch"]
    listing["extra_query_params"] = {"status": "unused"}
    document["target"] = {"base_url": "http://source.example.test", "entry_url": "/fictional/entry"}
    save()
    expected = {"filters": {"rules": [], "with_closed": True, "published": True}}
    generated = site_configuration(selectors, None)
    assert generated["list"]["params"] == expected
    listing["extra_query_params"] = listing.pop("params")
    listing["include_completed_params"] = listing.pop("completed_extra_params")
    listing["params"] = {}
    save()
    assert site_configuration(selectors, ENTRY) == generated
    original = selectors.read_bytes()
    install = tmp_path / "unpacked"
    configure(selectors, install)
    assert selectors.read_bytes() == original
    site_data = (install / "site.json").read_text(encoding="utf-8")
    assert "field_mapping" not in site_data and "stage_id_mapping" not in site_data
    assert not (install / selectors.name).exists()
    with pytest.raises(FileExistsError):
        configure(selectors, install)
    assert (install / "site.json").read_text(encoding="utf-8") == site_data


@pytest.mark.parametrize(
    ("block", "field", "value", "code"),
    [
        ("api_fetch", "enabled", False, "API_FETCH_DISABLED"),
        ("api_fetch", "endpoint", "/fictional?status=active", "FULL_PROJECT_SCOPE_FILTERED"),
        ("api_fetch", "params", {"wrapper": {"filters": {"rules": ["active"]}}},
         "FULL_PROJECT_SCOPE_FILTERED"),
        ("api_fetch", "endpoint", "https://another.example.test/list",
         "SOURCE_ENDPOINT_ORIGIN_MISMATCH"),
        ("activity_fetch", "params", {"object": "{external_id}"},
         "ACTIVITY_INTERNAL_ID_TEMPLATE_MISSING"),
        ("activity_fetch", "params", {"cookie": "{id}"}, "SOURCE_AUTH_FIELD_FORBIDDEN"),
    ],
)
def test_config_rejects_invalid_source_request(local_selectors, block, field, value, code):
    selectors, document, save = local_selectors
    document["extraction"][block][field] = value
    save()
    with pytest.raises(PushConfigError, match=f"^{code}$"):
        site_configuration(selectors, ENTRY)
