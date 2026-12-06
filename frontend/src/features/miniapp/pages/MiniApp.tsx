// language: TypeScript, file: frontend/src/features/miniapp/pages/MiniApp.tsx
/**
 * Telegram Mini App entry: `/miniapp`.
 *
 * Runs inside Telegram's webview, so the whole shell is Telegram-themed and
 * compact.  Auth: the page POSTs `Telegram.WebApp.initData` (signed by the
 * bot, verified server-side against `telegram.owner_id`) and keeps the same
 * JWT session the regular panel uses.  Everything after login is the normal
 * `/api/*` surface.
 */

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Loader2, RefreshCw, XCircle, Zap } from "lucide-react";
import { api, tokenKey } from "@/shared/lib/api";import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent } from "@/shared/ui/card";
import type { Provider, Task } from "@/shared/types";

type Phase = "init" | "ready" | "denied" | "error";

/** `Telegram.WebApp`, when the page runs inside Telegram (and only then). */
function tgWebApp(): { initData: string; ready: () => void; expand: () => void;
  setHeaderColor?: (c: string) => void } | null {
  const tg = (window as unknown as { Telegram?: {
    WebApp?: { initData: string; ready: () => void; expand: () => void;
      setHeaderColor?: (c: string) => void } } }).Telegram;
  return tg?.WebApp?.initData ? tg.WebApp : null;
}

function fmt(n: number) {
  return n.toLocaleString("ru-RU");
}

function statusBadge(status: string) {
  const done = status === "done";
  const dead = ["failed", "cancelled", "killed", "stopped"].includes(status);
  const variant = done ? "success" : dead ? "destructive"
    : status === "running" ? "default" : "outline";
  return <Badge variant={variant}>{status}</Badge>;
}

export function MiniApp() {
  const [phase, setPhase] = useState<Phase>("init");
  const [error, setError] = useState("");
  const [counts, setCounts] = useState({ total: 0, valid: 0, invalid: 0,
    unchecked: 0 });
  const [worker, setWorker] = useState<{ alive: boolean; step: string }>(
    { alive: false, step: "" });
  const [tasks, setTasks] = useState<Task[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [accounts, dash, taskList, catalog] = await Promise.all([
      api.accounts({ limit: 1 }),
      api.dashboard(),
      api.tasks(5),
      api.providers(),
    ]);
    setCounts({
      total: accounts.total, valid: accounts.valid,
      invalid: accounts.invalid, unchecked: accounts.unchecked,
    });
    const workerWidget = dash.widgets.find((w) => w.kind === "worker");
    const data = (workerWidget?.data ?? {}) as { alive?: boolean;
      status?: string };
    setWorker({ alive: Boolean(data.alive), step: data.status ?? "" });
    setTasks(taskList.items);
    setProviders(catalog.items);
  }, []);

  const load = useCallback(async () => {
    try {
      await refresh();
      setPhase("ready");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [refresh]);

  // One-time handshake: Telegram signs initData, the server swaps it for the
  // owner's session.  A plain browser (no initData) lands on the login page.
  useEffect(() => {
    const tg = tgWebApp();
    tg?.ready();
    tg?.expand();
    if (!tg) {
      location.replace("/login");
      return;
    }
    api.telegramLogin(tg.initData)
      .then(({ token }) => {
        localStorage.setItem(tokenKey, token);
        return load();
      })
      .catch((err) => {
        setPhase(err instanceof Error && err.message.includes("503")
          ? "error" : "denied");
      });  }, [load]);

  async function start(provider: string) {
    setBusy(true);
    try {
      await api.createTask({ provider, count: 1 });
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (phase === "init") {
    return (
      <Center>
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </Center>
    );
  }
  if (phase === "denied") {
    return (
      <Center>
        <XCircle className="h-8 w-8 text-destructive" />
        <p className="text-sm text-muted-foreground">
          Доступ только для владельца панели.
        </p>
      </Center>
    );
  }
  if (phase === "error") {
    return (
      <Center>
        <XCircle className="h-8 w-8 text-destructive" />
        <p className="text-sm text-muted-foreground">{error}</p>
      </Center>
    );
  }

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-md flex-col gap-3
                    p-3 pb-8">
      <header className="flex items-center justify-between">
        <h1 className="text-lg font-semibold">TokenHarbor</h1>
        <Button variant="ghost" size="icon" onClick={load}
                aria-label="Обновить">
          <RefreshCw className="h-4 w-4" />
        </Button>
      </header>

      <Card>
        <CardContent className="grid grid-cols-3 gap-2 pt-4 text-center">
          <Stat label="Аккаунты" value={fmt(counts.total)} />
          <Stat label="Валидные" value={fmt(counts.valid)} tone="success" />
          <Stat label="Невалидные" value={fmt(counts.invalid)}
                tone="destructive" />
        </CardContent>
      </Card>

      <Card>
        <CardContent className="flex items-center justify-between pt-4">
          <div>
            <p className="text-sm font-medium">Воркер</p>
            <p className="text-xs text-muted-foreground">
              {worker.step || (worker.alive ? "работает" : "ожидание")}
            </p>
          </div>
          <Badge variant={worker.alive ? "success" : "outline"}>
            {worker.alive ? "работает" : "не активен"}
          </Badge>
        </CardContent>
      </Card>

      <section className="flex flex-col gap-2">
        <h2 className="text-sm font-medium text-muted-foreground">
          Провайдеры
        </h2>
        {providers.map((p) => (
          <Card key={p.slug}>
            <CardContent className="flex items-center justify-between
                                     gap-2 pt-4">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">
                  {p.display_name}
                </p>
                <p className="text-xs text-muted-foreground">
                  {p.prepared ? "готов" : p.reasons?.[0] ?? "не готов"}
                </p>
              </div>
              <Button size="sm" disabled={!p.prepared || busy}
                      onClick={() => start(p.slug)}>
                <Zap className="h-3.5 w-3.5" />
                Запустить
              </Button>
            </CardContent>
          </Card>
        ))}
      </section>

      <section className="flex flex-col gap-2">
        <h2 className="text-sm font-medium text-muted-foreground">
          Последние задачи
        </h2>
        {tasks.length === 0 && (
          <p className="text-sm text-muted-foreground">Задач нет.</p>
        )}
        {tasks.map((t) => (
          <Card key={t.id}>
            <CardContent className="flex items-center justify-between
                                     gap-2 pt-4">
              <div className="min-w-0">
                <p className="font-mono text-xs text-muted-foreground">
                  {t.id.slice(0, 8)}
                </p>
                <p className="text-sm">
                  {t.provider} · {t.count} шт ·{" "}
                  <CheckCircle2
                    className="inline h-3.5 w-3.5 text-success" />{" "}
                  {t.success_count} /{" "}
                  <XCircle className="inline h-3.5 w-3.5 text-destructive" />{" "}
                  {t.fail_count}
                </p>
              </div>
              {statusBadge(t.status)}
            </CardContent>
          </Card>
        ))}
      </section>

      {error && (
        <p className="text-xs text-destructive">{error}</p>
      )}
    </div>
  );
}

function Center({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center
                    gap-3 p-6 text-center">
      {children}
    </div>
  );
}

function Stat({ label, value, tone }: {
  label: string; value: string;
  tone?: "success" | "destructive";
}) {
  return (
    <div>
      <p className={`text-lg font-semibold ${
        tone === "success" ? "text-success"
          : tone === "destructive" ? "text-destructive" : ""}`}>
        {value}
      </p>
      <p className="text-xs text-muted-foreground">{label}</p>
    </div>
  );
}
