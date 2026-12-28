from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.engine.schema import WorkflowDefinition, empty_workflow
from app.engine.validator import validate_workflow
from app.db import utcnow
from app.models import Workflow, WorkflowConnection, WorkflowNode, WorkflowVersion


def persist_graph(db: Session, version: WorkflowVersion, definition: dict[str, Any]) -> None:
    db.query(WorkflowNode).filter(WorkflowNode.workflow_version_id == version.id).delete()
    db.query(WorkflowConnection).filter(WorkflowConnection.workflow_version_id == version.id).delete()
    workflow = WorkflowDefinition.model_validate(definition)
    for node in workflow.nodes:
        db.add(
            WorkflowNode(
                workspace_id=version.workspace_id,
                workflow_version_id=version.id,
                node_key=node.id,
                type=node.type,
                name=node.name,
                parameters=node.parameters,
                position=node.position.model_dump(),
                credential_id=UUID(node.credentialId) if node.credentialId else None,
            )
        )
    for connection in workflow.connections:
        db.add(
            WorkflowConnection(
                workspace_id=version.workspace_id,
                workflow_version_id=version.id,
                connection_key=connection.id,
                source_node_key=connection.source,
                source_handle=connection.sourceHandle,
                target_node_key=connection.target,
                target_handle=connection.targetHandle,
            )
        )


def create_workflow(db: Session, *, workspace_id: UUID, user_id: UUID, name: str, description: str = "", definition: dict | None = None) -> Workflow:
    document = definition or empty_workflow(name)
    validate_workflow(document)
    workflow = Workflow(
        workspace_id=workspace_id,
        name=name,
        description=description,
        status="draft",
        created_by=user_id,
    )
    db.add(workflow)
    db.flush()
    version = WorkflowVersion(
        workspace_id=workspace_id,
        workflow_id=workflow.id,
        version_number=1,
        schema_version=1,
        definition=document,
        created_by=user_id,
    )
    db.add(version)
    db.flush()
    persist_graph(db, version, document)
    workflow.draft_version_id = version.id
    db.flush()
    return workflow


def save_draft(db: Session, workflow: Workflow, user_id: UUID, definition: dict[str, Any]) -> WorkflowVersion:
    validate_workflow(definition)
    latest = (
        db.query(WorkflowVersion)
        .filter(WorkflowVersion.workflow_id == workflow.id, WorkflowVersion.workspace_id == workflow.workspace_id)
        .order_by(WorkflowVersion.version_number.desc())
        .first()
    )
    number = (latest.version_number + 1) if latest else 1
    version = WorkflowVersion(
        workspace_id=workflow.workspace_id,
        workflow_id=workflow.id,
        version_number=number,
        schema_version=1,
        definition=definition,
        created_by=user_id,
    )
    db.add(version)
    db.flush()
    persist_graph(db, version, definition)
    workflow.draft_version_id = version.id
    workflow.name = definition.get("name") or workflow.name
    workflow.updated_at = utcnow()
    db.flush()
    return version
