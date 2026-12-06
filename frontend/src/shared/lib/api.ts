// Typed API client. The dev server proxies /api to the FastAPI process.

import type {
  Account,
  Dashboard,
  Provider,
  Proxy,
  ProxySourceInfo,
  ProxyStats,
  SettingsPayload,
  Task,
  TaskEvent,
  TaskStatus,
  Widget,
} from "@/shared/types";
import { TOKEN_KEY } from "@/shared/config/app";

export type {
  Account,
  Dashboard,
  Provider,
  Proxy,
  ProxySourceInfo,
  ProxyStats,
  SettingsPayload,
  Task,
  TaskEvent,
  TaskStatus,
  Widget,
};

const BASE = import.meta.env.VITE_API_URL ?? "";
export const tokenKey = TOKEN_KEY;

export class ApiError extends Error {
  constructor(
    public status: number,
    detail: string,
  ) {
    super(detail);
  }
}

async function request<T>(
  path: string,
  init?: RequestInit & { json?: unknown },
): Promise<T> {
  const { json, ...rest } = init ?? {};
  const token = localStorage.getItem(tokenKey);
  const res = await fetch(`${BASE}${path}`, {
    ...rest,
    credentials: "include",
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(json ? { "Content-Type": "application/json" } : {}),
      ...(rest.headers ?? {}),
    },
    body: json ? JSON.stringify(json) : rest.body,
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      detail = body.detail ?? body.error ?? detail;
    } catch {
      /* keep the status line */
    }
    // A stale token should not leave the shell polling a closed API.  Compare
    // against the token this request used so a fresh login is not wiped.
    if (
      res.status === 401 &&
      path !== "/api/auth/login" &&
      localStorage.getItem(tokenKey) === token
    ) {
      localStorage.removeItem(tokenKey);
      if (location.pathname !== "/login" && path !== "/api/auth/logout") {
        location.replace("/login");
      }
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  login: (username: string, password: string) =>
    request<{ token: string; user: { username: string } }>("/api/auth/login", {
      method: "POST",
      json: { username, password },
    }),
  telegramLogin: (initData: string) =>
    request<{ token: string; user: { username: string } }>(
      "/api/auth/telegram",
      { method: "POST", json: { init_data: initData } },
    ),
  me: () => request<{ username: string }>("/api/auth/me"),
  logout: () =>
    request<{ ok: boolean }>("/api/auth/logout", { method: "POST" }),
  health: () => request<{ ok: boolean; version: string }>("/api/health"),
  dashboard: () => request<Dashboard>("/api/dashboard"),

  tasks: (limit = 50, status?: string) =>
    request<{ items: Task[]; total: number }>(
      `/api/tasks?limit=${limit}${status ? `&status=${status}` : ""}`,
    ),
  createTask: (payload: Record<string, unknown>) =>
    request<Task>("/api/tasks", { method: "POST", json: payload }),
  task: (id: string) => request<Task>(`/api/tasks/${id}`),
  cancelTask: (id: string) =>
    request<{ status: TaskStatus }>(`/api/tasks/${id}/cancel`, {
      method: "POST",
    }),
  killTask: (id: string) =>
    request<{ status: TaskStatus; pid?: number | null }>(
      `/api/tasks/${id}/kill`,
      { method: "POST" },
    ),
  taskEvents: (id: string, after = 0) =>
    request<{ items: TaskEvent[] }>(`/api/tasks/${id}/events?after=${after}`),

  accounts: (
    params: { limit?: number; offset?: number; q?: string; provider?: string } = {},
  ) => {
    const qs = new URLSearchParams();
    if (params.limit) qs.set("limit", String(params.limit));
    if (params.offset) qs.set("offset", String(params.offset));
    if (params.q) qs.set("q", params.q);
    if (params.provider) qs.set("provider", params.provider);
    return request<{
      items: Account[];
      total: number;
      valid: number;
      invalid: number;
      unchecked: number;
    }>(`/api/accounts?${qs.toString()}`);
  },
  validate: (payload: {
    keys?: string[];
    all?: boolean;
    provider?: string;
  }) =>
    request<{ items: { key: string; state: string }[] }>(
      "/api/accounts/validate",
      { method: "POST", json: payload },
    ),
  exportCsvUrl: (provider = "tokenharbor") =>
    `${BASE}/api/accounts/export.csv?provider=${encodeURIComponent(provider)}`,
  exportJsonUrl: (provider = "tokenharbor") =>
    `${BASE}/api/accounts/export.json?provider=${encodeURIComponent(provider)}`,

  providers: () => request<{ items: Provider[] }>("/api/providers"),
  readiness: (slug: string) =>
    request<{ slug: string; prepared: boolean; reasons: string[] }>(
      `/api/providers/${slug}/readiness`,
    ),

  proxies: (params?: {
    status?: string;
    protocol?: string;
    source?: string;
    limit?: number;
    offset?: number;
  }) => {
    const query = new URLSearchParams();
    if (params?.status) query.set("status", params.status);
    if (params?.protocol) query.set("protocol", params.protocol);
    if (params?.source) query.set("source", params.source);
    if (params?.limit) query.set("limit", String(params.limit));
    if (params?.offset) query.set("offset", String(params.offset));
    const suffix = query.toString();
    return request<{
      items: Proxy[];
      total: number;
      alive: number;
      dead: number;
    }>(`/api/proxies${suffix ? `?${suffix}` : ""}`);
  },
  proxyStats: (days = 7) =>
    request<ProxyStats>(`/api/proxies/stats?days=${days}`),
  proxySources: () => request<ProxySourceInfo[]>("/api/proxies/sources"),
  scrapeProxies: () =>
    request<{ accepted: boolean }>("/api/proxies/scrape", { method: "POST" }),
  validateProxies: (payload: { ids?: number[]; all?: boolean }) =>
    request<{ checked: number; alive: number; dead: number }>(
      "/api/proxies/validate",
      { method: "POST", json: payload },
    ),
  deleteProxy: (id: number) =>
    request<{ removed: number; total: number; alive: number; dead: number }>(
      `/api/proxies/${id}`,
      { method: "DELETE" },
    ),
  deleteProxies: (payload: { ids?: number[]; status?: string } = {}) => {
    const query = new URLSearchParams();
    (payload.ids ?? []).forEach((id) => query.append("ids", String(id)));
    if (payload.status) query.set("status", payload.status);
    const suffix = query.toString();
    return request<{ removed: number; total: number; alive: number; dead: number }>(
      `/api/proxies${suffix ? `?${suffix}` : ""}`,
      { method: "DELETE" },
    );
  },
  addProxies: (lines: string) =>
    request<{ added: number; total: number; alive: number }>("/api/proxies/add", {
      method: "POST",
      json: { lines },
    }),
  checkProxies: (payload: {
    host_ports?: string[];
    all?: boolean;
    timeout_sec?: number;
    budget_sec?: number;
  }) =>
    request<{
      items: {
        host_port: string;
        ok: boolean;
        status?: "alive" | "dead" | "timeout";
        latency?: number;
      }[];
      timed_out?: number;
      total: number;
      alive: number;
      dead: number;
    }>("/api/proxies/check", {
      method: "POST",
      json: payload,
    }),
  buildPool: (limit = 1200) =>
    request<{
      fetched: number;
      inserted: number;
      updated: number;
      alive: number;
    }>(`/api/proxies/build?limit=${limit}`, { method: "POST" }),
  reloadProxies: () =>
    request<{ inserted: number; updated: number; total: number; alive: number; dead: number }>(
      "/api/proxies/reload",
      { method: "POST" },
    ),

  mailTest: (proxy = "") =>
    request<{
      ok: boolean;
      address: string;
      messages: number;
      elapsed: number;
      error: string;
    }>("/api/mail/test", { method: "POST", json: { proxy } }),

  telegramTest: (text = "") =>
    request<{ ok: boolean; error: string; sent_count: number }>(
      "/api/telegram/test",
      { method: "POST", json: { text } },
    ),

  settings: () => request<SettingsPayload>("/api/settings"),
  saveSettings: (config: Record<string, unknown>) =>
    request<SettingsPayload>("/api/settings", {
      method: "PUT",
      json: { config },
    }),
  resetSettings: () =>
    request<SettingsPayload>("/api/settings/reset", { method: "POST" }),
  worker: () =>
    request<{
      status?: string;
      alive: boolean;
      pid?: number | null;
      heartbeat_age?: number | null;
      current_task?: string | null;
      current_step?: string;
      current_proxy?: string;
    }>("/api/worker"),
  startWorker: () =>
    request<{ started: boolean; reason?: string }>("/api/worker/start", {
      method: "POST",
    }),

  system: () =>
    request<{
      python: string;
      platform: string;
      cpu_percent: number;
      memory_percent: number;
      disk_percent: number;
      uptime_sec: number;
      version: string;
    }>("/api/system"),
  logs: (limit = 200) =>
    request<{
      items: { ts: number; level: string; message: string }[];
      total: number;
    }>(`/api/system/logs?limit=${limit}`),
};

export const sseUrl = (path: string) => `${BASE}${path}`;
