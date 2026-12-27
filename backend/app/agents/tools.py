from typing import Any

BUILTIN_TOOLS = {
    "http_request": {
        "name": "http_request",
        "description": "Call an HTTP URL. Subject to SSRF protection.",
        "sensitive": False,
        "parameters": {
            "type": "object",
            "properties": {"url": {"type": "string"}, "method": {"type": "string"}},
            "required": ["url"],
        },
    },
    "memory_write": {
        "name": "memory_write",
        "description": "Store a memory fact for this agent.",
        "sensitive": False,
        "parameters": {
            "type": "object",
            "properties": {"content": {"type": "string"}},
            "required": ["content"],
        },
    },
    "memory_read": {
        "name": "memory_read",
        "description": "Read recent agent memories.",
        "sensitive": False,
        "parameters": {"type": "object", "properties": {}},
    },
    "send_message": {
        "name": "send_message",
        "description": "Send an external message through a connected integration.",
        "sensitive": True,
        "parameters": {
            "type": "object",
            "properties": {
                "integration": {"type": "string"},
                "text": {"type": "string"},
            },
            "required": ["integration", "text"],
        },
    },
}


def tool_schemas(tool_keys: list[str]) -> list[dict[str, Any]]:
    schemas = []
    for key in tool_keys:
        spec = BUILTIN_TOOLS.get(key)
        if not spec:
            continue
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": spec["name"],
                    "description": spec["description"],
                    "parameters": spec["parameters"],
                },
            }
        )
    return schemas
