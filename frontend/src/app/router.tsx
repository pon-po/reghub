import { AnimatePresence, motion } from "framer-motion";
import { AccountsPage } from "@/features/accounts/pages/Accounts";
import { ConsolePage } from "@/features/console/pages/Console";
import { DashboardPage } from "@/features/dashboard/pages/Dashboard";
import { LogsPage } from "@/features/logs/pages/Logs";
import { ProvidersPage } from "@/features/providers/pages/Providers";
import { ProxiesPage } from "@/features/proxies/pages/Proxies";
import { QueuePage } from "@/features/queue/pages/Queue";
import { SettingsPage } from "@/features/settings/pages/Settings";
import type { Page } from "@/shared/lib/router";
import { PAGE_FADE_S } from "@/shared/config/app";

type PageContentProps = {
  page: Page;
  param: string | null;
  hiddenWidgets: string[];
  reloadKey: number;
  onNavigate: (page: Page, param?: string | null) => void;
  onTaskStarted: () => void;
  onOpenConsole: (id: string) => void;
  onBack: () => void;
  onSettingsSaved: () => void;
};

/**
 * The single page switch. `App` owns the shell (sidebar, topbar, polling);
 * this module owns which feature page fills the content area.
 */
export function PageContent({
  page,
  param,
  hiddenWidgets,
  reloadKey,
  onNavigate,
  onTaskStarted,
  onOpenConsole,
  onBack,
  onSettingsSaved,
}: PageContentProps) {
  return (
    <AnimatePresence mode="wait">
      <motion.div
        key={page}
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -6 }}
        transition={{ duration: PAGE_FADE_S }}
      >
        {page === "dashboard" && (
          <DashboardPage
            hiddenWidgets={hiddenWidgets}
            onNavigate={onNavigate}
            onTaskStarted={onTaskStarted}
          />
        )}
        {page === "accounts" && <AccountsPage />}
        {page === "queue" && (
          <QueuePage
            reloadKey={reloadKey}
            preselect={param}
            onOpenConsole={onOpenConsole}
          />
        )}
        {page === "console" &&
          (param ? (
            <ConsolePage taskId={param} onBack={onBack} />
          ) : (
            <QueuePage reloadKey={reloadKey} onOpenConsole={onOpenConsole} />
          ))}
        {page === "providers" && (
          <ProvidersPage onUse={(slug) => onNavigate("queue", slug)} />
        )}
        {page === "proxies" && <ProxiesPage />}
        {page === "logs" && <LogsPage />}
        {page === "settings" && <SettingsPage onSaved={onSettingsSaved} />}
      </motion.div>
    </AnimatePresence>
  );
}
