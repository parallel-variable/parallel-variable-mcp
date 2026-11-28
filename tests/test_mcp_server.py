"""Unit tests for Parallel Variable open-source MCP Server (mock HTTP, offline)."""

from __future__ import annotations

import io
import json
import logging
import sys
from pathlib import Path
from typing import Any

MCP_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = MCP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from parallel_variable_mcp.client import CONSOLE_URL, ParallelVariableClient
from parallel_variable_mcp.server import ParallelVariableMcpServer


def _make_mock_transport(routes: dict[tuple[str, str], tuple[int, dict[str, Any]]]):
    recorded: list[dict[str, Any]] = []

    def transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body_bytes: bytes | None,
        timeout: float,
    ) -> tuple[int, str]:
        path_only = url.split("://", 1)[1]
        path_part = "/" + path_only.split("/", 1)[1]
        path_no_query = path_part.split("?", 1)[0]
        body_json = json.loads(body_bytes.decode("utf-8")) if body_bytes else None
        recorded.append(
            {
                "method": method,
                "url": url,
                "path": path_no_query,
                "headers": headers,
                "body": body_json,
                "timeout": timeout,
            }
        )
        key = (method, path_no_query)
        if key not in routes:
            return 404, json.dumps({"error": {"code": "NOT_FOUND", "message": f"unexpected route {key}"}})
        status, payload = routes[key]
        return status, json.dumps(payload, ensure_ascii=False)

    return transport, recorded


def test_mcp_stdio_handshake_and_tools_list():
    server = ParallelVariableMcpServer(ParallelVariableClient(api_key="pv_sk_test_dummy_key"))
    in_buf = io.StringIO(
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            ]
        )
        + "\n"
    )
    out_buf = io.StringIO()
    rc = server.serve_stdio(stdin=in_buf, stdout=out_buf)
    assert rc == 0
    assert server.initialized is True

    lines = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    assert len(lines) == 3  # notification produces no response

    init_resp, ping_resp, list_resp = lines
    assert init_resp["id"] == 1
    assert init_resp["result"]["protocolVersion"] == "2025-03-26"
    assert init_resp["result"]["serverInfo"]["name"] == "parallel-variable-mcp"
    assert ping_resp == {"jsonrpc": "2.0", "id": 2, "result": {}}

    tools = list_resp["result"]["tools"]
    tool_names = [t["name"] for t in tools]
    assert tool_names == [
        "pv_list_regions",
        "pv_get_targeting_options",
        "pv_get_account_status",
        "pv_clarify_scenario",
        "pv_estimate_population",
        "pv_run_simulation",
        "pv_get_simulation_results",
    ]
    run_tool = next(t for t in tools if t["name"] == "pv_run_simulation")
    assert "确认" in run_tool["description"]
    assert "样本量" in run_tool["description"]
    assert "点数" in run_tool["description"]


def test_all_seven_tools_happy_path():
    routes = {
        ("GET", "/api/open-platform/v1/regions"): (
            200,
            {"status": "OK", "data": {"regions": [{"region_code": "110105", "region_name": "北京市朝阳区", "enabled": True}]}},
        ),
        ("GET", "/api/open-platform/v1/targeting/options"): (
            200,
            {"status": "OK", "data": {"gender": ["ALL", "MALE", "FEMALE"], "audience_tags": ["STUDENT", "WORKING_AGE_ADULT", "RETIRED"]}},
        ),
        ("GET", "/api/open-platform/v1/account/balance"): (
            200,
            {
                "status": "OK",
                "data": {
                    "cash_available_fen": 2500,
                    "annual_grant_remaining_fen": 10000,
                    "annual_grant_expires_at": "2027-11-28T00:00:00Z",
                    "total_spendable_fen": 12500,
                    "points_display": "125.00 点",
                    "min_start_balance_fen": 1000,
                },
            },
        ),
        ("GET", "/api/open-platform/v1/account/entitlements"): (
            200,
            {
                "status": "OK",
                "data": {
                    "plan_tier": "ENTERPRISE_PRO",
                    "max_sample_size": 5000,
                    "max_concurrent_pipelines": 3,
                    "ab_experiment_enabled": True,
                    "policy_simulation_enabled": False,
                },
            },
        ),
        ("POST", "/api/open-platform/v1/scenarios/clarify"): (
            200,
            {
                "status": "OK",
                "data": {
                    "supported": True,
                    "scenario_category": "ONLINE_TO_OFFLINE",
                    "recommended_step_unit": "DAY",
                    "recommended_step_count": 7,
                    "recommended_observation_goals": ["观察首杯转化意愿", "收集价格反馈"],
                },
            },
        ),
        ("POST", "/api/open-platform/v1/populations/plan"): (
            200,
            {
                "status": "OK",
                "data": {
                    "matched_count": 182400,
                    "can_fulfill_requested_sample": True,
                    "is_narrow": False,
                    "narrowing_warning": None,
                },
            },
        ),
        ("POST", "/api/open-platform/v1/pipelines"): (
            201,
            {
                "status": "OK",
                "data": {
                    "pipeline_id": "pl_mock_001",
                    "state": "SNAPSHOT_READY",
                    "region_code": "110105",
                    "requested_sample_size": 50,
                    "final_sample_size": 50,
                    "observation_days": 7,
                    "step_unit": "DAY",
                },
            },
        ),
        ("POST", "/api/open-platform/v1/pipelines/pl_mock_001/launch"): (
            202,
            {
                "status": "OK",
                "data": {
                    "pipeline_id": "pl_mock_001",
                    "state": "QUEUED",
                    "queue": {"queue_position": 1, "estimated_wait_seconds": 12},
                },
            },
        ),
        ("GET", "/api/open-platform/v1/pipelines/pl_mock_001"): (
            200,
            {
                "status": "OK",
                "data": {
                    "pipeline_id": "pl_mock_001",
                    "state": "COMPLETED",
                    "region_code": "110105",
                    "final_sample_size": 50,
                    "observation_days": 7,
                    "completed_days": 7,
                    "billing": {"total_charged_fen": 180},
                },
            },
        ),
        ("GET", "/api/open-platform/v1/pipelines/pl_mock_001/observations"): (
            200,
            {
                "status": "OK",
                "data": {
                    "unique_resident_summary": {
                        "sample_size": 50,
                        "unique_reached_count": 42,
                        "unique_decision_count": 21,
                        "unique_take_action_count": 12,
                    },
                    "social_summary": {
                        "stance_distribution": {"SUPPORT": 0.62, "NEUTRAL": 0.24, "OPPOSE": 0.14},
                        "public_opinion_heat": {"hot_search_potential": "MEDIUM"},
                    },
                    "items": [
                        {
                            "day_index": 1,
                            "bucket": "EFFECTIVE_DECISION",
                            "resident_profile": {"age": 29, "sex": "female", "occupation_label": "在职白领"},
                            "what_resident_did": "下单试喝",
                            "what_resident_said": ["19.9 元在朝阳区精品咖啡里很有性价比，午休会去试试。"],
                            "social_reaction": {"stance": "SUPPORT"},
                            "system_explanation": "价格匹配日常咖啡预算",
                        },
                        {
                            "day_index": 1,
                            "bucket": "OPPORTUNITY_NOT_NOTICED",
                            "resident_profile": {"age": 41, "sex": "male"},
                            "what_resident_did": "未注意到推送",
                            "what_resident_said": [],
                        },
                    ],
                },
            },
        ),
    }

    transport, recorded = _make_mock_transport(routes)
    client = ParallelVariableClient(api_key="pv_sk_secret_token_999", transport=transport)
    server = ParallelVariableMcpServer(client)

    def call(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = server.handle_message(
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}
        )
        assert resp is not None
        assert resp["result"]["isError"] is False
        return json.loads(resp["result"]["content"][0]["text"])

    regions = call("pv_list_regions")
    assert regions["regions"][0]["region_code"] == "110105"

    options = call("pv_get_targeting_options")
    assert "FEMALE" in options["gender"]

    acct = call("pv_get_account_status")
    assert acct["total_spendable_fen"] == 12500
    assert acct["plan_tier"] == "ENTERPRISE_PRO"
    assert acct["max_sample_size"] == 5000

    clarify = call("pv_clarify_scenario", {"description": "朝阳区新开精品咖啡店首杯 19.9 元", "region_code": "110105"})
    assert clarify["scenario_category"] == "ONLINE_TO_OFFLINE"

    est = call("pv_estimate_population", {"region_code": "110105", "gender": "FEMALE", "age_min": 22, "age_max": 40})
    assert est["matched_count"] == 182400

    run_res = call(
        "pv_run_simulation",
        {
            "description": "朝阳区新开精品咖啡店首杯 19.9 元",
            "region_code": "110105",
            "sample_size": 50,
            "observation_days": 7,
            "step_unit": "DAY",
            "price_yuan": 19.9,
            "gender": "FEMALE",
        },
    )
    assert run_res["pipeline_id"] == "pl_mock_001"
    assert run_res["launched"] is True
    assert run_res["state"] == "QUEUED"
    assert run_res["queue"]["queue_position"] == 1

    obs_res = call("pv_get_simulation_results", {"pipeline_id": "pl_mock_001", "quote_limit": 5})
    assert obs_res["state"] == "COMPLETED"
    assert obs_res["unique_resident_summary"]["unique_take_action_count"] == 12
    assert obs_res["social_summary"]["public_opinion_heat"]["hot_search_potential"] == "MEDIUM"
    assert len(obs_res["featured_resident_quotes"]) == 1
    assert "19.9 元" in obs_res["featured_resident_quotes"][0]["what_resident_said"][0]

    # Verify all requests targeted public v1 API with Bearer token
    assert all("/api/open-platform/v1/" in r["path"] for r in recorded)
    assert all(r["headers"]["Authorization"] == "Bearer pv_sk_secret_token_999" for r in recorded)


def test_missing_api_key_returns_clear_chinese_guidance(monkeypatch):
    monkeypatch.delenv("PARALLEL_VARIABLE_API_KEY", raising=False)
    server = ParallelVariableMcpServer(ParallelVariableClient())
    resp = server.handle_message(
        {"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "pv_list_regions", "arguments": {}}}
    )
    assert resp is not None
    assert resp["result"]["isError"] is True
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["code"] == "API_KEY_NOT_CONFIGURED"
    assert CONSOLE_URL in payload["message"]


def test_error_passthrough_and_zero_api_key_leak_in_logs(caplog):
    secret = "pv_sk_ultra_sensitive_secret_value_abc123"
    routes = {
        ("POST", "/api/open-platform/v1/pipelines"): (
            403,
            {
                "status": "ERROR",
                "error": {
                    "code": "POLICY_WHITELIST_REQUIRED",
                    "message": f"高敏政策推演需白名单 (echo {secret})",
                },
            },
        ),
        ("POST", "/api/open-platform/v1/pipelines/pl_low/launch"): (
            409,
            {
                "status": "ERROR",
                "error": {
                    "code": "INSUFFICIENT_MINIMUM_START_BALANCE",
                    "message": "可用余额不足 10.00 元",
                    "required_fen": 1000,
                    "available_fen": 200,
                },
            },
        ),
    }
    transport, _ = _make_mock_transport(routes)
    client = ParallelVariableClient(api_key=secret, transport=transport)
    server = ParallelVariableMcpServer(client)

    with caplog.at_level(logging.DEBUG, logger="parallel_variable_mcp"):
        resp_403 = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 101,
                "method": "tools/call",
                "params": {
                    "name": "pv_run_simulation",
                    "arguments": {
                        "description": "某市取消机动车摇号政策测试",
                        "region_code": "110105",
                        "sample_size": 50,
                        "observation_days": 7,
                    },
                },
            }
        )
        assert resp_403 is not None
        assert resp_403["result"]["isError"] is True
        err_403 = json.loads(resp_403["result"]["content"][0]["text"])
        assert err_403["status_code"] == 403
        assert err_403["code"] == "POLICY_WHITELIST_REQUIRED"
        assert secret not in json.dumps(err_403, ensure_ascii=False)

        # Also verify 409 passthrough on launch
        try:
            client.launch_pipeline("pl_low")
            raise AssertionError("expected 409 error")
        except Exception as exc:
            err_409 = exc.to_dict()
            assert err_409["status_code"] == 409
            assert err_409["code"] == "INSUFFICIENT_MINIMUM_START_BALANCE"
            assert CONSOLE_URL in err_409["message"]

    # Ensure API key NEVER appears in any log record
    for record in caplog.records:
        assert secret not in record.getMessage()


def test_blackbox_source_has_no_internal_ports_or_secrets():
    for py_file in (MCP_ROOT / "src").rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "18201" not in text
        assert "18202" not in text
        assert "pv_sk_" not in text
