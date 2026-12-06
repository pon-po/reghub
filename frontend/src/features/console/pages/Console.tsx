import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, RefreshCw, Terminal } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Badge, StatusDot } from "@/shared/ui/badge";
import { Progress } from "@/shared/ui/progress";
import { Console } from "@/components/console/Console";
import { KillButton, StopButton } from "@/components/tasks/StopButton";
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import { api, type Task, type TaskStatus } from "@/shared/lib/api";
import { useTaskStream } from "@/shared/lib/useTaskStream";
import { cn, formatDateTime } from "@/shared/lib/utils";

const TERMINAL: string[] = ["done", "failed", "stopped", "cancelled", "killed"];

const STATUS_VARIANT: Record<
  string,
  "success" | "default" | "warning" | "destructive" | "outline"
> = {
  queued: "warning",
  running: "default",
  cancelling: "warning",
  cancelled: "outline",
  killed: "destructive",
  done: "success",
  failed: "destructive",
  stopped: "outline",
};

/**
 * The task console: one run, its progress, its stop control and its log.
 *
 * Everything that moves comes from the task's SSE stream, so the Stop button
 * switches to "Останавливается…" the moment the row changes state instead of
 * waiting for the next poll.
 */
export function ConsolePage({
  taskId,
  onBack,
}: {
  taskId: string;
  onBack: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [task, setTask] = useState<Task | null>(null);

  const load = useCallback(async () => {
    try {
      setTask(await api.task(taskId));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    }
  }, [taskId, t, toast]);

  useEffect(() => {
    load();
    const timer = window.setInterval(() => {
      setTask((prev) => {
        if (prev && TERMINAL.includes(prev.status)) return prev;
        void load();
        return prev;
      });
    }, 3000);
    return () => window.clearInterval(timer);
  }, [load]);

  const { events, status, connected, killHint } = useTaskStream(taskId, true);

  const current = (status.status as TaskStatus | undefined) ?? task?.status;
  const cancelled = current === "cancelled" || current === "killed";
  const finished = current ? TERMINAL.includes(current) : false;
  const total = status.count ?? task?.count ?? 0;
  const success = status.success_count ?? task?.success_count ?? 0;
  const failed = status.fail_count ?? task?.fail_count ?? 0;
  const progress = total ? Math.min(100, (success / total) * 100) : 0;

  const badge = useMemo(() => {
    if (!current) return null;
    if (cancelled) {
      return (
        <Badge variant="outline" className="gap-1">
          <StatusDot variant="outline" />
          {t("state.cancelled")}
        </Badge>
      );
    }
    return (
      <Badge variant={STATUS_VARIANT[current] ?? "outline"}>
        {t(`state.${current}`)}
      </Badge>
    );
  }, [cancelled, current, t]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" size="icon-sm" onClick={onBack} title={t("common.back")}>
          <ArrowLeft className="h-3.5 w-3.5" />
        </Button>
        <span className="font-mono text-[13px]">{taskId}</span>
        {badge}
        <span className="text-[11px] text-muted-foreground">
          {task?.provider ?? ""}
        </span>
        <div className="ml-auto flex items-center gap-2">
          <span className="text-[10.5px] text-muted-foreground">
            {connected ? t("queue.live") : t("queue.offline")}
          </span>
          <Button variant="outline" size="icon-sm" onClick={load}>
            <RefreshCw className="h-3 w-3" />
          </Button>
        </div>
      </div>

      <Card>
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
            <Terminal className="h-3 w-3" />
            {t("console.title")}
          </CardTitle>
          {task && (
            <span className="text-[10.5px] text-muted-foreground">
              {t("queue.created")} {formatDateTime(task.created_at)}
              {task.finished_at
                ? ` · ${t("console.finished")} ${formatDateTime(task.finished_at)}`
                : ""}
            </span>
          )}
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center gap-3">
            <div className="min-w-0 flex-1">
              <div className="mb-1 flex items-center justify-between text-[10px] uppercase tracking-wider text-muted-foreground">
                <span>
                  {t("queue.progress")} · {success}/{total}
                  {failed ? ` · ${t("queue.failed")} ${failed}` : ""}
                </span>
                <span className="font-mono">{progress.toFixed(0)}%</span>
              </div>
              <Progress value={progress} />
            </div>
            {!cancelled && (
              <StopButton taskId={taskId} status={current ?? "queued"} onSettled={load} />
            )}
            {killHint && current === "cancelling" && (
              <KillButton taskId={taskId} onSettled={load} />
            )}
          </div>

          {task?.error && (
            <p
              className={cn(
                "rounded-md border px-2.5 py-1.5 text-[11px]",
                finished && current !== "done"
                  ? "border-warning/30 bg-warning/10 text-warning"
                  : "border-destructive/30 bg-destructive/10 text-destructive",
              )}
            >
              {task.error}
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardContent className="p-3">
          <Console
            events={events}
            connected={connected}
            rows={420}
            emptyLabel={t("queue.emptyFeed")}
          />
        </CardContent>
      </Card>
    </div>
  );
}