import { RedirectToSignIn, Show } from "@clerk/react";
import type { ReactNode } from "react";

/**
 * Wrap a page in this to make it signed-in only. Signed-out visitors are sent
 * to /sign-in; while Clerk is still loading, neither branch renders, so the
 * page never flashes and no API call goes out without a token.
 */
export default function RequireAuth({ children }: { children: ReactNode }) {
  return (
    <>
      <Show when="signed-in">{children}</Show>
      <Show when="signed-out">
        <RedirectToSignIn />
      </Show>
    </>
  );
}
