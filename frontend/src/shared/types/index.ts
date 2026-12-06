// Shared API/domain types. `shared/lib/api.ts` re-exports them so feature code
// keeps importing from a single place.

export type TaskStatus =
  | "queued"
  | "running"
  | "cancelling"
  | "cancelled"
  | "killed"
  | "done"
  | "failed"
  | "stopped";

export type Task = {
  id: string;
  provider: string;
  count: number;
  status: TaskStatus;
  created_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  success_count: number;
  fail_count: number;
  error?: string | null;
  stop_requested: number;
  cancel_requested_at?: number | null;
  worker_pid?: number | null;
  options?: Record<string, unknown>;
};

export type TaskEvent = {
  id: number;
  task_id: string;
  ts: number;
  level: string;
  step: string;
  msg: string;
  data: Record<string, unknown>;
};

export type KeyVerdict = "valid" | "invalid" | "transport_error" | null;

export type Account = {
  n: number;
  api_key: string;
  email: string;
  password: string;
  line: string;
  provider: string;
  key_valid: KeyVerdict;
  tg_sent: boolean;
};

export type ProxyStatus = "unknown" | "alive" | "dead" | "blocked";

export type Proxy = {
  id?: number;
  host_port: string;
  host?: string;
  port?: number;
  scheme: string;
  protocol?: string;
  source?: string;
  status: ProxyStatus;
  latency: number | null;
  latency_ms?: number | null;
  country: string;
  ip: string;
  uses: number;
  fail_count?: number;
  last_checked: number | null;
  last_used?: number | null;
  added_at?: number | null;
  error: string;
};

export type ProxyStats = {
  total: number;
  alive: number;
  dead: number;
  unknown: number;
  blocked: number;
  avg_latency_ms: number | null;
  by_source: { source: string; total: number; alive: number }[];
  series?: { day: number; alive: number }[];
};

export type ProxySourceInfo = {
  name: string;
  enabled: boolean;
  kind: string;
  description: string;
  available: boolean;
};

/** Widget payloads differ by `kind`; the renderer casts to a concrete shape. */
export type WidgetData = Record<string, unknown>;

export type Widget = {
  id: string;
  title: string;
  kind: "stat" | "chart" | "list" | "tasks" | "worker" | "gauges" | "log";
  data: WidgetData;
};

export type Dashboard = {
  widgets: Widget[];
  provider_status: {
    slug: string;
    label: string;
    enabled: boolean;
    prepared: boolean;
    tg_sent: number;
  };
};

export type Provider = {
  slug: string;
  display_name: string;
  base_url: string;
  model: string;
  needs_proxy: boolean;
  needs_email: boolean;
  enabled: boolean;
  prepared: boolean;
  warning: string;
  reasons: string[];
};

export type SettingsPayload = {
  config: Record<string, unknown>;
  providers: Provider[];
};
