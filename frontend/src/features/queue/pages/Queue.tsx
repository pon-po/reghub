import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ExternalLink,
  ListOrdered,
  Plus,
  RefreshCw,
  RotateCw,
} from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Input } from "@/shared/ui/input";
import { Label } from "@/shared/ui/label";
import { Badge, StatusDot } from "@/shared/ui/badge";
import { Progress } from "@/shared/ui/progress";
import { Select } from "@/shared/ui/select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/shared/ui/dialog";
import { Console } from "@/components/console/Console";
import { KillButton, StopButton } from "@/components/tasks/StopButton";
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import { api, type Provider, type Task, type TaskStatus } from "@/shared/lib/api";
import { describeReason } from "@/shared/lib/reasons";
import { useTaskStream } from "@/shared/lib/useTaskStream";
import { cn, formatDateTime } from "@/shared/lib/utils";

const STATUS_VARIANT = {
  queued: "warning",
  running: "default",
  cancelling: "warning",
  cancelled: "outline",
  killed: "destructive",
  done: "success",
  failed: "destructive",
  stopped: "outline",
} as const;

export function QueuePage({
  reloadKey,
  onOpenConsole,
  preselect,
}: {
  reloadKey: number;
  onOpenConsole?: (id: string) => void;
  /** Provider slug chosen on the Providers screen; opens the dialog with it. */
  preselect?: string | null;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (preselect) setCreating(true);
  }, [preselect]);

  const load = useCallback(async () => {
    try {
      const result = await api.tasks(60);
      setTasks(result.items);
      setSelectedId((prev) => prev ?? result.items[0]?.id ?? null);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setLoading(false);
    }
  }, [t, toast]);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 4000);
    return () => window.clearInterval(timer);
  }, [load, reloadKey]);

  const selected = useMemo(
    () => tasks.find((task) => task.id === selectedId) ?? null,
    [tasks, selectedId],
  );

  const active = selected
    ? selected.status === "running" ||
      selected.status === "queued" ||
      selected.status === "cancelling"
    : false;
  // The feed stays open for finished tasks too: the stream closes itself after
  // the last frame, so history still shows what happened.
  const { events, status, connected, killHint } = useTaskStream(
    selectedId,
    Boolean(selectedId),
  );

  const currentStatus = (status.status as TaskStatus | undefined) ?? selected?.status;
  const cancelled = currentStatus === "cancelled" || currentStatus === "killed";

  const successCount = status.success_count ?? selected?.success_count ?? 0;
  const failCount = status.fail_count ?? selected?.fail_count ?? 0;
  const total = selected?.count ?? 0;
  const progress = total ? Math.min(100, (successCount / total) * 100) : 0;

  return (
    <div className="grid grid-cols-12 gap-3">
      <Card className="col-span-12 lg:col-span-5">
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
            <ListOrdered className="h-3 w-3" />
            {t("queue.title")}
            <span className="ml-1 font-mono text-[10px] normal-case text-muted-foreground/70">
              {tasks.length}
            </span>
          </CardTitle>
          <div className="flex items-center gap-1.5">
            <Button variant="ghost" size="icon-sm" onClick={load}>
              <RotateCw className={cn("h-3 w-3", loading && "animate-spin")} />
            </Button>
            <Button size="sm" onClick={() => setCreating(true)}>
              <Plus className="h-3.5 w-3.5" />
              {t("queue.new")}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="max-h-[calc(100vh-13rem)] space-y-1.5 overflow-y-auto pt-0">
          {tasks.length === 0 && (
            <p className="py-10 text-center text-xs text-muted-foreground">
              {t("queue.empty")}
            </p>
          )}
          {tasks.map((task) => {
            const activeRow = task.id === selectedId;
            const stoppable =
              task.status === "running" ||
              task.status === "queued" ||
              task.status === "cancelling";
            return (
              <div
                key={task.id}
                role="button"
                tabIndex={0}
                onClick={() => setSelectedId(task.id)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    setSelectedId(task.id);
                  }
                }}
                className={cn(
                  "w-full cursor-pointer rounded-md border px-3 py-2 text-left transition-colors",
                  activeRow
                    ? "border-primary/40 bg-primary/[0.07]"
                    : "border-border bg-card/40 hover:bg-secondary/40",
                )}
              >
                <div className="flex items-center gap-2">
                  <StatusDot
                    variant={
                      task.status === "running"
                        ? "default"
                        : task.status === "queued" || task.status === "cancelling"
                          ? "warning"
                          : task.status === "done"
                            ? "success"
                            : task.status === "failed" ||
                                task.status === "killed"
                              ? "destructive"
                              : "outline"
                    }
                    pulse={task.status === "running"}
                  />
                  <span className="font-mono text-[11px]">{task.id}</span>
                  <Badge variant={STATUS_VARIANT[task.status]}>
                    {t(`state.${task.status}`)}
                  </Badge>
                  <span className="ml-auto font-mono text-[10.5px] text-muted-foreground">
                    {task.success_count}/{task.count}
                  </span>
                  {stoppable && (
                    <span
                      onClick={(event) => event.stopPropagation()}
                      className="shrink-0"
                    >
                      <StopButton
                        taskId={task.id}
                        status={task.status}
                        size="icon-sm"
                        onSettled={load}
                      />
                    </span>
                  )}
                </div>
                <div className="mt-1.5 flex items-center justify-between text-[10px] text-muted-foreground">
                  <span>{formatDateTime(task.created_at)}</span>
                  <span className="font-mono">
                    {task.provider} · {task.options?.source as string}
                  </span>
                </div>
              </div>
            );
          })}
        </CardContent>
      </Card>

      <div className="col-span-12 space-y-3 lg:col-span-7">
        {!selected ? (
          <Card>
            <CardContent className="py-16 text-center text-xs text-muted-foreground">
              {t("queue.select")}
            </CardContent>
          </Card>
        ) : (
          <>
            <Card>
              <CardHeader className="flex-row items-start justify-between">
                <div>
                  <CardTitle className="flex items-center gap-2">
                    <span className="font-mono text-[12px]">{selected.id}</span>
                    <Badge variant={STATUS_VARIANT[selected.status]}>
                      {t(`state.${selected.status}`)}
                    </Badge>
                  </CardTitle>
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    {t("queue.created")} {formatDateTime(selected.created_at)}
                    {selected.started_at
                      ? ` · ${t("queue.started")} ${formatDateTime(selected.started_at)}`
                      : ""}
                  </p>
                </div>
                <div className="flex items-center gap-1.5">
                  {onOpenConsole && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => onOpenConsole(selected.id)}
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                      {t("queue.openConsole")}
                    </Button>
                  )}
                  {!cancelled && currentStatus && (
                    <StopButton
                      taskId={selected.id}
                      status={currentStatus}
                      onSettled={load}
                      confirm
                    />
                  )}
                  {killHint && currentStatus === "cancelling" && selected && (
                    <KillButton taskId={selected.id} onSettled={load} />
                  )}
                </div>
              </CardHeader>
              <CardContent className="space-y-3">
                <div className="grid grid-cols-3 gap-2">
                  <Metric label={t("queue.count")} value={String(selected.count)} />
                  <Metric label={t("queue.success")} value={String(successCount)} tone="success" />
                  <Metric label={t("queue.failed")} value={String(failCount)} tone="destructive" />
                </div>
                <div>
                  <div className="mb-1 flex items-center justify-between text-[10px] uppercase tracking-wider text-muted-foreground">
                    <span>{t("queue.progress")}</span>
                    <span className="font-mono">{progress.toFixed(0)}%</span>
                  </div>
                  <Progress value={progress} />
                </div>
                {selected.error && (
                  <p className="rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-1.5 text-[11px] text-destructive">
                    {selected.error}
                  </p>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="flex-row items-center justify-between">
                <CardTitle className="text-[11px] font-medium uppercase tracking-widest text-muted-foreground">
                  {t("queue.console")}
                </CardTitle>
                <div className="flex items-center gap-2">
                  {active && (
                    <span className="flex items-center gap-1 text-[10px] text-primary">
                      <RefreshCw className="h-2.5 w-2.5 animate-spin" />
                      {t("queue.follow")}
                    </span>
                  )}
                  <span className="font-mono text-[10px] text-muted-foreground">
                    {t("queue.events", { n: events.length })}
                  </span>
                </div>
              </CardHeader>
              <CardContent>
                <Console
                  events={events}
                  connected={connected}
                  rows={320}
                  emptyLabel={t("queue.select")}
                />
              </CardContent>
            </Card>
          </>
        )}
      </div>

      <NewTaskDialog
        open={creating}
        onOpenChange={setCreating}
        initialProvider={preselect ?? undefined}
        onCreated={() => {
          load();
        }}
      />
    </div>
  );
}

function Metric({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "success" | "destructive";
}) {
  return (
    <div className="rounded-md border border-border bg-panel/50 px-3 py-2">
      <p className="text-[9px] uppercase tracking-widest text-muted-foreground">
        {label}
      </p>
      <p
        className={cn(
          "mt-1 font-mono text-lg leading-none",
          tone === "success" && "text-success",
          tone === "destructive" && "text-destructive",
        )}
      >
        {value}
      </p>
    </div>
  );
}

function NewTaskDialog({
  open,
  onOpenChange,
  onCreated,
  initialProvider,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: () => void;
  initialProvider?: string;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [form, setForm] = useState({
    count: 1,
    workers: 0,
    source: "proxyscrape",
    email: "",
    password: "",
    proxy: "",
  });
  const [provider, setProvider] = useState(initialProvider ?? "");
  const [providers, setProviders] = useState<Provider[]>([]);
  const [busy, setBusy] = useState(false);

  // The catalog is seeded by the dev config; the dashboard only picks a row.
  useEffect(() => {
    if (!open) return;
    let alive = true;
    api
      .providers()
      .then((payload) => {
        if (!alive) return;
        setProviders(payload.items);
        const pick =
          payload.items.find(
            (p) => p.slug === initialProvider && p.enabled,
          ) ??
          payload.items.find((p) => p.enabled && p.prepared) ??
          payload.items.find((p) => p.enabled) ??
          null;
        setProvider(pick?.slug ?? "");
      })
      .catch((err) => {
        if (alive) {
          toast.error(err instanceof Error ? err.message : t("toast.error"));
        }
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialProvider]);

  const selected = providers.find((p) => p.slug === provider) ?? null;
  const blocked = Boolean(selected && !selected.enabled);

  const submit = async () => {
    if (!provider) {
      toast.info(t("queue.chooseProvider"));
      return;
    }
    setBusy(true);
    try {
      await api.createTask({ provider, ...form });
      toast.success(t("queue.createdOk"));
      onOpenChange(false);
      onCreated();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t("queue.new")}</DialogTitle>
          <DialogDescription>{t("queue.dialogHint")}</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-3">
          <div className="col-span-2">
            <Label>{t("queue.provider")}</Label>
            <p className="mt-0.5 text-[10px] text-muted-foreground">
              {t("queue.providerHint")}
            </p>
            <div className="mt-2 grid gap-2 sm:grid-cols-2">
              {providers.length === 0 && (
                <p className="text-[11px] text-muted-foreground">
                  {t("providers.empty")}
                </p>
              )}
              {providers.map((item) => {
                const active = item.slug === provider;
                return (
                  <button
                    type="button"
                    key={item.slug}
                    onClick={() => setProvider(item.slug)}
                    disabled={!item.enabled}
                    className={cn(
                      "rounded-md border px-2.5 py-2 text-left transition-colors",
                      active
                        ? "border-primary/50 bg-primary/[0.08]"
                        : "border-border hover:bg-secondary/40",
                      !item.enabled && "cursor-not-allowed opacity-50",
                    )}
                  >
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-[12px] font-medium">
                        {item.display_name}
                      </span>
                      <Badge
                        variant={item.prepared ? "success" : "outline"}
                        className="ml-auto shrink-0"
                      >
                        {item.prepared
                          ? t("providers.ready")
                          : t("providers.blocked")}
                      </Badge>
                    </div>
                    <p className="mt-1 truncate font-mono text-[10px] text-muted-foreground">
                      {item.base_url || item.slug}
                    </p>
                    <p className="truncate font-mono text-[10px] text-muted-foreground/80">
                      {item.model || "—"}
                    </p>
                  </button>
                );
              })}
            </div>
            {selected && !selected.enabled && (
              <p className="mt-1.5 text-[10px] text-destructive">
                {t("queue.providerDisabled")}
              </p>
            )}
            {selected && selected.enabled && !selected.prepared && (
              <p className="mt-1.5 text-[10px] text-warning">
                {t("queue.providerBlocked", {
                  reason: selected.reasons.length
                    ? selected.reasons
                        .map((reason) => describeReason(reason, t))
                        .join("; ")
                    : "",
                })}
              </p>
            )}
          </div>
          <div>
            <Label htmlFor="count">{t("queue.count")}</Label>
            <Input
              id="count"
              type="number"
              min={1}
              value={form.count}
              onChange={(event) =>
                setForm((f) => ({ ...f, count: Number(event.target.value) || 1 }))
              }
              className="mt-1 font-mono"
            />
          </div>
          <div>
            <Label htmlFor="workers">{t("queue.workers")}</Label>
            <Input
              id="workers"
              type="number"
              min={0}
              value={form.workers}
              onChange={(event) =>
                setForm((f) => ({
                  ...f,
                  workers: Number(event.target.value) || 0,
                }))
              }
              className="mt-1 font-mono"
              placeholder={t("queue.workersHint")}
            />
          </div>
          <div className="col-span-2">
            <Label>{t("queue.source")}</Label>
            <div className="mt-1">
              <Select
                value={form.source}
                onChange={(event) =>
                  setForm((f) => ({ ...f, source: event.target.value }))
                }
                options={[
                  { value: "proxyscrape", label: t("queue.source.proxyscrape") },
                  { value: "file", label: t("queue.source.file") },
                ]}
              />
            </div>
          </div>
          <div>
            <Label htmlFor="email">{t("queue.email")}</Label>
            <Input
              id="email"
              value={form.email}
              onChange={(event) =>
                setForm((f) => ({ ...f, email: event.target.value }))
              }
              className="mt-1"
              placeholder={t("common.optional")}
            />
          </div>
          <div>
            <Label htmlFor="password">{t("queue.password")}</Label>
            <Input
              id="password"
              type="password"
              value={form.password}
              onChange={(event) =>
                setForm((f) => ({ ...f, password: event.target.value }))
              }
              className="mt-1 font-mono"
              placeholder={t("common.optional")}
            />
          </div>
          <div className="col-span-2">
            <Label htmlFor="proxy">{t("queue.proxy")}</Label>
            <Input
              id="proxy"
              value={form.proxy}
              onChange={(event) =>
                setForm((f) => ({ ...f, proxy: event.target.value }))
              }
              className="mt-1 font-mono"
              placeholder="socks5://host:port"
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            {t("common.cancel")}
          </Button>
          <Button onClick={submit} disabled={busy || blocked || !provider}>
            {t("queue.start")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}