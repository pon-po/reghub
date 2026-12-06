import { useCallback, useEffect, useState } from "react";
import {
  Boxes,
  CheckCircle2,
  CircleSlash,
  Mail,
  Network,
  Play,
  ShieldAlert,
} from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Badge } from "@/shared/ui/badge";
import { ProviderWarning } from "@/features/providers/components/provider-warning";
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import { api, type Provider } from "@/shared/lib/api";
import { describeReason } from "@/shared/lib/reasons";

/**
 * Provider catalog. Read-only by design: the dev config owns these rows.
 */
export function ProvidersPage({ onUse }: { onUse: (slug: string) => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [providers, setProviders] = useState<Provider[]>([]);
  const [loading, setLoading] = useState(true);

  const reasonText = useCallback(
    (reason: string) => describeReason(reason, t),
    [t],
  );

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const payload = await api.providers();
      setProviders(payload.items);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setLoading(false);
    }
  }, [t, toast]);

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="space-y-3">
      <Card>
        <CardContent className="flex flex-wrap items-center gap-3 p-4">
          <div className="grid h-9 w-9 place-items-center rounded-lg border border-border bg-primary/10 text-primary">
            <Boxes className="h-4 w-4" />
          </div>
          <div className="min-w-0 flex-1">
            <p className="text-[13px] font-medium">{t("providers.title")}</p>
            <p className="mt-0.5 text-[11px] text-muted-foreground">
              {t("providers.readonly")}
            </p>
          </div>
          <Badge variant="outline">
            {t("providers.total", { n: providers.length })}
          </Badge>
        </CardContent>
      </Card>

      {!loading && providers.length === 0 && (
        <Card>
          <CardContent className="py-12 text-center text-xs text-muted-foreground">
            {t("providers.empty")}
          </CardContent>
        </Card>
      )}

      <div className="grid gap-3 md:grid-cols-2">
        {providers.map((provider) => (
          <Card
            key={provider.slug}
            className={provider.enabled ? undefined : "opacity-70"}
          >
            <CardHeader className="flex-row items-start justify-between gap-3">
              <div className="min-w-0">
                <CardTitle className="text-[14px]">
                  {provider.display_name}
                </CardTitle>
                <p className="mt-1 font-mono text-[11px] text-muted-foreground">
                  {provider.slug}
                </p>
              </div>
              <Badge variant={provider.prepared ? "success" : "outline"}>
                {provider.prepared ? (
                  <CheckCircle2 className="h-3 w-3" />
                ) : (
                  <CircleSlash className="h-3 w-3" />
                )}
                {provider.prepared
                  ? t("providers.ready")
                  : t("providers.blocked")}
              </Badge>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex flex-wrap items-center gap-1.5">
                {!provider.enabled && (
                  <Badge variant="destructive">{t("providers.disabled")}</Badge>
                )}
                {provider.needs_proxy && (
                  <Badge variant="outline">
                    <Network className="h-3 w-3" />
                    {t("providers.needsProxy")}
                  </Badge>
                )}
                {provider.needs_email && (
                  <Badge variant="outline">
                    <Mail className="h-3 w-3" />
                    {t("providers.needsEmail")}
                  </Badge>
                )}
              </div>

              <dl className="space-y-1.5 text-[11px]">
                <div className="flex items-baseline gap-2">
                  <dt className="w-[70px] shrink-0 uppercase tracking-wider text-muted-foreground">
                    {t("providers.baseUrl")}
                  </dt>
                  <dd className="truncate font-mono">
                    {provider.base_url || "—"}
                  </dd>
                </div>
                <div className="flex items-baseline gap-2">
                  <dt className="w-[70px] shrink-0 uppercase tracking-wider text-muted-foreground">
                    {t("providers.model")}
                  </dt>
                  <dd className="truncate font-mono">
                    {provider.model || "—"}
                  </dd>
                </div>
              </dl>

              <div>
                <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">
                  {t("providers.reasons")}
                </p>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  {provider.prepared
                    ? t("providers.preparedHint")
                    : t("providers.blockedHint")}
                </p>
                <ul className="mt-2 space-y-1">
                  {provider.reasons.map((reason) => (
                    <li
                      key={reason}
                      className="flex items-center gap-1.5 text-[11px] text-warning"
                    >
                      <ShieldAlert className="h-3 w-3 shrink-0" />
                      {reasonText(reason)}
                    </li>
                  ))}
                </ul>
              </div>

              {provider.warning && <ProviderWarning code={provider.warning} />}

              <Button
                size="sm"
                variant={provider.prepared ? "default" : "outline"}
                disabled={!provider.enabled}
                onClick={() => onUse(provider.slug)}
                className="w-full"
              >
                <Play className="h-3.5 w-3.5" />
                {t("providers.use")}
              </Button>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}