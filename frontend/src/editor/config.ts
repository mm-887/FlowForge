import type { FlowNode, NodeConfig } from "../workflow/types";
const DECIMAL = /^-?\d+(\.\d+)?$/;

export function parseOperand(text: string): string | number | boolean {
  const trimmed = text.trim();
  if (trimmed === "true") return true;
  if (trimmed === "false") return false;
  if (DECIMAL.test(trimmed)) return Number(trimmed);
  return text;
}

export function updateNodeConfig(
  nodes: FlowNode[],
  id: string,
  patch: NodeConfig,
): FlowNode[] {
  return nodes.map((node) =>
    node.id !== id
      ? node
      : {
          ...node,
          data: { ...node.data, config: { ...node.data.config, ...patch } },
        },
  );
}

export type RetryConfig = { max_attempts: number; delay_sec: number };

export const RETRY_LIMITS = { minAttempts: 1, maxAttempts: 10 };

export function withRetry(
  current: unknown,
  patch: Partial<RetryConfig>,
): RetryConfig {
  const base =
    typeof current === "object" && current !== null
      ? (current as Partial<RetryConfig>)
      : {};
  const merged = { max_attempts: 1, delay_sec: 1, ...base, ...patch };
  return {
    max_attempts: Math.min(
      RETRY_LIMITS.maxAttempts,
      Math.max(
        RETRY_LIMITS.minAttempts,
        Math.round(Number(merged.max_attempts)),
      ),
    ),
    delay_sec: Math.max(0, Number(merged.delay_sec)),
  };
}
