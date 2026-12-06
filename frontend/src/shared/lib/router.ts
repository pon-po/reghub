import { useCallback, useEffect, useState } from "react";

export type Page =
  | "dashboard"
  | "accounts"
  | "queue"
  | "console"
  | "providers"
  | "proxies"
  | "logs"
  | "settings";

const PAGES: Page[] = [
  "dashboard",
  "accounts",
  "queue",
  "console",
  "providers",
  "proxies",
  "logs",
  "settings",
];

/** Path shape: `/page` or `/page/param` (the console owns a task id). */
export type Route = { page: Page; param: string | null };

function readRoute(): Route {
  const raw = window.location.pathname.replace(/^\//, "");
  const [head, tail] = raw.split("/");
  if ((PAGES as string[]).includes(head)) {
    return { page: head as Page, param: tail || null };
  }
  return { page: "dashboard", param: null };
}

export function useRoute() {
  const [route, setRoute] = useState<Route>(readRoute);

  useEffect(() => {
    const onChange = () => setRoute(readRoute());
    window.addEventListener("popstate", onChange);
    return () => window.removeEventListener("popstate", onChange);
  }, []);

  const navigate = useCallback((next: Page, param?: string | null) => {
    const target = param ? `${next}/${param}` : next;
    const raw = window.location.pathname.slice(1);
    if (raw === target) {
      setRoute(readRoute());
      return;
    }
    window.history.pushState(null, "", `/${target}`);
    setRoute(readRoute());
  }, []);

  const back = useCallback(() => {
    window.history.length > 1 ? window.history.back() : navigate("queue");
  }, [navigate]);

  return { ...route, navigate, back };
}

export { PAGES };
