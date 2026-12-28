export type Workspace = { id: string; name: string; slug: string; role: string; settings?: Record<string, unknown> };
export type User = { id: string; email: string; displayName: string };

export type WorkflowNode = {
  id: string;
  type: string;
  name: string;
  position: { x: number; y: number };
  parameters: Record<string, unknown>;
  credentialId?: string | null;
};

export type WorkflowConnection = {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string;
  targetHandle?: string;
};

export type WorkflowDefinition = {
  schema: "nexus.workflow";
  schemaVersion: 1;
  name: string;
  nodes: WorkflowNode[];
  connections: WorkflowConnection[];
  settings: { timezone?: string; timeoutSeconds?: number; maxLoopIterations?: number };
};

export type Workflow = {
  id: string;
  name: string;
  description: string;
  status: string;
  definition: WorkflowDefinition | null;
  updatedAt: string;
};

export type WorkflowTriggers = {
  webhook: { url: string; active: boolean; hasSecret: boolean; secretHint: string } | null;
  event: { url: string; active: boolean } | null;
};

export type NodeCatalogItem = {
  type: string;
  name: string;
  category: string;
  description: string;
  parametersSchema: { properties?: Record<string, { type?: string }>; required?: string[] };
  outputs: string[];
  credentialType?: string | null;
};
