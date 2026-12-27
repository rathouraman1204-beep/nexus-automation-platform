from app.integrations.base import Connector
from app.integrations.connectors import build_connectors

CONNECTORS: dict[str, Connector] = {item.key: item for item in build_connectors()}


def get_connector(key: str) -> Connector | None:
    return CONNECTORS.get(key)


def list_connectors() -> list[dict]:
    return [item.to_public() for item in CONNECTORS.values()]
