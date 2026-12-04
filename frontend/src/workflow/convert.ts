import type {
  FlowEdge,
  FlowNode,
  Workflow,
  WorkflowEdge,
  WorkflowNode,
} from "./types";

export function toWorkflow(
  name: string,
  nodes: FlowNode[],
  edges: FlowEdge[],
): Workflow {
  const outNodes: WorkflowNode[] = nodes.map((node) => ({
    id: node.id,
    type: node.type as WorkflowNode["type"],
    position: { x: node.position.x, y: node.position.y },
    config: node.data.config,
  }));

  const outEdges: WorkflowEdge[] = edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    ...(typeof edge.sourceHandle === "string"
      ? { sourceHandle: edge.sourceHandle }
      : {}),
  }));

  return { version: 1, name, nodes: outNodes, edges: outEdges };
}

export function fromWorkflow(workflow: Workflow): {
  name: string;
  nodes: FlowNode[];
  edges: FlowEdge[];
} {
  const nodes: FlowNode[] = workflow.nodes.map((node) => ({
    id: node.id,
    type: node.type,
    position: { x: node.position.x, y: node.position.y },
    data: { config: node.config },
  }));

  const edges: FlowEdge[] = workflow.edges.map((edge) => ({
    id: edge.id,
    source: edge.source,
    target: edge.target,
    ...(edge.sourceHandle !== undefined
      ? { sourceHandle: edge.sourceHandle }
      : {}),
  }));

  return { name: workflow.name, nodes, edges };
}
