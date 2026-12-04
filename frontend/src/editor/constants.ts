import type { NodeType } from "../workflow/types";

export const DRAG_MIME = "application/flowforge-node";

export type Block = {
  type: NodeType;
  label: string;
  hint: string;
  disabled?: boolean;
};

export const BLOCKS: Block[] = [
  {
    type: "schedule_trigger",
    label: "Schedule Trigger",
    hint: "Starts the workflow",
  },
  { type: "http_request", label: "HTTP Request", hint: "Call a URL" },
  { type: "condition", label: "Condition", hint: "Branch on true / false" },
  { type: "send_message", label: "Send Message", hint: "Notify someone" },
  { type: "agent", label: "Agent", hint: "Coming soon", disabled: true },
];
