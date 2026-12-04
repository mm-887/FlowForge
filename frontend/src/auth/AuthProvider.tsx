import { ClerkProvider, useAuth } from "@clerk/react";
import { useEffect } from "react";
import type { ReactNode } from "react";
import { useNavigate } from "react-router";
import { setTokenGetter } from "../api/client";

/*
 * Everything Clerk needs, in one place:
 *
 *  - ClerkProvider: the session state for the whole app. It reads the
 *    publishable key from VITE_CLERK_PUBLISHABLE_KEY (frontend/.env.local).
 *  - routerPush / routerReplace: Clerk's own buttons navigate through React
 *    Router, so a sign-in does not reload the page.
 *  - TokenBridge: hands the session token to the API client, which sends it
 *    as "Authorization: Bearer ..." on every /api request.
 *
 * Must be rendered inside <BrowserRouter> (it calls useNavigate).
 */
export default function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  return (
    <ClerkProvider
      routerPush={(to) => navigate(to)}
      routerReplace={(to) => navigate(to, { replace: true })}
      afterSignOutUrl="/sign-in"
    >
      <TokenBridge />
      {children}
    </ClerkProvider>
  );
}

/** Installs Clerk's getToken into the API client. Renders nothing. */
function TokenBridge() {
  const { getToken } = useAuth();
  useEffect(() => {
    // getToken() returns a short-lived JWT and refreshes it when needed, so ask
    // for it on every request instead of caching it.
    setTokenGetter(() => getToken());
    return () => setTokenGetter(null);
  }, [getToken]);
  return null;
}
