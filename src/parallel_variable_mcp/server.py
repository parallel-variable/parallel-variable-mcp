"""Standard MCP (Model Context Protocol) JSON-RPC 2.0 over stdio server for Parallel Variable."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, BinaryIO, TextIO

from . import __version__
from .client import CONSOLE_URL, ParallelVariableApiError, ParallelVariableClient

SERVER_NAME = "parallel-variable-mcp"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

logger = logging.getLogger("parallel_variable_mcp")


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "pv_list_regions",
        "description": (
            "查询平行变量（Parallel Variable）开放平台当前已开放的数字居民区域列表"
            "（如 110105 北京朝阳等）。免费调用，不消耗推演点数。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "pv_get_targeting_options",
        "description": (
            "查询平行变量开放平台支持的人群定向筛选标准字典（性别 gender、人群标签 audience_tags、"
            "学历 education_levels、婚姻状态 marital_statuses、收入档位 income_bands 及组合规则）。"
            "免费调用，不消耗推演点数。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "pv_get_account_status",
        "description": (
            "查询当前平行变量账号的推演点数余额（1 点 = ¥1）、年度点数包、套餐版本（体验版/企业专业版）、"
            "样本上限、并发上限、A/B 对照权限及高敏公共政策推演白名单状态。免费调用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "pv_clarify_scenario",
        "description": (
            "使用平行变量开放平台拆解用户的商业构想、产品定价或社会公共事件推演需求，"
            "返回结构化场景分类（scenario_category）、推荐步进单位与步数（recommended_step_unit/count）、"
            "推荐观测目标（recommended_observation_goals）、推荐最小年龄及是否受 1.0 能力支持。"
            "免费调用，建议在发起推演前优先调用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "description": {
                    "type": "string",
                    "description": "用户的商业/产品/政策/社会事件构想描述（中文或英文）。",
                },
                "region_code": {
                    "type": "string",
                    "description": "可选，目标区域编码（如 110105）。",
                },
                "answers": {
                    "type": "object",
                    "description": "可选，补充澄清问答键值对。",
                },
            },
            "required": ["description"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pv_estimate_population",
        "description": (
            "免费实时预估在指定地区与人群筛选条件下覆盖的真实数字居民人数（matched_count）及防窄化提示。"
            "不消耗任何推演点数，建议在确认发起推演前调用。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "region_code": {
                    "type": "string",
                    "description": "目标区域编码（如 110105）。",
                },
                "requested_sample_size": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "期望抽样人数，用于判断是否足够满足样本量。",
                },
                "age_min": {"type": "integer", "minimum": 0, "maximum": 120},
                "age_max": {"type": "integer", "minimum": 0, "maximum": 120},
                "gender": {"type": "string", "enum": ["ALL", "MALE", "FEMALE"]},
                "audience_tags": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["STUDENT", "WORKING_AGE_ADULT", "RETIRED"]},
                },
                "education_levels": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["HIGH_SCHOOL_OR_BELOW", "COLLEGE", "BACHELOR_OR_ABOVE"]},
                },
                "marital_statuses": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["SINGLE", "MARRIED", "DIVORCED_OR_WIDOWED"]},
                },
                "income_bands": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["VERY_LOW", "LOW", "LOWER_MIDDLE", "MIDDLE", "UPPER_MIDDLE", "HIGH"]},
                },
            },
            "required": ["region_code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pv_run_simulation",
        "description": (
            "【重要：扣费操作，调用前必须先向用户展示本次推演的样本量（sample_size）、"
            "步进单位与步数（step_unit + observation_days）以及预估推演点数消耗，并获得用户明确确认后再调用！】"
            "创建平行变量数字居民推演流水线并立即提交排队启动（内部依次调用 POST /v1/pipelines 与 "
            "POST /v1/pipelines/{id}/launch），立即返回 pipeline_id 与排队信息，不会阻塞等待推演结束。"
            "启动后请使用 pv_get_simulation_results 查询实时进度与居民反馈结果。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "description": {
                    "type": "string",
                    "description": "完整的推演方案或事件描述。",
                },
                "region_code": {
                    "type": "string",
                    "description": "目标区域编码（如 110105）。",
                    "default": "110105",
                },
                "sample_size": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "目标抽样数字居民数量。",
                },
                "observation_days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 31,
                    "description": "推演总步数（1~31，配合 step_unit 表示天/周/月）。",
                },
                "step_unit": {
                    "type": "string",
                    "enum": ["DAY", "WEEK", "MONTH"],
                    "description": "推演步进单位：DAY（天）、WEEK（周）、MONTH（月）。",
                },
                "scenario_category": {
                    "type": "string",
                    "description": "可选，由 pv_clarify_scenario 返回的场景类型编码。",
                },
                "observation_goals": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 8,
                    "description": "可选，最多 8 条中文观测目标。",
                },
                "price_yuan": {
                    "type": "number",
                    "minimum": 0,
                    "description": "可选，商业场景价格（元）；非商业社会事件请勿传此字段。",
                },
                "age_min": {"type": "integer", "minimum": 0, "maximum": 120},
                "age_max": {"type": "integer", "minimum": 0, "maximum": 120},
                "gender": {"type": "string", "enum": ["ALL", "MALE", "FEMALE"]},
                "audience_tags": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["STUDENT", "WORKING_AGE_ADULT", "RETIRED"]},
                },
                "education_levels": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["HIGH_SCHOOL_OR_BELOW", "COLLEGE", "BACHELOR_OR_ABOVE"]},
                },
                "marital_statuses": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["SINGLE", "MARRIED", "DIVORCED_OR_WIDOWED"]},
                },
                "income_bands": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["VERY_LOW", "LOW", "LOWER_MIDDLE", "MIDDLE", "UPPER_MIDDLE", "HIGH"]},
                },
                "auto_confirm_insufficient_population": {
                    "type": "boolean",
                    "default": False,
                    "description": "若命中人群少于 sample_size，是否自动按实际人数确认并继续启动（默认 false）。",
                },
            },
            "required": ["description", "region_code", "sample_size", "observation_days"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pv_get_simulation_results",
        "description": (
            "查询指定推演任务（pipeline_id）的实时进度、账务消耗与观测结果。"
            "支持运行中随时查看进度；完成或有首批观测数据时，自动返回去重统计（unique_resident_summary）、"
            "社会舆情与分龄切片汇总（social_summary）以及精选脱敏数字居民真实原话。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "pipeline_id": {
                    "type": "string",
                    "description": "pv_run_simulation 返回的 pipeline_id。",
                },
                "day_index": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 31,
                    "description": "可选，仅查看指定步进索引的居民观测明细。",
                },
                "quote_limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 50,
                    "default": 10,
                    "description": "返回的精选脱敏居民原话条数上限（默认 10）。",
                },
            },
            "required": ["pipeline_id"],
            "additionalProperties": False,
        },
    },
]


def _pick_non_none(source: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: source[k] for k in keys if k in source and source[k] is not None}


def _extract_featured_quotes(observations_data: dict[str, Any], quote_limit: int) -> list[dict[str, Any]]:
    raw_items = observations_data.get("items")
    if not isinstance(raw_items, list):
        raw_items = observations_data.get("observations")
    if not isinstance(raw_items, list):
        return []

    featured: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        said = item.get("what_resident_said")
        quotes: list[str] = []
        if isinstance(said, list):
            quotes = [str(s).strip() for s in said if str(s).strip()]
        elif isinstance(said, str) and said.strip():
            quotes = [said.strip()]
        if not quotes:
            continue
        featured.append(
            {
                "day_index": item.get("day_index"),
                "bucket": item.get("bucket"),
                "resident_profile": item.get("resident_profile") or {},
                "what_resident_did": item.get("what_resident_did"),
                "what_resident_said": quotes,
                "social_reaction": item.get("social_reaction"),
                "system_explanation": item.get("system_explanation"),
            }
        )
        if len(featured) >= quote_limit:
            break
    return featured


class ParallelVariableMcpServer:
    """Stateless JSON-RPC 2.0 MCP server wrapping ParallelVariableClient."""

    def __init__(self, client: ParallelVariableClient | None = None) -> None:
        self.client = client or ParallelVariableClient()
        self.initialized = False

    def execute_tool(self, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}

        if name == "pv_list_regions":
            return self.client.list_regions()

        if name == "pv_get_targeting_options":
            return self.client.get_targeting_options()

        if name == "pv_get_account_status":
            balance = self.client.get_account_balance()
            entitlements = self.client.get_account_entitlements()
            total_spendable_fen = balance.get("total_spendable_fen", balance.get("available_fen", 0))
            return {
                "points_display": balance.get("points_display") or f"{float(total_spendable_fen) / 100.0:.2f} 点",
                "total_spendable_fen": total_spendable_fen,
                "cash_available_fen": balance.get("cash_available_fen", balance.get("available_fen", 0)),
                "annual_grant_remaining_fen": balance.get("annual_grant_remaining_fen", 0),
                "annual_grant_expires_at": balance.get("annual_grant_expires_at"),
                "min_start_balance_fen": balance.get("min_start_balance_fen", 1000),
                "plan_tier": entitlements.get("plan_tier"),
                "plan_expires_at": entitlements.get("plan_expires_at"),
                "max_sample_size": entitlements.get("max_sample_size"),
                "max_concurrent_pipelines": entitlements.get("max_concurrent_pipelines"),
                "ab_experiment_enabled": entitlements.get("ab_experiment_enabled"),
                "policy_simulation_enabled": entitlements.get("policy_simulation_enabled"),
                "balance": balance,
                "entitlements": entitlements,
                "console_url": CONSOLE_URL,
            }

        if name == "pv_clarify_scenario":
            desc = str(args.get("description") or "").strip()
            if not desc:
                raise ParallelVariableApiError(
                    status_code=422,
                    code="INVALID_ARGUMENT",
                    message="description 不能为空。",
                )
            payload: dict[str, Any] = {"description": desc}
            if args.get("region_code"):
                payload["region_code"] = str(args["region_code"]).strip()
            if isinstance(args.get("answers"), dict):
                payload["answers"] = args["answers"]
            return self.client.clarify_scenario(payload)

        if name == "pv_estimate_population":
            region_code = str(args.get("region_code") or "").strip()
            if not region_code:
                raise ParallelVariableApiError(
                    status_code=422,
                    code="INVALID_ARGUMENT",
                    message="region_code 不能为空。",
                )
            payload = _pick_non_none(
                args,
                (
                    "region_code",
                    "requested_sample_size",
                    "age_min",
                    "age_max",
                    "gender",
                    "audience_tags",
                    "education_levels",
                    "marital_statuses",
                    "income_bands",
                ),
            )
            return self.client.estimate_population(payload)

        if name == "pv_run_simulation":
            desc = str(args.get("description") or "").strip()
            region_code = str(args.get("region_code") or "110105").strip()
            if not desc:
                raise ParallelVariableApiError(
                    status_code=422,
                    code="INVALID_ARGUMENT",
                    message="description 不能为空。",
                )
            payload = _pick_non_none(
                {**args, "description": desc, "region_code": region_code},
                (
                    "description",
                    "region_code",
                    "sample_size",
                    "observation_days",
                    "step_unit",
                    "scenario_category",
                    "observation_goals",
                    "price_yuan",
                    "age_min",
                    "age_max",
                    "gender",
                    "audience_tags",
                    "education_levels",
                    "marital_statuses",
                    "income_bands",
                ),
            )
            created = self.client.create_pipeline(payload)
            pipeline_id = str(created.get("pipeline_id") or "")
            state = str(created.get("state") or "")

            if state == "PAUSED_INSUFFICIENT_POPULATION" and bool(args.get("auto_confirm_insufficient_population")):
                confirmed = self.client.confirm_population(pipeline_id)
                created = {**created, **confirmed}
                state = str(created.get("state") or "")

            if state == "SNAPSHOT_READY" and pipeline_id:
                launched = self.client.launch_pipeline(pipeline_id)
                return {
                    "pipeline_id": pipeline_id,
                    "state": launched.get("state", "QUEUED"),
                    "launched": True,
                    "region_code": created.get("region_code", region_code),
                    "requested_sample_size": created.get("requested_sample_size", args.get("sample_size")),
                    "final_sample_size": created.get("final_sample_size", created.get("actual_count")),
                    "observation_days": created.get("observation_days", args.get("observation_days")),
                    "step_unit": created.get("step_unit", args.get("step_unit", "DAY")),
                    "queue": launched.get("queue"),
                    "next_step": "推演任务已提交排队，请调用 pv_get_simulation_results(pipeline_id) 查看实时进度与居民反馈。",
                }

            return {
                "pipeline_id": pipeline_id,
                "state": state,
                "launched": False,
                "matched_count": created.get("matched_count"),
                "actual_count": created.get("actual_count"),
                "requested_sample_size": created.get("requested_sample_size", args.get("sample_size")),
                "details": created,
                "next_step": (
                    "命中人数少于目标样本量，未自动启动；可放宽人群条件，或设置 "
                    "auto_confirm_insufficient_population=true 按实际人数启动。"
                    if state == "PAUSED_INSUFFICIENT_POPULATION"
                    else "未匹配到符合条件的数字居民，请调整地区或放宽人群筛选条件。"
                ),
            }

        if name == "pv_get_simulation_results":
            pipeline_id = str(args.get("pipeline_id") or "").strip()
            if not pipeline_id:
                raise ParallelVariableApiError(
                    status_code=422,
                    code="INVALID_ARGUMENT",
                    message="pipeline_id 不能为空。",
                )
            quote_limit = max(1, min(int(args.get("quote_limit") or 10), 50))
            day_index = args.get("day_index")

            pipeline = self.client.get_pipeline(pipeline_id)
            observations: dict[str, Any] | None = None
            obs_error: str | None = None
            state = str(pipeline.get("state") or "")
            if state not in {"NO_MATCHED_POPULATION", "PAUSED_INSUFFICIENT_POPULATION", "SNAPSHOT_READY"}:
                try:
                    observations = self.client.get_pipeline_observations(
                        pipeline_id,
                        day_index=int(day_index) if day_index is not None else None,
                        limit=max(quote_limit * 5, 100),
                        offset=0,
                    )
                except ParallelVariableApiError as exc:
                    obs_error = exc.code

            result: dict[str, Any] = {
                "pipeline_id": pipeline_id,
                "state": state,
                "region_code": pipeline.get("region_code"),
                "final_sample_size": pipeline.get("final_sample_size", pipeline.get("actual_count")),
                "observation_days": pipeline.get("observation_days"),
                "completed_days": pipeline.get("completed_days"),
                "step_unit": pipeline.get("step_unit", "DAY"),
                "stage_timings_ms": pipeline.get("stage_timings_ms"),
                "observation_summary": pipeline.get("observation_summary"),
                "billing": pipeline.get("billing"),
                "queue": pipeline.get("queue"),
                "unique_resident_summary": (observations or {}).get("unique_resident_summary"),
                "social_summary": (observations or {}).get("social_summary"),
                "featured_resident_quotes": _extract_featured_quotes(observations or {}, quote_limit),
            }
            if obs_error:
                result["observations_status"] = obs_error
            return result

        raise ParallelVariableApiError(
            status_code=404,
            code="UNKNOWN_TOOL",
            message=f"未找到名为 {name} 的工具。",
        )

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(msg, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }

        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Notifications have no id and expect no response
        if method == "notifications/initialized":
            self.initialized = True
            return None
        if isinstance(method, str) and method.startswith("notifications/"):
            return None

        if method == "initialize":
            client_version = str(params.get("protocolVersion") or "")
            protocol_version = (
                client_version
                if client_version in SUPPORTED_PROTOCOL_VERSIONS
                else SUPPORTED_PROTOCOL_VERSIONS[0]
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": protocol_version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": __version__,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": TOOL_DEFINITIONS},
            }

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments")
            try:
                data = self.execute_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(data, ensure_ascii=False, indent=2),
                            }
                        ],
                        "isError": False,
                    },
                }
            except ParallelVariableApiError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(exc.to_dict(), ensure_ascii=False, indent=2),
                            }
                        ],
                        "isError": True,
                    },
                }
            except Exception:
                logger.exception("pv_mcp_unexpected_tool_error tool=%s", tool_name)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"code": "INTERNAL_ERROR", "message": "MCP 工具执行发生内部异常。"},
                                    ensure_ascii=False,
                                ),
                            }
                        ],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(
        self,
        stdin: TextIO | BinaryIO | None = None,
        stdout: TextIO | BinaryIO | None = None,
    ) -> int:
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        is_binary_out = not hasattr(out_stream, "encoding") or isinstance(out_stream, BinaryIO)

        def _write_json(payload: dict[str, Any]) -> None:
            line = json.dumps(payload, ensure_ascii=False) + "\n"
            if is_binary_out:
                out_stream.write(line.encode("utf-8"))  # type: ignore[arg-type]
            else:
                out_stream.write(line)  # type: ignore[arg-type]
            out_stream.flush()

        while True:
            raw_line = in_stream.readline()
            if not raw_line:
                break
            line_str = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
            stripped = line_str.strip()
            if not stripped:
                continue

            # Support optional Content-Length framing as well as standard NDJSON
            if stripped.lower().startswith("content-length:"):
                try:
                    length = int(stripped.split(":", 1)[1].strip())
                except ValueError:
                    continue
                while True:
                    hdr = in_stream.readline()
                    if not hdr:
                        return 0
                    hdr_str = hdr.decode("utf-8", errors="replace") if isinstance(hdr, bytes) else hdr
                    if not hdr_str.strip():
                        break
                body_raw = in_stream.read(length)
                body_str = body_raw.decode("utf-8", errors="replace") if isinstance(body_raw, bytes) else body_raw
            else:
                body_str = stripped

            try:
                msg = json.loads(body_str)
            except json.JSONDecodeError:
                _write_json(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    }
                )
                continue

            resp = self.handle_message(msg)
            if resp is not None:
                _write_json(resp)
        return 0


def main() -> int:
    logging.basicConfig(
        stream=sys.stderr,
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    server = ParallelVariableMcpServer()
    return server.serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
