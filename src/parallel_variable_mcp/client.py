"""Zero-dependency HTTP client for Parallel Variable Public Open Platform API v1."""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

DEFAULT_BASE_URL = "https://api.parallelvariable.com"
CONSOLE_URL = "https://parallelvariable.com/console"
API_PREFIX = "/api/open-platform/v1"

logger = logging.getLogger("parallel_variable_mcp")

TransportFn = Callable[[str, str, dict[str, str], bytes | None, float], tuple[int, str]]


class ParallelVariableApiError(RuntimeError):
    """Structured error returned by the Parallel Variable public API or client."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status_code": self.status_code,
            "code": self.code,
            "message": self.message,
        }
        if self.details:
            payload["details"] = self.details
        return payload


class MissingApiKeyError(ParallelVariableApiError):
    """Raised when PARALLEL_VARIABLE_API_KEY is not configured."""

    def __init__(self) -> None:
        super().__init__(
            status_code=401,
            code="API_KEY_NOT_CONFIGURED",
            message=(
                "未配置 PARALLEL_VARIABLE_API_KEY 环境变量。"
                f"请前往平行变量开放平台控制台免费领取或管理您的 API Key：{CONSOLE_URL}"
            ),
            details={"console_url": CONSOLE_URL},
        )


def _default_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body_bytes: bytes | None,
    timeout: float,
) -> tuple[int, str]:
    req = urllib.request.Request(url=url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            raw = resp.read().decode("utf-8", errors="replace")
            return int(status), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return int(exc.code), raw
    except urllib.error.URLError as exc:
        raise ParallelVariableApiError(
            status_code=503,
            code="NETWORK_ERROR",
            message=f"无法连接到平行变量开放平台服务，请检查网络或 BASE_URL 配置：{exc.reason}",
        ) from None
    except TimeoutError:
        raise ParallelVariableApiError(
            status_code=504,
            code="REQUEST_TIMEOUT",
            message="请求平行变量开放平台超时，请稍后重试。",
        ) from None


def _redact_secret(text: str, secret: str) -> str:
    if not secret or not text:
        return text
    return text.replace(secret, "[REDACTED]")


def _normalize_base_url(raw: str | None) -> str:
    base = (raw or DEFAULT_BASE_URL).strip().rstrip("/")
    if not base:
        base = DEFAULT_BASE_URL
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ParallelVariableApiError(
            status_code=400,
            code="INVALID_BASE_URL",
            message="PARALLEL_VARIABLE_BASE_URL 格式非法，必须为有效的 http(s) 地址。",
        )
    return base


class ParallelVariableClient:
    """Black-box public API v1 client. Never logs or exposes API keys."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 30.0,
        transport: TransportFn | None = None,
    ) -> None:
        self._api_key = (
            api_key if api_key is not None else os.environ.get("PARALLEL_VARIABLE_API_KEY", "")
        ).strip()
        self.base_url = _normalize_base_url(
            base_url if base_url is not None else os.environ.get("PARALLEL_VARIABLE_BASE_URL")
        )
        self.timeout = float(timeout)
        self._transport = transport or _default_transport

    def _require_api_key(self) -> str:
        if not self._api_key:
            raise MissingApiKeyError()
        return self._api_key

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api_key = self._require_api_key()
        clean_path = path if path.startswith("/") else "/" + path
        if not clean_path.startswith(API_PREFIX):
            clean_path = API_PREFIX + clean_path

        url = self.base_url + clean_path
        if query:
            filtered = {k: v for k, v in query.items() if v is not None}
            if filtered:
                url = url + "?" + urllib.parse.urlencode(filtered)

        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "parallel-variable-mcp/0.1.0",
        }
        body_bytes: bytes | None = None
        if json_body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
            body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")

        logger.debug("pv_api_request method=%s path=%s", method.upper(), clean_path)
        status_code, raw_text = self._transport(method.upper(), url, headers, body_bytes, self.timeout)
        safe_text = _redact_secret(raw_text, api_key)

        parsed: dict[str, Any] | None = None
        if safe_text:
            try:
                obj = json.loads(safe_text)
                if isinstance(obj, dict):
                    parsed = obj
            except json.JSONDecodeError:
                parsed = None

        if status_code >= 400:
            err_obj = parsed.get("error") if isinstance(parsed, dict) else None
            code = "API_ERROR"
            message = f"请求失败（HTTP {status_code}）"
            details: dict[str, Any] = {}
            if isinstance(err_obj, dict):
                code = str(err_obj.get("code") or code)
                message = _redact_secret(str(err_obj.get("message") or message), api_key)
                for k, v in err_obj.items():
                    if k not in {"code", "message"}:
                        details[k] = v
            if isinstance(parsed, dict) and isinstance(parsed.get("data"), dict):
                details["data"] = parsed["data"]

            if code in {"INSUFFICIENT_MINIMUM_START_BALANCE", "INSUFFICIENT_BALANCE"}:
                details.setdefault("console_url", CONSOLE_URL)
                message = f"{message} 请前往控制台充值：{CONSOLE_URL}"
            elif code == "POLICY_WHITELIST_REQUIRED":
                details.setdefault("console_url", CONSOLE_URL)
                message = f"{message} 如需开通政企/科研公共政策推演白名单，请联系平行变量开放平台：{CONSOLE_URL}"
            elif code == "UNAUTHENTICATED":
                details.setdefault("console_url", CONSOLE_URL)
                message = f"API Key 无效或已失效，请前往控制台检查或重新生成：{CONSOLE_URL}"

            logger.warning("pv_api_error method=%s path=%s status=%s code=%s", method.upper(), clean_path, status_code, code)
            raise ParallelVariableApiError(
                status_code=status_code,
                code=code,
                message=message,
                details=details,
            )

        if parsed is None:
            raise ParallelVariableApiError(
                status_code=502,
                code="INVALID_API_RESPONSE",
                message="开放平台返回了非预期响应格式。",
            )

        data = parsed.get("data")
        if isinstance(data, dict):
            return data
        return parsed

    # ------------------------------------------------------------------
    # Public Open Platform v1 Endpoints
    # ------------------------------------------------------------------
    def list_regions(self) -> dict[str, Any]:
        return self.request("GET", "/regions")

    def get_targeting_options(self) -> dict[str, Any]:
        return self.request("GET", "/targeting/options")

    def get_account_balance(self) -> dict[str, Any]:
        return self.request("GET", "/account/balance")

    def get_account_entitlements(self) -> dict[str, Any]:
        return self.request("GET", "/account/entitlements")

    def clarify_scenario(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/scenarios/clarify", json_body=payload)

    def estimate_population(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/populations/plan", json_body=payload)

    def create_pipeline(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/pipelines", json_body=payload)

    def confirm_population(self, pipeline_id: str) -> dict[str, Any]:
        return self.request("POST", f"/pipelines/{urllib.parse.quote(pipeline_id, safe='')}/confirm-population")

    def launch_pipeline(self, pipeline_id: str) -> dict[str, Any]:
        return self.request("POST", f"/pipelines/{urllib.parse.quote(pipeline_id, safe='')}/launch")

    def get_pipeline(self, pipeline_id: str) -> dict[str, Any]:
        return self.request("GET", f"/pipelines/{urllib.parse.quote(pipeline_id, safe='')}")

    def get_pipeline_observations(
        self,
        pipeline_id: str,
        *,
        day_index: int | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        return self.request(
            "GET",
            f"/pipelines/{urllib.parse.quote(pipeline_id, safe='')}/observations",
            query={"day_index": day_index, "limit": limit, "offset": offset},
        )
