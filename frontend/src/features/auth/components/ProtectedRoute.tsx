import { useEffect, type ReactNode } from "react";
import { useAuth } from "@/features/auth/hooks/useAuth";

/**
 * Renders the shell only after the stored session has been confirmed, and
 * sends the browser to `/login` when it has not.
 */
export function ProtectedRoute({
  children,
}: {
  children: (username: string) => ReactNode;
}) {
  const { phase, username } = useAuth();

  useEffect(() => {
    if (phase === "redirecting") location.replace("/login");
  }, [phase]);

  if (phase === "ready") return <>{children(username)}</>;
  return (
    <div className="grid min-h-screen place-items-center bg-background">
      <span className="h-6 w-6 animate-spin rounded-full border-2 border-primary/30 border-t-primary" />
    </div>
  );
}
