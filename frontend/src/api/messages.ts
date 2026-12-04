import { ApiError } from "./client";

export function messagesOf(err: unknown, fallback: string): string[] {
  return err instanceof ApiError ? err.messages : [fallback];
}
