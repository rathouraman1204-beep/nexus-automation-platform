from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.config import get_settings
from app.engine.sandbox import run_python
from app.nodes.base import NodeContext, NodeResult, NodeType
from app.security import SSRFError, assert_safe_url


def _ok(items: list[dict[str, Any]], **handles: list[dict[str, Any]]) -> NodeResult:
    return NodeResult(items=items, handles=handles or {"main": items})


def execute_trigger(ctx: NodeContext) -> NodeResult:
    payload = ctx.services.get("trigger_payload") or {}
    if ctx.input_items:
        return _ok(ctx.input_items)
    if isinstance(payload, dict) and payload:
        return _ok([{"json": payload}])
    return _ok([{"json": {"triggered": True}}])


def execute_set(ctx: NodeContext) -> NodeResult:
    values = ctx.param("values", {}) or {}
    keep = bool(ctx.param("keepInput", True))
    output = []
    for item in ctx.input_items or [{"json": {}}]:
        data = dict(item.get("json", {})) if keep else {}
        data.update(values)
        output.append({"json": data})
    return _ok(output)


def execute_map(ctx: NodeContext) -> NodeResult:
    mapping = ctx.param("mapping", {}) or {}
    output = []
    for item in ctx.input_items:
        source = item.get("json", {})
        mapped = {dest: source.get(src) for dest, src in mapping.items()}
        output.append({"json": mapped})
    return _ok(output)


def _compare(left: Any, op: str, right: Any) -> bool:
    if op == "eq":
        return left == right
    if op == "neq":
        return left != right
    if op == "gt":
        return left > right
    if op == "gte":
        return left >= right
    if op == "lt":
        return left < right
    if op == "lte":
        return left <= right
    if op == "contains":
        return str(right) in str(left)
    if op == "exists":
        return left is not None
    raise ValueError(f"Unsupported operator: {op}")


def execute_filter(ctx: NodeContext) -> NodeResult:
    field = ctx.param("field", "")
    op = ctx.param("operator", "eq")
    value = ctx.param("value")
    kept = []
    for item in ctx.input_items:
        left = item.get("json", {}).get(field)
        if _compare(left, op, value):
            kept.append(item)
    return _ok(kept)


def execute_json_parse(ctx: NodeContext) -> NodeResult:
    field = ctx.param("field", "text")
    output = []
    for item in ctx.input_items:
        raw = item.get("json", {}).get(field)
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        output.append({"json": {"parsed": parsed}})
    return _ok(output)


def execute_iterate(ctx: NodeContext) -> NodeResult:
    field = ctx.param("field", "items")
    output = []
    for item in ctx.input_items:
        values = item.get("json", {}).get(field, [])
        if not isinstance(values, list):
            raise ValueError("Iterate field must be an array")
        for value in values:
            output.append({"json": value if isinstance(value, dict) else {"value": value}})
    return _ok(output)


def execute_if(ctx: NodeContext) -> NodeResult:
    field = ctx.param("field", "")
    op = ctx.param("operator", "eq")
    value = ctx.param("value")
    truthy: list[dict[str, Any]] = []
    falsy: list[dict[str, Any]] = []
    for item in ctx.input_items or [{"json": {}}]:
        left = item.get("json", {}).get(field)
        (truthy if _compare(left, op, value) else falsy).append(item)
    return NodeResult(items=truthy + falsy, handles={"true": truthy, "false": falsy, "main": truthy})


def execute_switch(ctx: NodeContext) -> NodeResult:
    field = ctx.param("field", "")
    cases = ctx.param("cases", {}) or {}
    handles: dict[str, list[dict[str, Any]]] = {"default": []}
    for key in cases:
        handles[str(key)] = []
    for item in ctx.input_items:
        current = str(item.get("json", {}).get(field))
        matched = False
        for key, expected in cases.items():
            if current == str(expected):
                handles[str(key)].append(item)
                matched = True
                break
        if not matched:
            handles["default"].append(item)
    items = [item for group in handles.values() for item in group]
    return NodeResult(items=items, handles=handles)


def execute_merge(ctx: NodeContext) -> NodeResult:
    return _ok(ctx.input_items)


def execute_loop(ctx: NodeContext) -> NodeResult:
    """Emit one item on "loop" per pass, then everything on "done".

    The engine calls this again after the loop body finishes. Items the body
    connects back to the loop are collected and become the "done" output.
    """
    state = ctx.services["loop_state"].setdefault(ctx.node_id, {})
    if "items" not in state:
        max_iterations = int(ctx.param("maxIterations", ctx.settings.get("maxLoopIterations", 25)))
        items = ctx.input_items or [{"json": {}}]
        if max_iterations < 1:
            raise ValueError("Loop maxIterations must be at least 1")
        if len(items) > max_iterations:
            raise ValueError(f"Loop exceeded max iterations ({max_iterations})")
        state.update(items=items, index=0, results=[], active=True)
    if state["index"] < len(state["items"]):
        item = state["items"][state["index"]]
        state["index"] += 1
        return NodeResult(items=[item], handles={"loop": [item]})
    state["active"] = False
    done = state["results"] or state["items"]
    return NodeResult(items=done, handles={"loop": [], "done": done, "main": done})


def execute_http(ctx: NodeContext) -> NodeResult:
    settings = get_settings()
    method = str(ctx.param("method", "GET")).upper()
    url = str(ctx.param("url", ""))
    headers = dict(ctx.param("headers", {}) or {})
    timeout = float(ctx.param("timeoutSeconds", 15))
    body = ctx.param("body")
    allow_mock = settings.nexus_allow_mock_integrations
    try:
        assert_safe_url(url, allow_mock=allow_mock)
    except SSRFError as exc:
        raise ValueError(str(exc)) from exc
    if ctx.credential:
        token = ctx.credential.get("token") or ctx.credential.get("api_key")
        if token and "Authorization" not in headers:
            headers["Authorization"] = f"Bearer {token}"
    output = []
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for item in ctx.input_items or [{"json": {}}]:
            request_body = body if body is not None else item.get("json")
            response = client.request(method, url, headers=headers, json=request_body if method != "GET" else None)
            if response.is_redirect:
                location = response.headers.get("location", "")
                assert_safe_url(location, allow_mock=allow_mock)
                raise ValueError("Redirects are not followed automatically")
            content_type = response.headers.get("content-type", "")
            parsed: Any
            if "application/json" in content_type:
                parsed = response.json()
            else:
                parsed = response.text[: settings.max_payload_bytes]
            output.append(
                {
                    "json": {
                        "status": response.status_code,
                        "headers": dict(response.headers),
                        "body": parsed,
                        "input": item.get("json", {}),
                    }
                }
            )
            if response.status_code >= 400 and ctx.param("failOnHttpError", True):
                raise ValueError(f"HTTP {response.status_code}")
    return _ok(output)


def execute_code(ctx: NodeContext) -> NodeResult:
    code = str(ctx.param("code", "output_items = items"))
    result = run_python(
        code,
        ctx.input_items,
        timeout=int(ctx.param("timeoutSeconds", 5)),
        check_interrupt=ctx.services.get("check_interrupt"),
    )
    return _ok(result)


def execute_storage_set(ctx: NodeContext) -> NodeResult:
    store = ctx.services["kv_set"]
    key = str(ctx.param("key", ""))
    if not key:
        raise ValueError("Storage key is required")
    value = ctx.param("value")
    if value is None and ctx.input_items:
        value = ctx.input_items[0].get("json", {})
    store(key, value if isinstance(value, dict) else {"value": value})
    return _ok([{"json": {"key": key, "stored": True}}])


def execute_storage_get(ctx: NodeContext) -> NodeResult:
    getter = ctx.services["kv_get"]
    key = str(ctx.param("key", ""))
    value = getter(key)
    return _ok([{"json": {"key": key, "value": value}}])


def execute_log(ctx: NodeContext) -> NodeResult:
    message = str(ctx.param("message", "log"))
    return NodeResult(items=ctx.input_items, handles={"main": ctx.input_items}, logs=[message])


def execute_wait(ctx: NodeContext) -> NodeResult:
    seconds = float(ctx.param("seconds", 1))
    if seconds < 0 or seconds > 10:
        raise ValueError("Wait must be between 0 and 10 seconds")
    time.sleep(seconds)
    return _ok(ctx.input_items)


def execute_approval(ctx: NodeContext) -> NodeResult:
    decision = ctx.services.get("approval_decision")
    if decision == "approved":
        return _ok(ctx.input_items or [{"json": {"approved": True}}])
    if decision == "rejected":
        raise ValueError("Approval was rejected")
    return NodeResult(items=ctx.input_items, handles={"main": ctx.input_items}, wait=True)


def execute_output(ctx: NodeContext) -> NodeResult:
    label = ctx.param("label", "result")
    items = ctx.input_items or [{"json": {}}]
    output = [{"json": {"label": label, "result": item.get("json", {})}} for item in items]
    return _ok(output)


def execute_stop(ctx: NodeContext) -> NodeResult:
    raise ValueError(str(ctx.param("message", "Workflow stopped")))


def execute_ai_chat(ctx: NodeContext) -> NodeResult:
    provider = ctx.services["model_provider"]
    prompt = str(ctx.param("prompt", ""))
    system = str(ctx.param("system", "You are a helpful NEXUS assistant."))
    model = str(ctx.param("model", "grok-2-latest"))
    output = []
    for item in ctx.input_items or [{"json": {}}]:
        content = prompt or json.dumps(item.get("json", {}))
        completion = provider.complete(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": content + "\n\nInput:\n" + json.dumps(item.get("json", {}))},
            ],
        )
        output.append({"json": {**item.get("json", {}), "text": completion["text"], "usage": completion.get("usage", {})}})
    return _ok(output)


def execute_ai_extract(ctx: NodeContext) -> NodeResult:
    provider = ctx.services["model_provider"]
    schema = ctx.param("schema", {"type": "object"})
    instruction = str(ctx.param("instruction", "Extract structured fields from the input."))
    model = str(ctx.param("model", "grok-2-latest"))
    output = []
    for item in ctx.input_items or [{"json": {}}]:
        completion = provider.complete(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "Return only JSON that matches the requested schema.",
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"instruction": instruction, "schema": schema, "input": item.get("json", {})}
                    ),
                },
            ],
            response_format={"type": "json_object"},
        )
        try:
            parsed = json.loads(completion["text"])
        except json.JSONDecodeError:
            parsed = {"text": completion["text"]}
        output.append({"json": parsed if isinstance(parsed, dict) else {"value": parsed}})
    return _ok(output)


def execute_ai_agent(ctx: NodeContext) -> NodeResult:
    runner = ctx.services["run_agent"]
    agent_id = ctx.param("agentId")
    if not agent_id:
        raise ValueError("agentId is required")
    message = ctx.param("message") or json.dumps((ctx.input_items or [{"json": {}}])[0].get("json", {}))
    result = runner(str(agent_id), str(message))
    return _ok([{"json": result}])


def execute_app(ctx: NodeContext) -> NodeResult:
    invoke = ctx.services["invoke_integration"]
    integration = ctx.param("integration")
    action = ctx.param("action")
    if not integration or not action:
        raise ValueError("integration and action are required")
    if ctx.credential is None and ctx.param("requiresCredential", True):
        raise ValueError("A connected credential is required")
    output = []
    for item in ctx.input_items or [{"json": {}}]:
        params = dict(ctx.parameters)
        params["input"] = item.get("json", {})
        result = invoke(str(integration), str(action), ctx.credential or {}, params)
        output.append({"json": result if isinstance(result, dict) else {"value": result}})
    return _ok(output)


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or []}


def build_node_types() -> list[NodeType]:
    any_object = {"type": "object"}
    return [
        NodeType("trigger.manual", "Manual Trigger", "triggers", "Start a workflow from the studio or API.", _schema({}), any_object, any_object, execute_trigger),
        NodeType("trigger.webhook", "Webhook Trigger", "triggers", "Start a workflow from an HTTP webhook.", _schema({"path": {"type": "string"}}), any_object, any_object, execute_trigger),
        NodeType("trigger.schedule", "Schedule Trigger", "schedule", "Start a workflow on a cron schedule.", _schema({"cron": {"type": "string"}}, ["cron"]), any_object, any_object, execute_trigger),
        NodeType("trigger.poll", "Polling Trigger", "triggers", "Poll an HTTP endpoint and start the workflow for new items. Cursor state is stored durably.", _schema({"url": {"type": "string"}, "intervalSeconds": {"type": "integer"}, "itemsPath": {"type": "string"}, "idField": {"type": "string"}}, ["url"]), any_object, any_object, execute_trigger),
        NodeType("trigger.event", "Event Trigger", "triggers", "Start a workflow from a durable inbound event.", _schema({}), any_object, any_object, execute_trigger),
        NodeType("transform.set", "Set Fields", "transform", "Add or replace fields on each item.", _schema({"values": {"type": "object"}, "keepInput": {"type": "boolean"}}), any_object, any_object, execute_set),
        NodeType("transform.map", "Map Fields", "transform", "Rename fields using a mapping object.", _schema({"mapping": {"type": "object"}}, ["mapping"]), any_object, any_object, execute_map),
        NodeType("transform.filter", "Filter", "transform", "Keep items that match a condition.", _schema({"field": {"type": "string"}, "operator": {"type": "string"}, "value": {}}, ["field"]), any_object, any_object, execute_filter),
        NodeType("transform.json", "Parse JSON", "transform", "Parse a JSON string field.", _schema({"field": {"type": "string"}}), any_object, any_object, execute_json_parse),
        NodeType("transform.iterate", "Iterate", "transform", "Expand an array field into items.", _schema({"field": {"type": "string"}}), any_object, any_object, execute_iterate),
        NodeType("logic.if", "Condition", "logic", "Route items to true or false outputs.", _schema({"field": {"type": "string"}, "operator": {"type": "string"}, "value": {}}, ["field"]), any_object, any_object, execute_if, outputs=["true", "false"]),
        NodeType("logic.switch", "Switch", "logic", "Route items by field value.", _schema({"field": {"type": "string"}, "cases": {"type": "object"}}, ["field"]), any_object, any_object, execute_switch, outputs=["default"]),
        NodeType("logic.merge", "Merge", "logic", "Combine inbound items.", _schema({}), any_object, any_object, execute_merge),
        NodeType("logic.loop", "Loop", "logic", "Iterate items with a hard execution limit.", _schema({"maxIterations": {"type": "integer"}}), any_object, any_object, execute_loop, outputs=["loop", "done"]),
        NodeType("http.request", "HTTP Request", "http", "Call an HTTP API with SSRF protection.", _schema({"method": {"type": "string"}, "url": {"type": "string"}, "headers": {"type": "object"}, "body": {}, "timeoutSeconds": {"type": "number"}, "failOnHttpError": {"type": "boolean"}}, ["url"]), any_object, any_object, execute_http, credential_type="http"),
        NodeType("code.python", "Python Code", "code", "Run isolated Python against workflow items.", _schema({"code": {"type": "string"}, "timeoutSeconds": {"type": "integer"}}, ["code"]), any_object, any_object, execute_code),
        NodeType("storage.set", "Storage Set", "storage", "Store a workspace value.", _schema({"key": {"type": "string"}, "value": {"type": "object"}}, ["key"]), any_object, any_object, execute_storage_set),
        NodeType("storage.get", "Storage Get", "storage", "Read a workspace value.", _schema({"key": {"type": "string"}}, ["key"]), any_object, any_object, execute_storage_get),
        NodeType("util.log", "Log", "utilities", "Write a message to the execution log.", _schema({"message": {"type": "string"}}), any_object, any_object, execute_log),
        NodeType("util.wait", "Wait", "utilities", "Pause briefly during a run.", _schema({"seconds": {"type": "number"}}), any_object, any_object, execute_wait),
        NodeType("util.approval", "Human Approval", "utilities", "Pause until a workspace member approves.", _schema({"message": {"type": "string"}}), any_object, any_object, execute_approval),
        NodeType("util.output", "Execution Result", "utilities", "Mark the workflow result.", _schema({"label": {"type": "string"}}), any_object, any_object, execute_output),
        NodeType("util.stop", "Stop and Error", "utilities", "Fail the execution with a message.", _schema({"message": {"type": "string"}}), any_object, any_object, execute_stop),
        NodeType("ai.chat", "AI Chat", "ai", "Call the configured model provider.", _schema({"prompt": {"type": "string"}, "system": {"type": "string"}, "model": {"type": "string"}}), any_object, any_object, execute_ai_chat),
        NodeType("ai.extract", "Structured Output", "ai", "Extract structured JSON with the model provider.", _schema({"instruction": {"type": "string"}, "schema": {"type": "object"}, "model": {"type": "string"}}), any_object, any_object, execute_ai_extract),
        NodeType("ai.agent", "Run Agent", "ai", "Execute a workspace agent.", _schema({"agentId": {"type": "string"}, "message": {"type": "string"}}, ["agentId"]), any_object, any_object, execute_ai_agent),
        NodeType("app.action", "Application Action", "applications", "Run an integration action.", _schema({"integration": {"type": "string"}, "action": {"type": "string"}, "requiresCredential": {"type": "boolean"}}, ["integration", "action"]), any_object, any_object, execute_app),
    ]
