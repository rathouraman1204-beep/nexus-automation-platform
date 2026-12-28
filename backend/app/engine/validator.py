from collections import defaultdict, deque
from typing import Any

from app.engine.schema import WorkflowDefinition
from app.nodes.registry import get_node_type


class WorkflowValidationError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def is_trigger(node_type: str) -> bool:
    # The schedule trigger is listed under "schedule", so the category is not enough.
    return node_type.startswith("trigger.")


def validate_workflow(definition: dict[str, Any] | WorkflowDefinition) -> WorkflowDefinition:
    workflow = (
        definition
        if isinstance(definition, WorkflowDefinition)
        else WorkflowDefinition.model_validate(definition)
    )
    errors: list[str] = []
    if not workflow.nodes:
        errors.append("Workflow must contain at least one node")

    node_ids = {node.id for node in workflow.nodes}
    triggers = []
    for node in workflow.nodes:
        spec = get_node_type(node.type)
        if spec is None:
            errors.append(f"Unknown node type: {node.type}")
            continue
        if is_trigger(node.type):
            triggers.append(node)
        try:
            spec.validate_parameters(node.parameters)
        except Exception as exc:
            errors.append(f"{node.name}: {exc}")

    if not triggers:
        errors.append("Workflow must contain a trigger node")

    incoming: dict[str, int] = defaultdict(int)
    graph: dict[str, list[str]] = defaultdict(list)
    for connection in workflow.connections:
        if connection.source not in node_ids:
            errors.append(f"Connection {connection.id} has unknown source")
        if connection.target not in node_ids:
            errors.append(f"Connection {connection.id} has unknown target")
        if connection.source == connection.target:
            errors.append(f"Connection {connection.id} cannot target the same node")
        incoming[connection.target] += 1
        graph[connection.source].append(connection.target)

    for node in workflow.nodes:
        spec = get_node_type(node.type)
        if spec and not is_trigger(node.type) and incoming[node.id] == 0:
            errors.append(f"{node.name} is not connected to the workflow")

    # Cycles are allowed only when a logic.loop node is part of the cycle.
    loop_ids = {node.id for node in workflow.nodes if node.type == "logic.loop"}
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node_id: str, stack: list[str]) -> None:
        visiting.add(node_id)
        stack.append(node_id)
        for nxt in graph[node_id]:
            if nxt in visiting:
                cycle = stack[stack.index(nxt) :]
                if not any(item in loop_ids for item in cycle):
                    errors.append("Cycles require a Loop node")
            elif nxt not in visited:
                dfs(nxt, stack)
        stack.pop()
        visiting.remove(node_id)
        visited.add(node_id)

    for node in workflow.nodes:
        if node.id not in visited:
            dfs(node.id, [])

    if errors:
        raise WorkflowValidationError(errors)
    return workflow


def topological_nodes(workflow: WorkflowDefinition) -> list[str]:
    indegree = {node.id: 0 for node in workflow.nodes}
    graph: dict[str, list[str]] = defaultdict(list)
    for connection in workflow.connections:
        graph[connection.source].append(connection.target)
        indegree[connection.target] += 1
    positions = {node.id: (node.position.y, node.position.x) for node in workflow.nodes}
    ready = deque(sorted([node_id for node_id, degree in indegree.items() if degree == 0], key=lambda i: positions[i]))
    order: list[str] = []
    seen_edges = 0
    while ready:
        current = ready.popleft()
        order.append(current)
        for nxt in graph[current]:
            indegree[nxt] -= 1
            seen_edges += 1
            if indegree[nxt] == 0:
                ready.append(nxt)
        ready = deque(sorted(ready, key=lambda i: positions[i]))
    if len(order) != len(workflow.nodes):
        # Cycle remains; append remaining loop-related nodes in stable order.
        remaining = [node.id for node in workflow.nodes if node.id not in order]
        remaining.sort(key=lambda i: positions[i])
        order.extend(remaining)
    return order
