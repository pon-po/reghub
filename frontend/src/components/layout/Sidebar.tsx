import {
  Activity,
  Boxes,
  LayoutDashboard,
  ListOrdered,
  Network,
  ScrollText,
  Server,
  Settings2,
  Users,
} from "lucide-react";
import { motion } from "framer-motion";
import { useI18n } from "@/shared/lib/i18n";
import { cn } from "@/shared/lib/utils";
import type { Page } from "@/shared/lib/router";

const NAV = [
  {
    section: "nav.section.work",
    items: [
      { page: "dashboard" as Page, icon: LayoutDashboard, key: "nav.dashboard" },
      { page: "accounts" as Page, icon: Users, key: "nav.accounts" },
      { page: "queue" as Page, icon: ListOrdered, key: "nav.queue" },
    ],
  },
  {
    section: "nav.section.infra",
    items: [
      { page: "providers" as Page, icon: Boxes, key: "nav.providers" },
      { page: "proxies" as Page, icon: Network, key: "nav.proxies" },
    ],
  },
  {
    section: "nav.section.system",
    items: [
      { page: "logs" as Page, icon: ScrollText, key: "nav.logs" },
      { page: "settings" as Page, icon: Settings2, key: "nav.settings" },
    ],
  },
];

type WorkerState = {
  alive: boolean;
  status?: string;
  current_step?: string;
  current_proxy?: string;
};

export function Sidebar({
  page,
  onNavigate,
  worker,
  configured,
}: {
  page: Page;
  onNavigate: (page: Page) => void;
  worker: WorkerState;
  configured: boolean;
}) {
  const { t } = useI18n();

  return (
    <aside className="flex h-full w-[228px] shrink-0 flex-col border-r border-border bg-panel/40">
      <div className="flex h-14 items-center gap-2.5 px-4">
        <div className="relative grid h-8 w-8 place-items-center rounded-md bg-primary/15 text-primary">
          <Server className="h-4 w-4" />
          <span className="absolute -right-0.5 -top-0.5 h-1.5 w-1.5 rounded-full bg-success" />
        </div>
        <div className="min-w-0">
          <p className="truncate text-[13px] font-semibold leading-none">
            {t("app.name")}
          </p>
          <p className="mt-1 truncate text-[10px] leading-none text-muted-foreground">
            {t("app.tagline")}
          </p>
        </div>
      </div>

      <nav className="flex-1 space-y-5 overflow-y-auto px-2.5 py-3">
        {NAV.map((group) => (
          <div key={group.section}>
            <p className="px-2 pb-1.5 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/70">
              {t(group.section)}
            </p>
            <ul className="space-y-0.5">
              {group.items.map((item) => {
                const Icon = item.icon;
                const active = page === item.page;
                return (
                  <li key={item.page}>
                    <button
                      onClick={() => onNavigate(item.page)}
                      className={cn(
                        "group relative flex w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-[13px] transition-colors",
                        active
                          ? "text-foreground"
                          : "text-muted-foreground hover:bg-secondary/60 hover:text-foreground",
                      )}
                    >
                      {active && (
                        <motion.span
                          layoutId="nav-active"
                          className="absolute inset-0 rounded-md bg-secondary"
                          transition={{ type: "spring", stiffness: 420, damping: 34 }}
                        />
                      )}
                      <Icon
                        className={cn(
                          "relative z-10 h-3.5 w-3.5",
                          active ? "text-primary" : "",
                        )}
                      />
                      <span className="relative z-10">{t(item.key)}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>

      <div className="border-t border-border p-3">
        <div className="rounded-md border border-border bg-card/70 p-2.5">
          <div className="flex items-center justify-between">
            <span className="text-[10px] uppercase tracking-widest text-muted-foreground">
              {t("topbar.worker")}
            </span>
            <span
              className={cn(
                "flex items-center gap-1 text-[10px] font-medium",
                worker.alive ? "text-success" : "text-muted-foreground",
              )}
            >
              <Activity className="h-3 w-3" />
              {worker.alive ? t("topbar.workerAlive") : t("topbar.workerOffline")}
            </span>
          </div>
          <p className="mt-1.5 truncate font-mono text-[10px] text-muted-foreground">
            {worker.alive
              ? worker.current_step || worker.status || t("state.sleep")
              : "—"}
          </p>
          <div className="mt-2 flex items-center gap-1.5 border-t border-border/70 pt-2">
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                configured ? "bg-success" : "bg-warning",
              )}
            />
            <span className="truncate text-[10px] text-muted-foreground">
              {configured ? t("topbar.configured") : t("topbar.notConfigured")}
            </span>
          </div>
        </div>
      </div>
    </aside>
  );
}