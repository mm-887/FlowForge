import type { NodeConfig, NodeType } from "../workflow/types";

export const DEFAULT_CONFIG: Record<NodeType, NodeConfig> = {
  schedule_trigger: {
    time: "08:00",
    timezone: "Asia/Kolkata",
    repeat: "daily",
  },
  http_request: { method: "GET", url: "" },
  condition: { left: "", operator: "equals", right: "" },
  send_message: { to: "default", message: "" },
  agent: { prompt: "" },
};
