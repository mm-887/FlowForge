import { BlockNode, ConditionNode, TriggerNode } from "./nodes";

export const nodeTypes = {
  schedule_trigger: TriggerNode,
  http_request: BlockNode,
  condition: ConditionNode,
  send_message: BlockNode,
  agent: BlockNode,
};
