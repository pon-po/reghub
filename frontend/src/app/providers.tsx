import type { ReactNode } from "react";
import { AppearanceProvider } from "@/shared/lib/appearance";
import { I18nProvider } from "@/shared/lib/i18n";
import { ToastProvider } from "@/shared/ui/toast";

/** Global contexts, in the order they depend on each other. */
export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <AppearanceProvider>
      <I18nProvider>
        <ToastProvider>{children}</ToastProvider>
      </I18nProvider>
    </AppearanceProvider>
  );
}
