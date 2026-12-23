from app.core.redaction import sanitize_log_text, sanitize_payload, sanitize_url


def test_redaction_covers_bearer_cookies_json_tokens_and_url_queries() -> None:
    raw_text = (
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.supersecret.sig\n"
        "Cookie: JSESSIONID=abc123; SSO_TKT=xyz789; theme=dark\n"
        '{"access_token": "tok_live_999", "title": "正常业务标题"}\n'
        "https://tracker.example.test/req?ticket=ST-9999&id=12#frag"
    )
    redacted = sanitize_log_text(raw_text)
    assert "supersecret" not in redacted
    assert "abc123" not in redacted
    assert "xyz789" not in redacted
    assert "tok_live_999" not in redacted
    assert "ST-9999" not in redacted
    assert "正常业务标题" in redacted

    assert (
        sanitize_url("https://user:pass@tracker.example.test/api/req?ticket=secret123#hash")
        == "https://tracker.example.test/api/req"
    )

    payload = sanitize_payload(
        {
            "Authorization": "Bearer secret_hdr",
            "nested": {"cookie": "sid=123",
                       "url": "https://placeholder.example.test/x?token=abc", "ok": "v2.15"},
        }
    )
    assert payload["Authorization"] == "[REDACTED]"
    assert payload["nested"]["cookie"] == "[REDACTED]"
    assert payload["nested"]["url"] == "https://placeholder.example.test/x"
    assert payload["nested"]["ok"] == "v2.15"

def test_business_identifiers_preserved_with_nested_credentials() -> None:
    payload = {
        "code": "SB-1024", "version": {"code": "v2.15"},
        "ticket": "#9006", "session": "Workshop 4", "auth": "business flag",
        "Authorization": "Bearer demo-token", "Cookie": "sessionid=test",
        "token": "secret",
    }
    safe = sanitize_payload(payload)
    assert safe == {**payload, **dict.fromkeys(("Authorization", "Cookie", "token"), "[REDACTED]")}
    assert 'ticket=#9006' in sanitize_log_text('code=SB-1024 ticket=#9006')
