from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from app.collector.base import AuthRequiredError, CollectorToolError
from app.collector.mcp_client import PlaywrightMcpBridge
from app.core.redaction import SENSITIVE_KEY_NAMES

_ALLOWED_HEADERS = {"accept", "x-requested-with"}

_FETCH = """
async () => {
  const cfg = CONFIG;
  const url = new URL(cfg.endpoint, window.location.href);
  if (url.origin !== window.location.origin || url.origin !== cfg.origin ||
      url.username || url.password || !["https:", "http:"].includes(url.protocol))
    return {blocked: true};

  const options = {
    method: cfg.method, credentials: "include", redirect: "manual",
    headers: cfg.headers, signal: AbortSignal.timeout(20000)
  };
  const encode = value => typeof value === "object" ? JSON.stringify(value) : String(value);
  const params = new URLSearchParams(Object.entries(cfg.params).map(([k, v]) => [k, encode(v)]));
  if (cfg.method === "GET") {
    for (const [key, value] of params) url.searchParams.set(key, value);
  } else if (cfg.contentType === "json") {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(cfg.params);
  } else {
    options.headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8";
    options.body = params;
  }
  const response = await fetch(url, options);
  const type = response.headers.get("content-type") || "";
  if (response.type === "opaqueredirect" || [401, 403].includes(response.status))
    return {authRequired: true};
  if (!response.ok) return {status: response.status};
  if (type.toLowerCase().includes("text/html")) return {authRequired: true};
  const body = await response.text();
  if (body.trimStart().startsWith("<")) return {authRequired: true};
  try {
    return {status: response.status, payload: JSON.parse(body)};
  } catch {
    return {status: response.status, invalidJson: true};
  }
}
"""


def _check_params(params: Any) -> None:
    if isinstance(params, dict):
        for key, value in params.items():
            if str(key).lower() in SENSITIVE_KEY_NAMES:
                raise ValueError("api_fetch 只允许业务过滤参数。")
            _check_params(value)
    elif isinstance(params, list):
        for value in params:
            _check_params(value)
    elif isinstance(params, str) and params.lstrip().startswith(("{", "[")):
        try:
            decoded = json.loads(params)
        except ValueError:
            return
        _check_params(decoded)


async def fetch_json(
    bridge: PlaywrightMcpBridge,
    client: Any,
    *,
    page_url: str,
    endpoint: str,
    config: dict[str, Any],
    params: dict[str, Any],
) -> Any:
    origin = urlsplit(page_url)
    target = urlsplit(endpoint)
    method = str(config.get("method", "GET")).upper()
    content_type = config.get("content_type", "form")
    headers = config.get("headers") or {}
    if (
        origin.scheme not in ("http", "https")
        or not origin.hostname
        or origin.username
        or origin.password
        or target.username
        or target.password
        or any(c in endpoint for c in ("\\", "\r", "\n", "\t"))
        or method not in ("GET", "POST")
        or content_type not in ("form", "json")
        or not isinstance(headers, dict)
        or any(
            key.lower() not in _ALLOWED_HEADERS or not isinstance(value, str)
            for key, value in headers.items()
        )
    ):
        raise ValueError("api_fetch URL、请求方法或额外请求头无效。")
    if target.netloc and (
        target.scheme,
        target.hostname,
        target.port or (443 if target.scheme == "https" else 80),
    ) != (origin.scheme, origin.hostname, origin.port or (443 if origin.scheme == "https" else 80)):
        raise ValueError("api_fetch 只能请求当前页面同源地址。")
    query = dict(parse_qsl(target.query, keep_blank_values=True))
    if {key.lower() for key in query} & {"code", "ticket", "session", "auth"}:
        raise ValueError("api_fetch URL 不能包含认证查询参数。")
    _check_params(query)
    _check_params(params)
    # Browser URL.origin omits explicit default ports.
    host = origin.hostname
    if ":" in host:
        host = f"[{host}]"
    if origin.port not in (None, 443 if origin.scheme == "https" else 80):
        host = f"{host}:{origin.port}"
    config_js = json.dumps(
        {
            "origin": f"{origin.scheme}://{host}",
            "endpoint": endpoint,
            "method": method,
            "contentType": content_type,
            "headers": headers,
            "params": params,
        }
    )
    response = await bridge.evaluate_readonly(client, _FETCH.replace("CONFIG", config_js, 1))
    if not isinstance(response, dict):
        raise CollectorToolError("api_fetch", "分页接口返回了非结构化结果。")
    if response.get("blocked"):
        raise AuthRequiredError("页面已离开采集来源，同源请求已终止。")
    if response.get("authRequired") or response.get("status") in (401, 403):
        raise AuthRequiredError("神兵接口要求登录，请在 Chrome 恢复有效的 SSO 会话。")
    status = response.get("status")
    if type(status) is int and 100 <= status <= 599 and not 200 <= status < 300:
        raise CollectorToolError("api_fetch", f"分页接口请求失败（HTTP {status}）。")
    if "payload" not in response or response.get("invalidJson"):
        raise CollectorToolError("api_fetch", "分页接口未返回可用 JSON 数据。")
    return response["payload"]
