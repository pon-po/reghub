import { useCallback, useEffect, useState } from "react";
import { Sidebar } from "@/components/layout/Sidebar";
import { Topbar } from "@/components/layout/Topbar";
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import { PAGES, useRoute } from "@/shared/lib/router";
import { ProtectedRoute } from "@/features/auth/components/ProtectedRoute";
import { Login } from "@/features/auth/pages/Login";
import { Landing } from "@/features/landing/pages/Landing";
import { api } from "@/shared/lib/api";
import { Onboarding } from "@/features/onboarding/pages/Onboarding";
import { MiniApp } from "@/features/miniapp/pages/MiniApp";
import { PageContent } from "@/app/router";
import { LEGACY_ONBOARDED_KEY, ONBOARDED_KEY, SETTINGS_POLL_MS, WORKER_POLL_MS } from "@/shared/config/app";

type WorkerInfo = {
  alive: boolean;
  status?: string;
  current_step?: string;
  current_proxy?: string;
};

export function App() {
  const path = location.pathname.replace(/\/$/, "");

  if (!path) {
    // Older local bookmarks used `#/queue`; keep them working.
    const legacy = location.hash.slice(2).split("/");
    if (location.hash.startsWith("#/") && PAGES.some((p) => p === legacy[0])) {
      location.replace("/" + legacy.map(encodeURIComponent).join("/"));
      return null;
    }
    return <Landing />;
  }
  if (path === "/login") return <Login />;
  if (path === "/miniapp") return <MiniApp />;
  return (
    <ProtectedRoute>
      {(username) => <Workspace username={username} />}
    </ProtectedRoute>
  );
}

function Workspace({ username }: { username: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const { page, param, navigate, back } = useRoute();
  const [onboarded] = useState(
    () =>
      localStorage.getItem(ONBOARDED_KEY) === "1" ||
      localStorage.getItem(LEGACY_ONBOARDED_KEY) === "1",
  );
  const [worker, setWorker] = useState<WorkerInfo>({ alive: false });
  const [hiddenWidgets, setHiddenWidgets] = useState<string[]>([]);
  const [configured, setConfigured] = useState(false);
  const [queueReload, setQueueReload] = useState(0);

  // Land on the dashboard when the URL names no known screen.
  useEffect(() => {
    const allowed = PAGES.map((name) => "/" + name);
    if (
      !allowed.some(
        (prefix) =>
          location.pathname === prefix ||
          location.pathname.startsWith(prefix + "/"),
      )
    ) {
      history.replaceState(null, "", onboarded ? "/dashboard" : "/onboarding");
    }
  }, [onboarded, page]);

  const refreshSettings = useCallback(async () => {
    try {
      const payload = await api.settings();
      const dashboard = payload.config.dashboard as
        | { hidden_widgets?: string[] }
        | undefined;
      setHiddenWidgets(dashboard?.hidden_widgets ?? []);
      // The shell's "configured" hint means at least one provider can run.
      setConfigured(
        payload.providers.some((p) => p.enabled && p.prepared),
      );
    } catch {
      /* the shell still works without settings */
    }
  }, []);

  useEffect(() => {
    if (!onboarded) return;
    refreshSettings();
    const timer = window.setInterval(refreshSettings, SETTINGS_POLL_MS);
    return () => window.clearInterval(timer);
  }, [onboarded, refreshSettings]);

  useEffect(() => {
    if (!onboarded) return;
    let alive = true;
    const poll = async () => {
      try {
        const info = await api.worker();
        if (alive) setWorker(info);
      } catch {
        if (alive) setWorker({ alive: false });
      }
    };
    poll();
    const timer = window.setInterval(poll, WORKER_POLL_MS);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [onboarded]);

  const startWorker = async () => {
    try {
      const result = await api.startWorker();
      toast[result.started ? "success" : "info"](
        result.started ? t("toast.workerStarted") : t("toast.workerRunning"),
      );
    } catch (error) {
      toast.error(error instanceof Error ? error.message : t("toast.error"));
    }
  };

  if (!onboarded) {
    if (location.pathname !== "/onboarding") {
      location.replace("/onboarding");
      return null;
    }
    return (
      <Onboarding
        onDone={() => {
          localStorage.setItem(ONBOARDED_KEY, "1");
          location.replace("/dashboard");
        }}
      />
    );
  }
  if (location.pathname === "/onboarding") {
    location.replace("/dashboard");
    return null;
  }

  return (
    <div className="flex h-screen overflow-hidden bg-background">
      <Sidebar
        page={page}
        onNavigate={navigate}
        worker={worker}
        configured={configured}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar
          username={username}
          page={page}
          workerAlive={worker.alive}
          onStartWorker={startWorker}
          configured={configured}
          onOpenSettings={() => navigate("settings")}
        />
        <main className="min-h-0 flex-1 overflow-y-auto p-4">
          <PageContent
            page={page}
            param={param}
            hiddenWidgets={hiddenWidgets}
            reloadKey={queueReload}
            onNavigate={navigate}
            onTaskStarted={() => setQueueReload((n) => n + 1)}
            onOpenConsole={(id) => navigate("console", id)}
            onBack={back}
            onSettingsSaved={refreshSettings}
          />
        </main>
      </div>
    </div>
  );
}
