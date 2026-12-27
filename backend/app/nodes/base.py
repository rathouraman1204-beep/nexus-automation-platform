from dataclasses import dataclass, field
from typing import Any, Callable, Optional


@dataclass
class NodeContext:
    workspace_id: str
    execution_id: str
    node_id: str
    parameters: dict[str, Any]
    credential: Optional[dict[str, Any]]
    input_items: list[dict[str, Any]]
    settings: dict[str, Any]
    services: dict[str, Any] = field(default_factory=dict)

    def param(self, key: str, default: Any = None) -> Any:
        return self.parameters.get(key, default)


@dataclass
class NodeResult:
    items: list[dict[str, Any]]
    handles: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    wait: bool = False
    logs: list[str] = field(default_factory=list)

    def by_handle(self, handle: str) -> list[dict[str, Any]]:
        if handle in self.handles:
            return self.handles[handle]
        if handle == "main":
            return self.items
        return []


@dataclass
class NodeType:
    type: str
    name: str
    category: str
    description: str
    parameters_schema: dict[str, Any]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    execute: Callable[[NodeContext], NodeResult]
    credential_type: Optional[str] = None
    outputs: list[str] = field(default_factory=lambda: ["main"])

    def validate_parameters(self, parameters: dict[str, Any]) -> None:
        required = self.parameters_schema.get("required", [])
        for key in required:
            if parameters.get(key) in (None, ""):
                raise ValueError(f"Missing parameter: {key}")
        properties = self.parameters_schema.get("properties", {})
        for key, spec in properties.items():
            if key not in parameters or parameters[key] is None:
                continue
            expected = spec.get("type")
            value = parameters[key]
            if expected == "string" and not isinstance(value, str):
                raise ValueError(f"{key} must be a string")
            if expected == "number" and not isinstance(value, (int, float)):
                raise ValueError(f"{key} must be a number")
            if expected == "integer" and not isinstance(value, int):
                raise ValueError(f"{key} must be an integer")
            if expected == "boolean" and not isinstance(value, bool):
                raise ValueError(f"{key} must be a boolean")
            if expected == "object" and not isinstance(value, dict):
                raise ValueError(f"{key} must be an object")
            if expected == "array" and not isinstance(value, list):
                raise ValueError(f"{key} must be an array")

    def to_catalog(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "parametersSchema": self.parameters_schema,
            "inputSchema": self.input_schema,
            "outputSchema": self.output_schema,
            "credentialType": self.credential_type,
            "outputs": self.outputs,
        }


ITEM_SCHEMA = {
    "type": "object",
    "properties": {"json": {"type": "object"}},
}


def items_from_input(payload: Any) -> list[dict[str, Any]]:
    if payload is None:
        return [{"json": {}}]
    if isinstance(payload, list):
        result = []
        for item in payload:
            if isinstance(item, dict) and "json" in item:
                result.append(item)
            elif isinstance(item, dict):
                result.append({"json": item})
            else:
                result.append({"json": {"value": item}})
        return result or [{"json": {}}]
    if isinstance(payload, dict) and "json" in payload:
        return [payload]
    if isinstance(payload, dict):
        return [{"json": payload}]
    return [{"json": {"value": payload}}]
