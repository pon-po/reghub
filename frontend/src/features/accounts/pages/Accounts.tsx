import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CheckCheck,
  Copy,
  Download,
  Loader2,
  RefreshCw,
  Search,
  ShieldCheck,
  Users,
} from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent } from "@/shared/ui/card";
import { Input } from "@/shared/ui/input";
import { Badge } from "@/shared/ui/badge";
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
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import { api, type Account } from "@/shared/lib/api";
import { cn, copyText, shortKey } from "@/shared/lib/utils";

const STATE_VARIANT = {
  valid: "success",
  invalid: "destructive",
  transport_error: "warning",
} as const;

export function AccountsPage() {
  const { t } = useI18n();
  const toast = useToast();
  const [items, setItems] = useState<Account[]>([]);
  const [counts, setCounts] = useState({
    total: 0,
    valid: 0,
    invalid: 0,
    unchecked: 0,
  });
  const [query, setQuery] = useState("");
  const [provider, setProvider] = useState("tokenharbor");
  const [providers, setProviders] = useState<{ value: string; label: string }[]>(
    [{ value: "tokenharbor", label: "TokenHarbor" }],
  );
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [loading, setLoading] = useState(true);
  const [validating, setValidating] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .providers()
      .then((result) => {
        if (!alive) return;
        setProviders(
          result.items.map((p) => ({ value: p.slug, label: p.display_name })),
        );
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const load = useCallback(
    async (q = query, slug = provider) => {
      setLoading(true);
      try {
        const result = await api.accounts({ limit: 2000, q, provider: slug });
        setItems(result.items);
        setCounts({
          total: result.total,
          valid: result.valid,
          invalid: result.invalid,
          unchecked: result.unchecked,
        });
      } catch (err) {
        toast.error(err instanceof Error ? err.message : t("toast.error"));
      } finally {
        setLoading(false);
      }
    },
    [provider, query, t, toast],
  );

  useEffect(() => {
    setSelected(new Set());
    load("", provider);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [provider]);

  useEffect(() => {
    const timer = window.setTimeout(() => load(query), 260);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  const allSelected = items.length > 0 && selected.size === items.length;

  const toggleAll = () =>
    setSelected(allSelected ? new Set() : new Set(items.map((i) => i.n)));

  const toggle = (n: number) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(n)) next.delete(n);
      else next.add(n);
      return next;
    });

  const validate = async (all: boolean) => {
    setValidating(true);
    try {
      const keys = all
        ? []
        : items.filter((i) => selected.has(i.n)).map((i) => i.api_key);
      if (!all && keys.length === 0) {
        toast.info(t("common.none"));
        return;
      }
      const result = await api.validate({ keys, all, provider });
      toast.success(t("toast.validated", { n: result.items.length }));
      await load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setValidating(false);
    }
  };

  const summary = useMemo(
    () =>
      t("accounts.summary", {
        total: counts.total,
        valid: counts.valid,
        invalid: counts.invalid,
        unchecked: counts.unchecked,
      }),
    [counts, t],
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("accounts.searchPlaceholder")}
            className="w-[240px] pl-8"
          />
        </div>
        <Select
          value={provider}
          onChange={(event) => setProvider(event.target.value)}
          options={providers}
          aria-label={t("accounts.provider")}
          className="w-[180px]"
        />
        <span className="text-[11px] text-muted-foreground">{summary}</span>
        <div className="ml-auto flex items-center gap-1.5">
          <Button variant="outline" size="sm" onClick={() => load()}>
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            {t("common.refresh")}
          </Button>
          <Button
            variant="outline"
            size="sm"
            onClick={() => validate(false)}
            disabled={validating || selected.size === 0}
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            {t("accounts.validateSelected")} ({selected.size})
          </Button>
          <Button
            variant="subtle"
            size="sm"
            onClick={() => validate(true)}
            disabled={validating}
          >
            {validating ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <CheckCheck className="h-3.5 w-3.5" />
            )}
            {validating ? t("accounts.validating") : t("accounts.validateAll")}
          </Button>
          <Button variant="ghost" size="sm" asChild>
            <a href={api.exportCsvUrl(provider)} download>
              <Download className="h-3.5 w-3.5" />
              {t("accounts.exportCsv")}
            </a>
          </Button>
          <Button variant="ghost" size="sm" asChild>
            <a href={api.exportJsonUrl(provider)} download>
              <Download className="h-3.5 w-3.5" />
              {t("accounts.exportJson")}
            </a>
          </Button>
        </div>
      </div>

      <Card>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-9">
                  <Checkbox
                    checked={allSelected}
                    onChange={toggleAll}
                    aria-label={t("common.all")}
                  />
                </TableHead>
                <TableHead className="w-12">{t("accounts.table.n")}</TableHead>
                <TableHead>{t("accounts.table.key")}</TableHead>
                <TableHead>{t("accounts.table.email")}</TableHead>
                <TableHead className="w-[150px]">
                  {t("accounts.table.password")}
                </TableHead>
                <TableHead className="w-[130px]">
                  {t("accounts.table.state")}
                </TableHead>
                <TableHead className="w-14">{t("accounts.table.tg")}</TableHead>
                <TableHead className="w-10" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.length === 0 && !loading && (
                <TableEmpty colSpan={8}>
                  <span className="inline-flex items-center gap-2">
                    <Users className="h-3.5 w-3.5" />
                    {t("accounts.empty")}
                  </span>
                </TableEmpty>
              )}
              {items.map((item) => (
                <TableRow
                  key={item.n}
                  data-state={selected.has(item.n) ? "selected" : undefined}
                >
                  <TableCell>
                    <Checkbox
                      checked={selected.has(item.n)}
                      onChange={() => toggle(item.n)}
                    />
                  </TableCell>
                  <TableCell className="font-mono text-[11px] text-muted-foreground">
                    {item.n}
                  </TableCell>
                  <TableCell>
                    <span
                      className="cursor-pointer font-mono text-[11.5px] underline-offset-2 hover:underline"
                      title={item.api_key}
                      onClick={() => {
                        copyText(item.api_key);
                        toast.success(t("toast.copied"));
                      }}
                    >
                      {shortKey(item.api_key, 18, 6)}
                    </span>
                  </TableCell>
                  <TableCell className="max-w-[220px] truncate">
                    {item.email}
                  </TableCell>
                  <TableCell className="font-mono text-[11px] text-muted-foreground">
                    {item.password}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        item.key_valid
                          ? STATE_VARIANT[item.key_valid]
                          : "outline"
                      }
                    >
                      {item.key_valid ? t(`state.${item.key_valid}`) : "—"}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <span
                      className={cn(
                        "font-mono text-[10px]",
                        item.tg_sent ? "text-success" : "text-muted-foreground/50",
                      )}
                    >
                      {item.tg_sent ? "✓" : "—"}
                    </span>
                  </TableCell>
                  <TableCell>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      onClick={() => {
                        copyText(item.line);
                        toast.success(t("toast.copied"));
                      }}
                      title={t("common.copy")}
                    >
                      <Copy className="h-3 w-3" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}