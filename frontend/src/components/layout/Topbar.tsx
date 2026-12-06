import { Languages, LogOut, Moon, Play, Sun } from "lucide-react";
import { api, tokenKey } from "@/shared/lib/api";
import { Button } from "@/shared/ui/button";
import { StatusDot } from "@/shared/ui/badge";
import { useAppearance } from "@/shared/lib/appearance";
import { useI18n } from "@/shared/lib/i18n";
import { cn } from "@/shared/lib/utils";
import type { Page } from "@/shared/lib/router";

const TITLES: Record<Page, { title: string; subtitle: string }> = {
  dashboard: { title: "dashboard.title", subtitle: "dashboard.subtitle" },
  accounts: { title: "accounts.title", subtitle: "accounts.subtitle" },
  queue: { title: "queue.title", subtitle: "queue.subtitle" },
  console: { title: "console.title", subtitle: "queue.subtitle" },
  providers: { title: "providers.title", subtitle: "providers.subtitle" },
  proxies: { title: "proxies.title", subtitle: "proxies.subtitle" },
  logs: { title: "logs.title", subtitle: "logs.subtitle" },
  settings: { title: "settings.title", subtitle: "settings.subtitle" },
};

export function Topbar({
  username,
  page,
  workerAlive,
  onStartWorker,
  configured,
  onOpenSettings,
}: {
  username: string;
  page: Page;
  workerAlive: boolean;
  onStartWorker: () => void;
  configured: boolean;
  onOpenSettings: () => void;
}) {
  const { t, lang, setLang } = useI18n();
  const { theme, toggleTheme } = useAppearance();
  const meta = TITLES[page];

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-border bg-background/80 px-5 backdrop-blur">
      <div className="min-w-0">
        <h1 className="truncate text-sm font-semibold leading-tight">
          {t(meta.title)}
        </h1>
        <p className="truncate text-[11px] leading-tight text-muted-foreground">
          {t(meta.subtitle)}
        </p>
      </div>

      <div className="flex items-center gap-1.5">
        <span className="max-w-24 truncate text-xs" title={username}>
          {username}
        </span>
        <Button
          size="icon"
          variant="ghost"
          aria-label={t("auth.logout")}
          title={t("auth.logout")}
          onClick={async () => {
            try {
              await api.logout();
            } catch {
              /* the local session still has to end */
            }
            localStorage.removeItem(tokenKey);
            location.replace("/");
          }}
        >
          <LogOut />
        </Button>
        <button
          onClick={onOpenSettings}
          className={cn(
            "mr-1 flex h-8 items-center gap-1.5 rounded-full border px-2.5 text-[11px] font-medium transition-colors",
            configured
              ? "border-success/30 bg-success/10 text-success hover:bg-success/15"
              : "border-warning/30 bg-warning/10 text-warning hover:bg-warning/15",
          )}
          title={t("topbar.settingsHint")}
        >
          <StatusDot
            variant={configured ? "success" : "warning"}
            pulse={!configured}
          />
          {configured ? t("topbar.configured") : t("topbar.notConfigured")}
        </button>

        <div
          className={cn(
            "flex h-8 items-center gap-1.5 rounded-full border border-border px-2.5 text-[11px]",
            workerAlive ? "text-success" : "text-muted-foreground",
          )}
        >
          <StatusDot variant={workerAlive ? "success" : "outline"} pulse={workerAlive} />
          {workerAlive ? t("topbar.workerAlive") : t("topbar.workerOffline")}
          {!workerAlive && (
            <Button
              size="icon-sm"
              variant="subtle"
              className="ml-1 h-5 w-5 rounded-full"
              onClick={onStartWorker}
              title={t("topbar.startWorker")}
            >
              <Play className="h-2.5 w-2.5" />
            </Button>
          )}
        </div>

        <Button
          variant="ghost"
          size="icon"
          onClick={() => setLang(lang === "ru" ? "en" : "ru")}
          title={t("topbar.language")}
          className="h-8 w-8"
        >
          <Languages className="h-4 w-4" />
          <span className="sr-only">{t("topbar.language")}</span>
        </Button>

        <Button
          variant="ghost"
          size="icon"
          onClick={toggleTheme}
          title={t("topbar.theme")}
          className="h-8 w-8"
        >
          {theme === "dark" ? (
            <Moon className="h-4 w-4" />
          ) : (
            <Sun className="h-4 w-4" />
          )}
          <span className="sr-only">{t("topbar.theme")}</span>
        </Button>
      </div>
    </header>
  );
}
