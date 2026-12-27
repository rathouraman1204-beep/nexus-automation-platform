import { Handle, Position, type NodeProps } from "@xyflow/react";

export function NexusNode({ data, selected }: NodeProps) {
  const outputs = (data.outputs as string[]) || ["main"];
  return (
    <div className={`nexus-node ${selected ? "selected" : ""}`}>
      <Handle type="target" position={Position.Left} id="main" />
      <div className="kind">{String(data.category || "node")}</div>
      <strong>{String(data.label)}</strong>
      <div className="muted" style={{ fontSize: 12 }}>{String(data.type)}</div>
      {outputs.map((handle, index) => (
        <Handle
          key={handle}
          type="source"
          position={Position.Right}
          id={handle}
          style={{ top: `${((index + 1) / (outputs.length + 1)) * 100}%` }}
        />
      ))}
    </div>
  );
}
