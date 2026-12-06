import { useEffect, useState } from "react";
import { api, tokenKey } from "@/shared/lib/api";

export type AuthPhase = "checking" | "ready" | "redirecting";

/**
 * Validates the stored bearer token against `/api/auth/me`.
 *
 * The token itself is kept in localStorage (the contract this panel was built
 * around); the API also accepts the httpOnly cookie for EventSource and
 * download links, which cannot attach an Authorization header.
 */
export function useAuth(): { phase: AuthPhase; username: string } {
  const [phase, setPhase] = useState<AuthPhase>(() =>
    localStorage.getItem(tokenKey) ? "checking" : "redirecting",
  );
  const [username, setUsername] = useState("");

  useEffect(() => {
    if (phase !== "checking") return;
    let alive = true;
    api
      .me()
      .then((me) => {
        if (!alive) return;
        setUsername(me.username);
        setPhase("ready");
      })
      .catch(() => {
        if (!alive) return;
        localStorage.removeItem(tokenKey);
        setPhase("redirecting");
      });
    return () => {
      alive = false;
    };
  }, [phase]);

  return { phase, username };
}
