import { useCallback, useEffect, useMemo, useState } from "react";
import { motion } from "framer-motion";
import { AlertTriangle, Play, RefreshCw, Zap } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent } from "@/shared/ui/card";
import { Input } from "@/shared/ui/input";
import { Badge } from "@/shared/ui/badge";
import { Select } from "@/shared/ui/select";
import { Console } from "@/components/console/Console";
import { WidgetRenderer } from "@/features/dashboard/components/widgets";
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import { api, type Dashboard, type Provider } from "@/shared/lib/api";
import { ProviderWarning } from "@/features/providers/components/provider-warning";
import { useGlobalStream } from "@/shared/lib/useTaskStream";
import { cn } from "@/shared/lib/utils";
import type { Page } from "@/shared/lib/router";

export function DashboardPage({
  hiddenWidgets,
  onNavigate,
  onTaskStarted,
}: {
  hiddenWidgets: string[];
  onNavigate: (page: Page, param?: string | null) => void;
  onTaskStarted: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState("");
  const [count, setCount] = useState(1);
  const [starting, setStarting] = useState(false);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [providerSlug, setProviderSlug] = useState("");
  const { events, connected } = useGlobalStream(true);

  const load = useCallback(async () => {
    try {
      const [dashboard, catalog] = await Promise.all([
        api.dashboard(),
        api.providers(),
      ]);
      setData(dashboard);
      setProviders(catalog.items);
      setProviderSlug((current) => {
        if (current && catalog.items.some((p) => p.slug === current)) {
          return current;
        }
        return (
          catalog.items.find((p) => p.enabled && p.prepared)?.slug ??
          catalog.items.find((p) => p.enabled)?.slug ??
          ""
        );
      });
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  const widgets = useMemo(
    () => (data?.widgets ?? []).filter((w) => !hiddenWidgets.includes(w.id)),
    [data, hiddenWidgets],
  );

  // The catalog owns the provider contract; this screen only chooses one.
  const selected = providers.find((p) => p.slug === providerSlug) ?? null;
  const providerBlock = !selected
    ? t("dashboard.providerMissing")
    : !selected.enabled
      ? t("dashboard.providerDisabled")
      : !selected.prepared
        ? t("dashboard.providerNotReady")
        : "";
  const canStart = Boolean(selected?.enabled);

  const start = async () => {
    if (!selected) {
      toast.info(t("queue.chooseProvider"));
      return;
    }
    setStarting(true);
    try {
      await api.createTask({ provider: selected.slug, count });
      toast.success(t("queue.createdOk"));
      onTaskStarted();
      onNavigate("queue");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="space-y-4">
      <Card className="relative overflow-hidden border-primary/20">
        <div className="pointer-events-none absolute inset-0 grid-lines opacity-[0.35]" />
        <div className="pointer-events-none absolute -right-16 -top-24 h-56 w-56 rounded-full bg-primary/15 blur-3xl" />
        <CardContent className="relative flex flex-wrap items-end gap-4 p-4">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <Zap className="h-3.5 w-3.5 text-primary" />
              <p className="text-[11px] font-semibold uppercase tracking-widest text-muted-foreground">
                {t("dashboard.quickStart")}
              </p>
            </div>
            <p
              className={cn(
                "mt-1 text-[13px]",
                canStart ? "text-muted-foreground" : "text-warning",
              )}
            >
              {providerBlock}
            </p>
            {selected && (
              <p className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">
                {selected.base_url || selected.slug}
                {selected.model ? ` · ${selected.model}` : ""}
              </p>
            )}
            {selected?.warning && (
              <ProviderWarning code={selected.warning} className="mt-2" />
            )}
          </div>
          <div className="flex items-end gap-2">
            <div className="w-[186px]">
              <label className="mb-1 block text-[10px] uppercase tracking-wider text-muted-foreground">
                {t("dashboard.provider")}
              </label>
              <Select
                value={providerSlug}
                onChange={(event) => setProviderSlug(event.target.value)}
                options={providers.map((item) => ({
                  value: item.slug,
                  label: item.enabled
                    ? item.display_name
                    : `${item.display_name} · ${t("providers.disabled")}`,
                }))}
                aria-label={t("dashboard.provider")}
              />
            </div>
            <div className="w-[132px]">
              <label className="mb-1 block text-[10px] uppercase tracking-wider text-muted-foreground">
                {t("dashboard.count")}
              </label>
              <Input
                type="number"
                min={1}
                max={10000}
                value={count}
                onChange={(event) =>
                  setCount(Math.max(1, Number(event.target.value) || 1))
                }
                className="font-mono"
              />
            </div>
            <Button
              onClick={start}
              disabled={starting || !canStart}
              title={canStart ? undefined : providerBlock || undefined}
            >
              <Play className="h-3.5 w-3.5" />
              {t("dashboard.start")}
            </Button>
            <Button variant="outline" size="icon" onClick={load} title={t("common.refresh")}>
              <RefreshCw className="h-3.5 w-3.5" />
            </Button>
          </div>
        </CardContent>
      </Card>

      {error && (
        <div className="flex items-center gap-2 rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          <AlertTriangle className="h-3.5 w-3.5" />
          {error}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={selected?.prepared ? "success" : "warning"}>
          {selected?.display_name ?? data?.provider_status.label ?? "TokenHarbor"}{" "}
          ·{" "}
          {selected?.prepared
            ? t("topbar.configured")
            : t("topbar.notConfigured")}
        </Badge>
        <Badge variant="outline">
          {t("settings.tgTest")}: {data?.provider_status.tg_sent ?? 0}
        </Badge>
        <span className="ml-auto text-[11px] text-muted-foreground">
          {widgets.length} / {data?.widgets.length ?? 0}
        </span>
      </div>

      <div className="grid grid-cols-12 gap-3">
        {widgets.map((widget, index) => {
          const span =
            widget.kind === "stat"
              ? "col-span-6 lg:col-span-3"
              : widget.kind === "chart" || widget.kind === "log"
                ? "col-span-12 lg:col-span-6"
                : "col-span-12 md:col-span-6 lg:col-span-4";
          return (
            <motion.div
              key={widget.id}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: Math.min(index * 0.03, 0.25) }}
              className={cn(span)}
            >
              <WidgetRenderer
                widget={widget}
                onStopTask={load}
                onOpenConsole={(id) => onNavigate("console", id)}
              />
            </motion.div>
          );
        })}

        <motion.div
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          className="col-span-12"
        >
          <Card>
            <CardContent className="p-3">
              <Console
                events={events}
                connected={connected}
                rows={200}
                emptyLabel={t("dashboard.noWorker")}
              />
            </CardContent>
          </Card>
        </motion.div>
      </div>
    </div>
  );
}