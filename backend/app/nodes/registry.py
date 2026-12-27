from app.nodes.base import NodeType
from app.nodes.implementations import build_node_types

NODE_TYPES: dict[str, NodeType] = {node.type: node for node in build_node_types()}


def get_node_type(type_name: str) -> NodeType | None:
    return NODE_TYPES.get(type_name)


def catalog() -> list[dict]:
    return [node.to_catalog() for node in NODE_TYPES.values()]
