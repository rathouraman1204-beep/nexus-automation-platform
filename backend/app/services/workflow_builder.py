from __future__ import annotations

import json
import re
from typing import Any
from uuid import uuid4

from app.agents.providers import ProviderError, get_provider
from app.engine.schema import WorkflowDefinition
from app.engine.validator import WorkflowValidationError, validate_workflow
from app.integrations.registry import CONNECTORS
from app.nodes.registry import NODE_TYPES


INVOICE_HINT = re.compile(r"invoice|gmail|sheets|telegram", re.I)


def _node(node_id: str, type_name: str, name: str, x: float, y: float, parameters: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": type_name,
        "name": name,
        "position": {"x": x, "y": y},
        "parameters": parameters or {},
    }


def _connect(source: str, target: str, source_handle: str = "main") -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "source": source,
        "target": target,
        "sourceHandle": source_handle,
        "targetHandle": "main",
    }


def heuristic_plan(prompt: str) -> dict[str, Any]:
    text = prompt.lower()
    required = [key for key, connector in CONNECTORS.items() if connector.name.lower() in text or key.replace("_", " ") in text]
    nodes = []
    connections = []
    if "webhook" in text:
        nodes.append(_node("trigger", "trigger.webhook", "Webhook Trigger", 80, 180))
    elif "every" in text or "schedule" in text or "cron" in text:
        nodes.append(_node("trigger", "trigger.schedule", "Schedule Trigger", 80, 180, {"cron": "0 * * * *"}))
    elif "gmail" in text:
        nodes.append(_node("trigger", "trigger.webhook", "Gmail Event", 80, 180))
        required.append("gmail")
    else:
        nodes.append(_node("trigger", "trigger.manual", "Manual Trigger", 80, 180))

    last = "trigger"
    x = 340
    if any(word in text for word in ["extract", "invoice", "summar", "classify", "ai", "parse"]):
        nodes.append(
            _node(
                "extract",
                "ai.extract",
                "Structured Output",
                x,
                180,
                {
                    "instruction": prompt,
                    "schema": {
                        "type": "object",
                        "properties": {
                            "vendor": {"type": "string"},
                            "invoice_number": {"type": "string"},
                            "amount": {"type": "number"},
                            "due_date": {"type": "string"},
                        },
                    },
                    "model": "local",
                },
            )
        )
        connections.append(_connect(last, "extract"))
        last = "extract"
        x += 260
    if "condition" in text or "if " in text:
        nodes.append(_node("condition", "logic.if", "Condition", x, 180, {"field": "amount", "operator": "gt", "value": 0}))
        connections.append(_connect(last, "condition"))
        last = "condition"
        x += 260
    if "sheet" in text:
        nodes.append(_node("sheets", "app.action", "Save to Sheets", x, 120, {"integration": "google_sheets", "action": "append_row"}))
        connections.append(_connect(last, "sheets", "true" if last == "condition" else "main"))
        required.append("google_sheets")
        last = "sheets"
        x += 260
    if "telegram" in text or "notify" in text or "slack" in text:
        integration = "slack" if "slack" in text and "telegram" not in text else "telegram"
        action = "post_message" if integration == "slack" else "send_message"
        nodes.append(_node("notify", "app.action", "Notify", x, 180, {"integration": integration, "action": action, "text": "NEXUS workflow notification"}))
        connections.append(_connect(last, "notify"))
        required.append(integration)
        last = "notify"
        x += 260
    if "http" in text or "api" in text:
        nodes.append(_node("http", "http.request", "HTTP Request", x, 180, {"method": "GET", "url": "https://example.com"}))
        connections.append(_connect(last, "http"))
        last = "http"
        x += 260
    if "approv" in text or INVOICE_HINT.search(prompt):
        nodes.append(_node("approval", "util.approval", "Approval", x, 180, {"message": "Approve generated action"}))
        connections.append(_connect(last, "approval"))
        last = "approval"
        x += 260
    nodes.append(_node("result", "util.output", "Execution Result", x, 180, {"label": "generated"}))
    connections.append(_connect(last, "result"))
    required = sorted(set(required))
    definition = {
        "schema": "nexus.workflow",
        "schemaVersion": 1,
        "name": "Generated workflow",
        "nodes": nodes,
        "connections": connections,
        "settings": {"timezone": "UTC", "timeoutSeconds": 300, "maxLoopIterations": 25},
    }
    return {
        "plan": {
            "summary": prompt,
            "requiredIntegrations": required,
            "activateAutomatically": False,
        },
        "definition": definition,
    }


def generate_workflow(prompt: str, provider_name: str = "local") -> dict[str, Any]:
    catalog = {
        "nodes": [node.type for node in NODE_TYPES.values()],
        "integrations": list(CONNECTORS),
    }
    generated = None
    provider_used = "heuristic"
    if provider_name not in {"heuristic", "local"}:
        try:
            provider = get_provider(provider_name)
            completion = provider.complete(
                model="grok-2-latest" if provider_name == "grok" else "gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Return only JSON with keys plan and definition. "
                            "definition must be a nexus.workflow schemaVersion 1 document. "
                            "Never set activateAutomatically to true. "
                            f"Available nodes: {catalog['nodes']}. Integrations: {catalog['integrations']}."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
            )
            generated = json.loads(completion["text"])
            provider_used = provider_name
        except (ProviderError, json.JSONDecodeError, KeyError):
            generated = None
    if generated is None:
        generated = heuristic_plan(prompt)
        provider_used = "heuristic" if provider_name != "local" else "local-heuristic"

    definition = generated.get("definition") or generated
    try:
        workflow = validate_workflow(definition)
    except (WorkflowValidationError, Exception):
        generated = heuristic_plan(prompt)
        workflow = validate_workflow(generated["definition"])
        provider_used = "heuristic-fallback"

    plan = generated.get("plan") or {}
    plan["activateAutomatically"] = False
    plan["requiresApprovalToActivate"] = True
    return {
        "plan": plan,
        "definition": workflow.to_document(),
        "provider": provider_used,
        "status": "draft",
        "activated": False,
    }
