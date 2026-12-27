from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class Position(BaseModel):
    x: float = 0
    y: float = 0


class NodeDefinition(BaseModel):
    id: str
    type: str
    name: str
    position: Position = Field(default_factory=Position)
    parameters: dict[str, Any] = Field(default_factory=dict)
    credentialId: Optional[str] = None
    retry: int = 0
    timeoutSeconds: Optional[int] = None


class ConnectionDefinition(BaseModel):
    id: str
    source: str
    target: str
    sourceHandle: str = "main"
    targetHandle: str = "main"


class WorkflowSettings(BaseModel):
    timezone: str = "UTC"
    timeoutSeconds: int = 300
    maxLoopIterations: int = 25
    maxItems: int = 500


class WorkflowDefinition(BaseModel):
    schema_name: Literal["nexus.workflow"] = Field(default="nexus.workflow", alias="schema")
    schemaVersion: Literal[1] = 1
    name: str = "Untitled workflow"
    nodes: list[NodeDefinition] = Field(default_factory=list)
    connections: list[ConnectionDefinition] = Field(default_factory=list)
    settings: WorkflowSettings = Field(default_factory=WorkflowSettings)

    model_config = {"populate_by_name": True}

    @field_validator("nodes")
    @classmethod
    def unique_nodes(cls, nodes: list[NodeDefinition]) -> list[NodeDefinition]:
        ids = [node.id for node in nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("Node ids must be unique")
        return nodes

    def to_document(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True)


def empty_workflow(name: str = "Untitled workflow") -> dict[str, Any]:
    return WorkflowDefinition(
        name=name,
        nodes=[
            NodeDefinition(
                id="trigger",
                type="trigger.manual",
                name="Manual Trigger",
                position=Position(x=80, y=160),
            )
        ],
    ).to_document()
