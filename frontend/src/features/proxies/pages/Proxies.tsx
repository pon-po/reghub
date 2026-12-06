import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  DownloadCloud,
  Globe2,
  Loader2,
  Network,
  Plus,
  RefreshCw,
  Server,
  ShieldCheck,
  Timer,
  Trash2,
  X,
  Zap,
} from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Textarea } from "@/shared/ui/input";
import { Badge, StatusDot } from "@/shared/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableEmpty,
  TableHead,
  TableHeader,
  TableRow,
} from "@/shared/ui/table";
import { Checkbox, Select } from "@/shared/ui/select";
import { Switch } from "@/shared/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/shared/ui/tabs";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/shared/ui/dialog";
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import {
  api,
  type Proxy,
  type ProxySourceInfo,
  type ProxyStats,
} from "@/shared/lib/api";
import { cn, formatNumber, timeAgo } from "@/shared/lib/utils";

const EMPTY_STATS: ProxyStats = {
  total: 0,
  alive: 0,
  dead: 0,
  unknown: 0,
  blocked: 0,
  avg_latency_ms: null,
  by_source: [],
};

function statusVariant(
  status: string,
): "success" | "destructive" | "warning" | "outline" {
  if (status === "alive") return "success";
  if (status === "dead") return "destructive";
  if (status === "blocked") return "warning";
  return "outline";
}

export function ProxiesPage() {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<Proxy[]>([]);
  const [stats, setStats] = useState<ProxyStats>(EMPTY_STATS);
  const [sources, setSources] = useState<ProxySourceInfo[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [statusFilter, setStatusFilter] = useState("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [adding, setAdding] = useState(false);
  const [checking, setChecking] = useState(false);
  const [building, setBuilding] = useState(false);
  const [scraping, setScraping] = useState(false);
  const [validating, setValidating] = useState(false);
  const [savingSource, setSavingSource] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [list, stat, src] = await Promise.all([
        api.proxies({
          status: statusFilter || undefined,
          source: sourceFilter || undefined,
          limit: 1000,
        }),
        api.proxyStats(),
        api.proxySources(),
      ]);
      setItems(list.items);
      setStats(stat);
      setSources(src);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    }
  }, [statusFilter, sourceFilter, t, toast]);

  useEffect(() => {
    load();
  }, [load]);

  const visible = useMemo(
    () =>
      [...items].sort((a, b) => {
        const rank = { alive: 0, unknown: 1, dead: 2, blocked: 3 } as Record<
          string,
          number
        >;
        const delta = (rank[a.status] ?? 1) - (rank[b.status] ?? 1);
        return delta !== 0 ? delta : (a.latency ?? 99) - (b.latency ?? 99);
      }),
    [items],
  );

  const selectable = useMemo(
    () => visible.filter((proxy) => typeof proxy.id === "number"),
    [visible],
  );
  const allSelected =
    selectable.length > 0 && selectable.every((p) => selected.has(p.id as number));

  const toggleAll = () =>
    setSelected(
      allSelected ? new Set() : new Set(selectable.map((p) => p.id as number)),
    );

  const toggle = (id: number) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const check = async (all: boolean, budget?: number) => {
    setChecking(true);
    try {
      const hostPorts = all
        ? []
        : selectable
            .filter((p) => selected.has(p.id as number))
            .map((p) => p.host_port);
      if (!all && hostPorts.length === 0) {
        toast.info(t("common.none"));
        return;
      }
      const result = await api.checkProxies({
        all,
        host_ports: hostPorts,
        budget_sec: budget,
      });
      const alive = result.items.filter((item) => item.ok).length;
      const slow = result.items.filter(
        (item) => item.status === "timeout",
      ).length;
      if (slow > 0) {
        // A timeout is not a verdict: those exits keep their previous health.
        toast.info(
          t("toast.fastCheck", { alive, slow, total: result.items.length }),
        );
      } else {
        toast.success(`${t("proxies.alive")}: ${alive} / ${result.items.length}`);
      }
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setChecking(false);
    }
  };

  const validate = async (all: boolean) => {
    setValidating(true);
    try {
      const ids = all ? [] : [...selected];
      if (!all && ids.length === 0) {
        toast.info(t("common.none"));
        return;
      }
      const result = await api.validateProxies(all ? { all: true } : { ids });
      toast.success(
        t("proxies.validated", { alive: result.alive, checked: result.checked }),
      );
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setValidating(false);
    }
  };

  const build = async () => {
    setBuilding(true);
    try {
      const result = await api.buildPool(1200);
      toast.success(t("toast.poolBuilt", { n: result.alive }));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setBuilding(false);
    }
  };

  const scrape = async () => {
    setScraping(true);
    try {
      await api.scrapeProxies();
      toast.success(t("proxies.scraped"));
      // The scrape runs in the background; give it a beat before re-reading.
      setTimeout(() => {
        void load();
      }, 4000);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setScraping(false);
    }
  };

  const removeSelected = async () => {
    try {
      const result = await api.deleteProxies({ ids: [...selected] });
      toast.success(t("proxies.deleted", { n: result.removed }));
      setSelected(new Set());
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    }
  };

  const removeDead = async () => {
    try {
      const result = await api.deleteProxies({ status: "dead" });
      toast.success(t("proxies.deleted", { n: result.removed }));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    }
  };

  const removeOne = async (id: number) => {
    try {
      await api.deleteProxy(id);
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    }
  };

  const toggleSource = async (name: string, enabled: boolean) => {
    setSavingSource(name);
    try {
      const payload = await api.settings();
      const config = { ...payload.config } as Record<string, unknown>;
      const proxies = { ...(config.proxies as Record<string, unknown> | undefined) };
      const current = Array.isArray(proxies.sources)
        ? (proxies.sources as string[])
        : [];
      const key = (spec: string) => spec.split(":", 1)[0].trim();
      const next = current.filter((spec) => key(spec) !== name);
      if (enabled) next.push(name);
      proxies.sources = next;
      config.proxies = proxies;
      await api.saveSettings(config);
      toast.success(t("common.save"));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setSavingSource(null);
    }
  };

  const statusOptions = [
    { value: "", label: t("proxies.filter.all") },
    { value: "alive", label: t("state.alive") },
    { value: "unknown", label: t("state.unknown") },
    { value: "dead", label: t("state.dead") },
    { value: "blocked", label: t("proxies.blocked") },
  ];
  const sourceOptions = [
    { value: "", label: t("proxies.filter.all") },
    ...stats.by_source.map((row) => ({ value: row.source, label: row.source })),
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus className="h-3.5 w-3.5" />
          {t("proxies.add")}
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={scrape}
          disabled={scraping}
        >
          {scraping ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <DownloadCloud className="h-3.5 w-3.5" />
          )}
          {scraping ? t("proxies.scraping") : t("proxies.scrape")}
        </Button>
        <Button size="sm" variant="outline" onClick={build} disabled={building}>
          {building ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Zap className="h-3.5 w-3.5" />
          )}
          {building ? t("proxies.building") : t("proxies.build")}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={async () => {
            await api.reloadProxies();
            await load();
            toast.success(t("common.refresh"));
          }}
        >
          <RefreshCw className="h-3.5 w-3.5" />
          {t("proxies.reload")}
        </Button>
      </div>

      <Tabs defaultValue="overview">
        <TabsList>
          <TabsTrigger value="overview">
            <Activity className="h-3.5 w-3.5" />
            {t("proxies.tab.overview")}
          </TabsTrigger>
          <TabsTrigger value="pool">
            <Network className="h-3.5 w-3.5" />
            {t("proxies.tab.pool")}
          </TabsTrigger>
          <TabsTrigger value="sources">
            <Server className="h-3.5 w-3.5" />
            {t("proxies.tab.sources")}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            <Stat
              icon={Network}
              label={t("proxies.total", { n: stats.total })}
              value={stats.total}
            />
            <Stat
              icon={Activity}
              label={t("proxies.alive")}
              value={stats.alive}
              tone="success"
            />
            <Stat
              icon={Globe2}
              label={t("proxies.unknown")}
              value={stats.unknown}
            />
            <Stat
              icon={Trash2}
              label={t("proxies.dead")}
              value={stats.dead}
              tone="destructive"
            />
            <Stat
              icon={Timer}
              label={t("proxies.avgLatency")}
              value={
                stats.avg_latency_ms !== null
                  ? Math.round(stats.avg_latency_ms)
                  : 0
              }
            />
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              size="sm"
              variant="subtle"
              onClick={() => validate(true)}
              disabled={validating}
            >
              {validating ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <ShieldCheck className="h-3.5 w-3.5" />
              )}
              {validating ? t("proxies.validating") : t("proxies.validate")}
            </Button>
            <Button
              size="sm"
              variant="subtle"
              onClick={() => check(true)}
              disabled={checking}
            >
              <Globe2 className="h-3.5 w-3.5" />
              {t("proxies.checkAll")}
            </Button>
            <Button
              size="sm"
              variant="subtle"
              onClick={() => check(true, 30)}
              disabled={checking || items.length === 0}
              title={t("proxies.fastCheckHint")}
            >
              <Timer className="h-3.5 w-3.5" />
              {t("proxies.fastCheck")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={removeDead}
              disabled={stats.dead === 0}
            >
              <Trash2 className="h-3.5 w-3.5" />
              {t("proxies.deleteDead")}
            </Button>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>{t("proxies.bySource")}</CardTitle>
            </CardHeader>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("proxies.source")}</TableHead>
                    <TableHead className="w-[110px]">
                      {t("proxies.column.total")}
                    </TableHead>
                    <TableHead className="w-[110px]">
                      {t("proxies.alive")}
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {stats.by_source.length === 0 && (
                    <TableEmpty colSpan={3}>{t("proxies.empty")}</TableEmpty>
                  )}
                  {stats.by_source.map((row) => (
                    <TableRow key={row.source}>
                      <TableCell className="font-mono text-[11.5px]">
                        {row.source}
                      </TableCell>
                      <TableCell className="font-mono text-[11px]">
                        {formatNumber(row.total)}
                      </TableCell>
                      <TableCell className="font-mono text-[11px] text-success">
                        {formatNumber(row.alive)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="pool" className="space-y-3">
          <div className="flex flex-wrap items-center gap-1.5">
            <div className="w-[150px]">
              <Select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                options={statusOptions}
                aria-label={t("proxies.filter.status")}
              />
            </div>
            <div className="w-[180px]">
              <Select
                value={sourceFilter}
                onChange={(e) => setSourceFilter(e.target.value)}
                options={sourceOptions}
                aria-label={t("proxies.filter.source")}
              />
            </div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => check(false)}
              disabled={checking || selected.size === 0}
            >
              {checking ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Activity className="h-3.5 w-3.5" />
              )}
              {checking
                ? t("proxies.checking")
                : t("proxies.checkSelected", { n: selected.size })}
            </Button>
            <Button
              size="sm"
              variant="subtle"
              onClick={() => validate(false)}
              disabled={validating || selected.size === 0}
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              {t("proxies.validate")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={removeSelected}
              disabled={selected.size === 0}
            >
              <Trash2 className="h-3.5 w-3.5" />
              {t("proxies.delete")}
            </Button>
          </div>

          <Card>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-9">
                      <Checkbox checked={allSelected} onChange={toggleAll} />
                    </TableHead>
                    <TableHead>host:port</TableHead>
                    <TableHead className="w-[110px]">
                      {t("common.status")}
                    </TableHead>
                    <TableHead className="w-[120px]">
                      {t("proxies.source")}
                    </TableHead>
                    <TableHead className="w-[110px]">
                      {t("proxies.latency")}
                    </TableHead>
                    <TableHead className="w-[120px]">
                      {t("proxies.lastChecked")}
                    </TableHead>
                    <TableHead className="w-[70px]" />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {visible.length === 0 && (
                    <TableEmpty colSpan={7}>{t("proxies.empty")}</TableEmpty>
                  )}
                  {visible.map((proxy) => (
                    <TableRow key={proxy.host_port}>
                      <TableCell>
                        <Checkbox
                          checked={
                            typeof proxy.id === "number" &&
                            selected.has(proxy.id)
                          }
                          disabled={typeof proxy.id !== "number"}
                          onChange={() =>
                            typeof proxy.id === "number" && toggle(proxy.id)
                          }
                        />
                      </TableCell>
                      <TableCell className="font-mono text-[11.5px]">
                        {proxy.host_port}
                      </TableCell>
                      <TableCell>
                        <Badge variant={statusVariant(proxy.status)}>
                          <StatusDot variant={statusVariant(proxy.status)} />
                          {t(`state.${proxy.status}`)}
                        </Badge>
                      </TableCell>
                      <TableCell className="font-mono text-[10.5px] text-muted-foreground">
                        {proxy.source || "—"}
                      </TableCell>
                      <TableCell className="font-mono text-[11px] text-muted-foreground">
                        {proxy.latency !== null
                          ? `${proxy.latency.toFixed(2)}s`
                          : "—"}
                      </TableCell>
                      <TableCell className="font-mono text-[10.5px] text-muted-foreground">
                        {proxy.last_checked ? timeAgo(proxy.last_checked) : "—"}
                      </TableCell>
                      <TableCell>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 w-6 p-0"
                          disabled={typeof proxy.id !== "number"}
                          onClick={() =>
                            typeof proxy.id === "number" && removeOne(proxy.id)
                          }
                          title={t("proxies.delete")}
                        >
                          <X className="h-3.5 w-3.5" />
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="sources" className="space-y-3">
          <p className="text-[12px] text-muted-foreground">
            {t("proxies.sources.hint")}
          </p>
          <Card>
            <CardContent className="p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("proxies.source")}</TableHead>
                    <TableHead className="w-[110px]">
                      {t("common.status")}
                    </TableHead>
                    <TableHead className="w-[90px]" />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {sources.length === 0 && (
                    <TableEmpty colSpan={3}>
                      {t("proxies.sources.empty")}
                    </TableEmpty>
                  )}
                  {sources.map((source) => (
                    <TableRow key={source.name}>
                      <TableCell>
                        <div className="font-mono text-[11.5px]">
                          {source.name}
                        </div>
                        <div className="text-[10.5px] text-muted-foreground">
                          {source.description}
                        </div>
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-col gap-1">
                          <Badge
                            variant={source.available ? "success" : "destructive"}
                          >
                            {source.available
                              ? t("proxies.sources.available")
                              : t("proxies.sources.missing")}
                          </Badge>
                          <span className="text-[10px] text-muted-foreground">
                            {source.enabled
                              ? t("proxies.sources.enabled")
                              : t("proxies.sources.disabled")}
                          </span>
                        </div>
                      </TableCell>
                      <TableCell>
                        <Switch
                          checked={source.enabled}
                          disabled={
                            !source.available || savingSource === source.name
                          }
                          onCheckedChange={(checked) =>
                            toggleSource(source.name, checked)
                          }
                        />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      <AddProxyDialog
        open={adding}
        onOpenChange={setAdding}
        onAdded={async (added) => {
          toast.success(t("toast.proxiesAdded", { n: added }));
          await load();
        }}
      />
    </div>
  );
}

function Stat({
  icon: Icon,
  label,
  value,
  tone,
}: {
  icon: typeof Network;
  label: string;
  value: number;
  tone?: "success" | "destructive";
}) {
  return (
    <Card>
      <CardContent className="flex items-center gap-3 p-3">
        <div
          className={cn(
            "flex h-8 w-8 items-center justify-center rounded-md bg-secondary text-muted-foreground",
            tone === "success" && "bg-success/10 text-success",
            tone === "destructive" && "bg-destructive/10 text-destructive",
          )}
        >
          <Icon className="h-4 w-4" />
        </div>
        <div>
          <p className="font-mono text-lg leading-none">{formatNumber(value)}</p>
          <p className="mt-1 text-[10px] uppercase tracking-wider text-muted-foreground">
            {label}
          </p>
        </div>
      </CardContent>
    </Card>
  );
}

function AddProxyDialog({
  open,
  onOpenChange,
  onAdded,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onAdded: (added: number) => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    try {
      const result = await api.addProxies(text);
      onOpenChange(false);
      setText("");
      onAdded(result.added);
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
          <DialogTitle>{t("proxies.add")}</DialogTitle>
          <DialogDescription>{t("proxies.subtitle")}</DialogDescription>
        </DialogHeader>
        <Textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={t("proxies.paste")}
          rows={8}
          className="font-mono text-[11.5px]"
        />
        <DialogFooter>
          <Button
            variant="ghost"
            onClick={() => onOpenChange(false)}
            disabled={busy}
          >
            {t("common.cancel")}
          </Button>
          <Button onClick={submit} disabled={busy || text.trim() === ""}>
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
            {t("proxies.add")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
