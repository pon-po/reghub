import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ArrowLeft, ArrowRight, Check, Server, Sparkles } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Label } from "@/shared/ui/label";
import { ACCENTS, useAppearance } from "@/shared/lib/appearance";
import { useI18n } from "@/shared/lib/i18n";
import { api } from "@/shared/lib/api";
import { cn } from "@/shared/lib/utils";

export function Onboarding({ onDone }: { onDone: () => void }) {
  const { t, lang, setLang } = useI18n();
  const appearance = useAppearance();
  const [step, setStep] = useState(0);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const total = 3;

  const finish = async () => {
    setBusy(true);
    try {
      const payload = await api.settings();
      // `config` is free-form JSON on the wire; the settings screen owns the
      // shape, so this is the one place that asserts it before editing.
      const next = structuredClone(payload.config) as {
        [section: string]: unknown;
        general?: Record<string, unknown>;
      };
      next.general = {
        ...(next.general ?? {}),
        onboarded: true,
        default_language: lang,
        theme: appearance.theme,
        style: appearance.style,
        accent: appearance.accent,
        ...(password ? { default_password: password } : {}),
      };
      await api.saveSettings(next);
    } catch {
      /* the UI still opens; settings can be fixed later */
    } finally {
      localStorage.setItem("af.onboarded", "1");
      setBusy(false);
      onDone();
    }
  };

  const steps = [
    {
      title: t("onboarding.langTitle"),
      hint: t("onboarding.langHint"),
      body: (
        <div className="space-y-3">
          {(["ru", "en"] as const).map((code) => (
            <button
              key={code}
              onClick={() => setLang(code)}
              className={cn(
                "flex w-full items-center justify-between rounded-lg border px-4 py-3 text-left transition-colors",
                lang === code
                  ? "border-primary/50 bg-primary/[0.08]"
                  : "border-border hover:bg-secondary/40",
              )}
            >
              <div>
                <p className="text-sm font-medium">
                  {code === "ru" ? "Русский" : "English"}
                </p>
                <p className="mt-0.5 text-[11px] text-muted-foreground">
                  {code === "ru"
                    ? "Интерфейс и уведомления на русском"
                    : "Interface and notifications in English"}
                </p>
              </div>
              {lang === code && (
                <span className="grid h-5 w-5 place-items-center rounded-full bg-primary text-primary-foreground">
                  <Check className="h-3 w-3" />
                </span>
              )}
            </button>
          ))}
        </div>
      ),
    },
    {
      title: t("onboarding.styleTitle"),
      hint: t("onboarding.styleHint"),
      body: (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-2">
            {(["strict", "warm"] as const).map((style) => (
              <button
                key={style}
                onClick={() => appearance.setStyle(style)}
                className={cn(
                  "rounded-lg border p-3 text-left transition-colors",
                  appearance.style === style
                    ? "border-primary/50 bg-primary/[0.08]"
                    : "border-border hover:bg-secondary/40",
                )}
              >
                <div
                  className={cn(
                    "mb-2 h-10 border border-border/70 bg-secondary/50",
                    style === "strict" ? "rounded-sm" : "rounded-xl",
                  )}
                />
                <p className="text-[12px] font-medium">
                  {t(`settings.style.${style}`)}
                </p>
              </button>
            ))}
          </div>

          <div>
            <Label>{t("onboarding.accentTitle")}</Label>
            <p className="mb-2 mt-1 text-[11px] text-muted-foreground">
              {t("onboarding.accentHint")}
            </p>
            <div className="flex gap-2">
              {ACCENTS.map((accent) => (
                <button
                  key={accent.id}
                  onClick={() => appearance.setAccent(accent.id)}
                  className={cn(
                    "grid h-9 w-9 place-items-center rounded-full border-2 transition-transform hover:scale-105",
                    appearance.accent === accent.id
                      ? "border-foreground/50"
                      : "border-transparent",
                  )}
                  title={accent.label}
                >
                  <span
                    className="h-6 w-6 rounded-full"
                    style={{ background: accent.swatch }}
                  />
                </button>
              ))}
            </div>
          </div>

          <div className="rounded-lg border border-border bg-panel/50 p-3">
            <p className="text-[10px] uppercase tracking-widest text-muted-foreground">
              preview
            </p>
            <div className="mt-2 flex items-center gap-2">
              <Button size="sm">{t("onboarding.next")}</Button>
              <Button size="sm" variant="outline">
                {t("common.cancel")}
              </Button>
              <span className="ml-auto flex items-center gap-1 text-[11px] text-primary">
                <Sparkles className="h-3 w-3" />
                {appearance.accent}
              </span>
            </div>
          </div>
        </div>
      ),
    },
    {
      title: t("onboarding.doneTitle"),
      hint: t("onboarding.doneHint"),
      body: (
        <div className="space-y-3">
          <div>
            <Label htmlFor="onboard-password">
              {t("settings.defaultPassword")}
            </Label>
            <Input
              id="onboard-password"
              type="password"
              className="mt-1.5 font-mono"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder={t("common.optional")}
            />
          </div>
        </div>
      ),
    },
  ];

  const current = steps[step];

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-background p-6">
      <div className="pointer-events-none absolute inset-0 grid-lines opacity-[0.18]" />
      <div className="pointer-events-none absolute left-1/2 top-0 h-[420px] w-[620px] -translate-x-1/2 rounded-full bg-primary/15 blur-[120px]" />

      <motion.div
        initial={{ opacity: 0, y: 14 }}
        animate={{ opacity: 1, y: 0 }}
        className="relative w-full max-w-[520px] rounded-xl border border-border bg-card/90 p-6 shadow-glow backdrop-blur"
      >
        <div className="mb-5 flex items-center gap-3">
          <div className="grid h-10 w-10 place-items-center rounded-lg bg-primary/15 text-primary">
            <Server className="h-5 w-5" />
          </div>
          <div>
            <p className="text-sm font-semibold leading-none">{t("onboarding.welcome")}</p>
            <p className="mt-1 text-[11px] text-muted-foreground">
              {t("onboarding.subtitle")}
            </p>
          </div>
          <span className="ml-auto font-mono text-[10px] text-muted-foreground">
            {t("onboarding.step", { n: step + 1, total })}
          </span>
        </div>

        <div className="mb-4 flex gap-1">
          {Array.from({ length: total }).map((_, index) => (
            <div
              key={index}
              className={cn(
                "h-1 flex-1 rounded-full transition-colors",
                index <= step ? "bg-primary" : "bg-secondary",
              )}
            />
          ))}
        </div>

        <AnimatePresence mode="wait">
          <motion.div
            key={step}
            initial={{ opacity: 0, x: 12 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -12 }}
            transition={{ duration: 0.18 }}
          >
            <h2 className="text-[15px] font-semibold">{current.title}</h2>
            <p className="mb-4 mt-1 text-[11.5px] leading-relaxed text-muted-foreground">
              {current.hint}
            </p>
            {current.body}
          </motion.div>
        </AnimatePresence>

        <div className="mt-6 flex items-center gap-2">
          {step > 0 ? (
            <Button variant="ghost" size="sm" onClick={() => setStep((s) => s - 1)}>
              <ArrowLeft className="h-3.5 w-3.5" />
              {t("onboarding.back")}
            </Button>
          ) : (
            <Button variant="ghost" size="sm" onClick={finish}>
              {t("onboarding.skip")}
            </Button>
          )}
          <div className="ml-auto flex items-center gap-2">
            {step < total - 1 ? (
              <Button size="sm" onClick={() => setStep((s) => s + 1)}>
                {t("onboarding.next")}
                <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            ) : (
              <Button size="sm" onClick={finish} disabled={busy}>
                <Check className="h-3.5 w-3.5" />
                {t("onboarding.finish")}
              </Button>
            )}
          </div>
        </div>
      </motion.div>
    </div>
  );
}