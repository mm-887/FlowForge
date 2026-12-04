import { Handle, Position } from "@xyflow/react";
import type { NodeProps } from "@xyflow/react";
import { BLOCKS } from "./constants";
import type { FlowNode, NodeConfig, NodeType } from "../workflow/types";

const LABELS = Object.fromEntries(
  BLOCKS.map((block) => [block.type, block.label]),
) as Record<NodeType, string>;

function summarize(type: NodeType, config: NodeConfig): string {
  switch (type) {
    case "schedule_trigger":
      return `${config.time ?? ""} ${config.repeat ?? ""}`.trim();
    case "http_request":
      return `${config.method ?? "GET"} ${config.url ?? ""}`.trim();
    case "condition":
      return `${config.left ?? ""} ${config.operator ?? ""} ${config.right ?? ""}`.trim();
    case "send_message":
      return String(config.message ?? "");
    case "agent":
      return String(config.prompt ?? "");
  }
}

function NodeBody({ type, config }: { type: NodeType; config: NodeConfig }) {
  return (
    <>
      <div className="node-title">{LABELS[type]}</div>
      <div className="node-sub">
        {summarize(type, config) || "not configured"}
      </div>
    </>
  );
}

export function BlockNode({ data, type }: NodeProps<FlowNode>) {
  return (
    <div className="node">
      <Handle type="target" position={Position.Left} />
      <NodeBody type={type} config={data.config} />
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

export function TriggerNode({ data, type }: NodeProps<FlowNode>) {
  return (
    <div className="node">
      <NodeBody type={type} config={data.config} />
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

export function ConditionNode({ data, type }: NodeProps<FlowNode>) {
  return (
    <div className="node">
      <Handle type="target" position={Position.Left} />
      <NodeBody type={type} config={data.config} />

      <Handle
        type="source"
        position={Position.Right}
        id="true"
        style={{ top: "30%" }}
      />
      <span
        className="handle-label"
        style={{ top: "30%", transform: "translateY(-50%)" }}
      >
        true
      </span>

      <Handle
        type="source"
        position={Position.Right}
        id="false"
        style={{ top: "70%" }}
      />
      <span
        className="handle-label"
        style={{ top: "70%", transform: "translateY(-50%)" }}
      >
        false
      </span>
    </div>
  );
}
