from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from app.config import get_settings
from app.security import assert_safe_url


@dataclass
class ConnectorAction:
    key: str
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    sensitive: bool = False


@dataclass
class ConnectorTrigger:
    key: str
    name: str
    description: str
    output_schema: dict[str, Any]


@dataclass
class Connector:
    key: str
    name: str
    category: str
    description: str
    auth_types: list[str]
    documentation: str
    actions: list[ConnectorAction]
    triggers: list[ConnectorTrigger]
    test_connection: Callable[[dict[str, Any]], dict[str, Any]]
    execute: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]]
    oauth: dict[str, Any] = field(default_factory=dict)

    def to_public(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "authTypes": self.auth_types,
            "documentation": self.documentation,
            "oauth": {k: v for k, v in self.oauth.items() if k != "client_secret"},
            "actions": [
                {
                    "key": action.key,
                    "name": action.name,
                    "description": action.description,
                    "inputSchema": action.input_schema,
                    "outputSchema": action.output_schema,
                    "sensitive": action.sensitive,
                }
                for action in self.actions
            ],
            "triggers": [
                {
                    "key": trigger.key,
                    "name": trigger.name,
                    "description": trigger.description,
                    "outputSchema": trigger.output_schema,
                }
                for trigger in self.triggers
            ],
        }


def request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    params: dict[str, Any] | None = None,
    timeout: float = 20,
) -> dict[str, Any]:
    settings = get_settings()
    assert_safe_url(url, allow_mock=settings.nexus_allow_mock_integrations)
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        response = client.request(method, url, headers=headers, json=json_body, params=params)
    try:
        body = response.json()
    except Exception:
        body = {"text": response.text[:4000]}
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {url} failed with HTTP {response.status_code}")
    return {"status": response.status_code, "body": body}


def mock_base() -> str | None:
    settings = get_settings()
    if settings.nexus_allow_mock_integrations:
        return settings.nexus_mock_integration_url.rstrip("/")
    return None
