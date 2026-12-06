import { motion } from "framer-motion";
import {
  ArrowUpRight,
  CircleSlash,
  Cpu,
  HardDrive,
  MemoryStick,
  Server,
  Terminal,
} from "lucide-react";
import { Badge, StatusDot } from "@/shared/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Progress } from "@/shared/ui/progress";
import { StopButton } from "@/components/tasks/StopButton";
import { useI18n } from "@/shared/lib/i18n";
import { cn, formatNumber, formatTime, timeAgo } from "@/shared/lib/utils";
import type { Widget } from "@/shared/lib/api";

const STATUS_VARIANT: Record<string, "success" | "default" | "warning" | "destructive" | "outline"> = {
  running: "default",
  queued: "warning",
  done: "success",
  failed: "destructive",
  stopped: "outline",
};

export function StatCard({ widget }: { widget: Widget }) {
  const { t } = useI18n();
  const data = widget.data as {
    value: number;
    label?: string;
    suffix?: string;
  };
  const decimals = widget.id === "success_rate" ? 1 : 0;
  return (
    <Card className="group relative overflow-hidden">
      <div className="pointer-events-none absolute -right-6 -top-8 h-24 w-24 rounded-full bg-primary/10 blur-2xl transition-opacity group-hover:opacity-80" />
      <CardHeader className="pb-1">
        <CardTitle className="flex items-center justify-between text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
          {t(`widget.${widget.id}`)}
          <ArrowUpRight className="h-3.5 w-3.5 opacity-0 transition-opacity group-hover:opacity-60" />
        </CardTitle>
      </CardHeader>
      <CardContent>
        <p className="font-mono text-[26px] font-semibold leading-none tracking-tight">
          {formatNumber(data.value ?? 0, decimals)}
          {data.suffix && (
            <span className="ml-0.5 text-sm text-muted-foreground">
              {data.suffix}
            </span>
          )}
        </p>
        <p className="mt-2 truncate text-[11px] text-muted-foreground">
          {data.label ?? ""}
        </p>
      </CardContent>
    </Card>
  );
}

export function ActivityCard({ widget }: { widget: Widget }) {
  const { t } = useI18n();
  const series = (widget.data.series ?? []) as { day: number; count: number }[];
  const max = Math.max(1, ...series.map((point) => point.count));
  const bars = series.length ? [...series].reverse() : [];
  const total = series.reduce((sum, point) => sum + point.count, 0);

  return (
    <Card className="col-span-2">
      <CardHeader className="flex-row items-center justify-between pb-0">
        <CardTitle className="text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
          {t("widget.activity")}
        </CardTitle>
        <span className="font-mono text-[10px] text-muted-foreground">
          7d
        </span>
      </CardHeader>
      <CardContent className="pt-4">
        {total === 0 ? (
          <div className="relative flex h-[128px] flex-col items-center justify-center">
            <div className="pointer-events-none absolute inset-0 flex flex-col justify-between opacity-40">
              {[0, 1, 2, 3].map((line) => (
                <span key={line} className="h-px w-full bg-border/70" />
              ))}
            </div>
            <p className="relative text-[11px] text-muted-foreground">
              {t("widget.activityEmpty")}
            </p>
          </div>
        ) : (
          <div className="flex h-[128px] items-end gap-2">
          {bars.map((point, index) => {
            const height = Math.max(4, (point.count / max) * 100);
            const isToday = index === bars.length - 1;
            return (
              <div
                key={`${point.day}-${index}`}
                className="group flex flex-1 flex-col items-center justify-end gap-1.5"
              >
                <span className="font-mono text-[10px] text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100">
                  {point.count}
                </span>
                <motion.div
                  initial={{ height: 0 }}
                  animate={{ height: `${height}%` }}
                  transition={{
                    delay: index * 0.04,
                    type: "spring",
                    stiffness: 220,
                    damping: 26,
                  }}
                  className={cn(
                    "w-full rounded-t-sm",
                    isToday
                      ? "bg-primary"
                      : "bg-primary/25 group-hover:bg-primary/45",
                  )}
                  style={{ minHeight: 4 }}
                />
                <span className="text-[9px] text-muted-foreground/70">
                  {point.day === 0 ? "now" : `-${point.day}d`}
                </span>
              </div>
            );
          })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function RecentCard({ widget }: { widget: Widget }) {
  const { t } = useI18n();
  const items = (widget.data.items ?? []) as {
    n: number;
    email: string;
    key: string;
    state: string | null;
  }[];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
          {t("widget.recent")}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {items.length === 0 && (
          <p className="py-6 text-center text-[11px] text-muted-foreground">
            {t("common.empty")}
          </p>
        )}
        {items.map((item) => (
          <div
            key={item.n}
            className="flex items-center justify-between gap-2 border-b border-border/60 pb-1.5 last:border-0 last:pb-0"
          >
            <div className="min-w-0">
              <p className="truncate text-[12px] leading-tight">{item.email}</p>
              <p className="truncate font-mono text-[10px] text-muted-foreground">
                #{item.n} · {item.key}
              </p>
            </div>
            <Badge
              variant={
                item.state === "valid"
                  ? "success"
                  : item.state === "invalid"
                    ? "destructive"
                    : "outline"
              }
            >
              {item.state ? t(`state.${item.state}`) : "—"}
            </Badge>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

export function TaskQueueCard({
  widget,
  onStopTask,
  onOpenConsole,
}: {
  widget: Widget;
  onStopTask?: (id: string) => void;
  onOpenConsole?: (id: string) => void;
}) {
  const { t } = useI18n();
  const items = (widget.data.items ?? []) as {
    id: string;
    status: string;
    count: number;
    success: number;
    fail: number;
  }[];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
          {t("widget.task_queue")}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {items.length === 0 && (
          <p className="py-6 text-center text-[11px] text-muted-foreground">
            {t("queue.empty")}
          </p>
        )}
        {items.map((task) => (
          <div key={task.id} className="flex items-center gap-2">
            <StatusDot
              variant={
                task.status === "running"
                  ? "default"
                  : task.status === "queued" || task.status === "cancelling"
                    ? "warning"
                    : task.status === "done"
                      ? "success"
                      : task.status === "failed" || task.status === "killed"
                        ? "destructive"
                        : "outline"
              }
              pulse={task.status === "running"}
            />
            <button
              type="button"
              onClick={() => onOpenConsole?.(task.id)}
              className="font-mono text-[11px] text-muted-foreground hover:text-foreground"
            >
              {task.id}
            </button>
            <Badge variant={STATUS_VARIANT[task.status] ?? "outline"}>
              {t(`state.${task.status}`)}
            </Badge>
            <span className="ml-auto font-mono text-[10px] text-muted-foreground">
              {task.success}/{task.count}
            </span>
            {(task.status === "running" || task.status === "queued") &&
              onStopTask && (
                <StopButton
                  taskId={task.id}
                  status={task.status}
                  size="icon-sm"
                  onSettled={() => onStopTask(task.id)}
                />
              )}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

export function WorkerCard({
  widget,
  onStopTask,
  onOpenConsole,
}: {
  widget: Widget;
  onStopTask?: (id: string) => void;
  onOpenConsole?: (id: string) => void;
}) {
  const { t } = useI18n();
  const data = widget.data as {
    status: string;
    pid: number | null;
    heartbeat_age: number | null;
    current_task: string | null;
    current_task_status?: string;
    current_task_count?: number;
    current_task_success?: number;
    current_step: string;
    current_proxy: string;
  };
  const alive = data.status !== "offline";
  const running = Boolean(data.current_task);
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle className="text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
          {t("widget.worker")}
        </CardTitle>
        <Badge variant={alive ? "success" : "outline"}>
          <StatusDot variant={alive ? "success" : "outline"} pulse={alive} />
          {alive ? t(`state.${data.status}`) : t("state.offline")}
        </Badge>
      </CardHeader>
      <CardContent className="space-y-2 text-[12px]">
        <Row label="pid" value={data.pid ? String(data.pid) : "—"} mono />
        <Row
          label="heartbeat"
          value={
            data.heartbeat_age !== null
              ? `${data.heartbeat_age.toFixed(1)}s`
              : "—"
          }
          mono
        />
        <Row label="task" value={data.current_task ?? "—"} mono />
        <Row label="step" value={data.current_step || "—"} mono />
        <Row
          label="proxy"
          value={data.current_proxy || "—"}
          mono
          truncate
        />
        {running && data.current_task && (
          <div className="flex items-center justify-between gap-2 border-t border-border/60 pt-2">
            <div className="min-w-0">
              <p className="font-mono text-[10.5px] text-muted-foreground">
                {data.current_task_status
                  ? t(`state.${data.current_task_status}`)
                  : t("state.running")}
                {data.current_task_count
                  ? ` · ${data.current_task_success ?? 0}/${data.current_task_count}`
                  : ""}
              </p>
              {onOpenConsole && (
                <button
                  type="button"
                  onClick={() => onOpenConsole(data.current_task as string)}
                  className="mt-0.5 text-[10.5px] text-primary hover:underline"
                >
                  {t("queue.openConsole")}
                </button>
              )}
            </div>
            <StopButton
              taskId={data.current_task}
              status={data.current_task_status || "running"}
              size="sm"
              onSettled={() => onStopTask?.(data.current_task as string)}
            />
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function Row({
  label,
  value,
  mono,
  truncate,
}: {
  label: string;
  value: string;
  mono?: boolean;
  truncate?: boolean;
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-[10px] uppercase tracking-wider text-muted-foreground/70">
        {label}
      </span>
      <span
        className={cn(
          "text-[11px]",
          mono && "font-mono",
          truncate && "max-w-[60%] truncate",
        )}
        title={value}
      >
        {value}
      </span>
    </div>
  );
}

export function GaugesCard({ widget }: { widget: Widget }) {
  const { t } = useI18n();
  const data = widget.data as {
    cpu_percent: number;
    memory_percent: number;
    disk_percent: number;
    python: string;
    platform: string;
  };
  const gauges = [
    { icon: Cpu, label: "cpu", value: data.cpu_percent },
    { icon: MemoryStick, label: "mem", value: data.memory_percent },
    { icon: HardDrive, label: "disk", value: data.disk_percent },
  ];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
          {t("widget.system")}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {gauges.map((gauge) => {
          const Icon = gauge.icon;
          return (
            <div key={gauge.label} className="space-y-1">
              <div className="flex items-center justify-between text-[11px]">
                <span className="flex items-center gap-1.5 text-muted-foreground">
                  <Icon className="h-3 w-3" /> {gauge.label}
                </span>
                <span className="font-mono">
                  {gauge.value.toFixed(1)}%
                </span>
              </div>
              <Progress value={gauge.value} />
            </div>
          );
        })}
        <div className="flex items-center justify-between border-t border-border/70 pt-2 font-mono text-[10px] text-muted-foreground">
          <span className="flex items-center gap-1">
            <Server className="h-3 w-3" /> py {data.python}
          </span>
          <span className="truncate">{data.platform}</span>
        </div>
      </CardContent>
    </Card>
  );
}

export function LogCard({ widget }: { widget: Widget }) {
  const { t } = useI18n();
  const items = (widget.data.items ?? []) as {
    ts: number;
    level: string;
    message: string;
  }[];
  return (
    <Card className="col-span-2">
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
          <Terminal className="h-3 w-3" /> {t("dashboard.console")}
        </CardTitle>
        <span className="font-mono text-[10px] text-muted-foreground">
          {items.length} lines
        </span>
      </CardHeader>
      <CardContent>
        <div className="max-h-[168px] overflow-y-auto rounded-md bg-panel/70 p-2 font-mono text-[10.5px] leading-relaxed">
          {items.length === 0 && (
            <p className="text-muted-foreground/60">{t("logs.empty")}</p>
          )}
          {items
            .slice()
            .reverse()
            .map((line, index) => (
              <div key={`${line.ts}-${index}`} className="flex gap-2">
                <span className="shrink-0 text-muted-foreground/50">
                  {formatTime(line.ts)}
                </span>
                <span
                  className={cn(
                    "shrink-0 uppercase",
                    line.level === "error"
                      ? "text-destructive"
                      : line.level === "warn"
                        ? "text-warning"
                        : "text-primary/70",
                  )}
                >
                  {line.level.slice(0, 4)}
                </span>
                <span className="truncate text-muted-foreground">
                  {line.message}
                </span>
              </div>
            ))}
        </div>
      </CardContent>
    </Card>
  );
}

export function WidgetRenderer({
  widget,
  onStopTask,
  onOpenConsole,
}: {
  widget: Widget;
  onStopTask?: (id: string) => void;
  onOpenConsole?: (id: string) => void;
}) {
  switch (widget.kind) {
    case "stat":
      return <StatCard widget={widget} />;
    case "chart":
      return <ActivityCard widget={widget} />;
    case "list":
      return <RecentCard widget={widget} />;
    case "tasks":
      return (
        <TaskQueueCard
          widget={widget}
          onStopTask={onStopTask}
          onOpenConsole={onOpenConsole}
        />
      );
    case "worker":
      return (
        <WorkerCard
          widget={widget}
          onStopTask={onStopTask}
          onOpenConsole={onOpenConsole}
        />
      );
    case "gauges":
      return <GaugesCard widget={widget} />;
    case "log":
      return <LogCard widget={widget} />;
    default:
      return (
        <Card>
          <CardContent className="flex items-center gap-2 py-8 text-xs text-muted-foreground">
            <CircleSlash className="h-3.5 w-3.5" /> {widget.kind}
          </CardContent>
        </Card>
      );
  }
}

export function LastSeen({ ts }: { ts: number | null }) {
  return (
    <span className="font-mono text-[10px] text-muted-foreground">
      {ts ? timeAgo(ts) : "—"}
    </span>
  );
}