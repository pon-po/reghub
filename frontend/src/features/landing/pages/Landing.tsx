import { lazy, Suspense } from "react";
import { motion, useReducedMotion } from "framer-motion";
import {
  ArrowRight,
  KeyRound,
  ListOrdered,
  Server,
  Terminal,
} from "lucide-react";
import { Button } from "@/shared/ui/button";
import { useI18n } from "@/shared/lib/i18n";

// three is ~470 kB; keeping it out of the first chunk leaves the landing text
// interactive before the canvas arrives.
const Network = lazy(() => import("@/features/landing/components/NodeNetwork"));

const FEATURES = [
  ["queue", ListOrdered],
  ["console", Terminal],
  ["keys", KeyRound],
  ["server", Server],
] as const;

/** Public page. Dark is the house theme, but every colour is a CSS variable,
 * so it follows the appearance switch like the rest of the panel. */
export function Landing() {
  const { t, lang, setLang } = useI18n();
  const reduced = useReducedMotion();
  const rise = {
    hidden: { opacity: 0, y: reduced ? 0 : 12 },
    shown: { opacity: 1, y: 0 },
  };

  return (
    <main className="h-screen overflow-y-auto bg-background text-foreground">
      <section className="relative isolate flex min-h-[94svh] items-end overflow-hidden border-b px-6 pb-16 md:items-center md:px-16 md:py-16">
        <div className="absolute inset-x-0 top-0 -z-10 h-1/2 md:inset-y-0 md:left-[43%] md:h-full">
          <Suspense fallback={null}>
            <Network />
          </Suspense>
        </div>

        <motion.div
          initial={reduced ? false : "hidden"}
          animate="shown"
          transition={{ staggerChildren: 0.12 }}
          className="pointer-events-none mx-auto w-full max-w-6xl space-y-6 text-center md:text-left"
        >
          <motion.h1
            variants={rise}
            transition={{ duration: 0.55 }}
            className="text-6xl font-semibold tracking-tight md:text-8xl"
          >
            {t("landing.name")}
          </motion.h1>
          <motion.p
            variants={rise}
            transition={{ duration: 0.55 }}
            className="mx-auto max-w-md text-lg text-muted-foreground md:mx-0"
          >
            {t("landing.subtitle")}
          </motion.p>
          <motion.div
            variants={rise}
            transition={{ duration: 0.55 }}
            className="pointer-events-auto flex flex-wrap justify-center gap-3 md:justify-start"
          >
            <Button
              asChild
              size="lg"
              className="motion-safe:transition-transform motion-safe:hover:-translate-y-0.5 hover:shadow-glow"
            >
              <a href="/login">
                {t("auth.enter")}
                <ArrowRight />
              </a>
            </Button>
            {import.meta.env.VITE_DOCS_ENABLED === "1" && (
              <Button asChild size="lg" variant="outline">
                <a href="/docs">{t("landing.docs")}</a>
              </Button>
            )}
          </motion.div>
        </motion.div>
      </section>

      <section className="mx-auto grid max-w-6xl gap-4 px-6 py-8 sm:grid-cols-2 lg:grid-cols-4">
        {FEATURES.map(([key, Icon]) => (
          <motion.article
            key={key}
            initial={reduced ? false : "hidden"}
            whileInView="shown"
            variants={rise}
            transition={{ duration: 0.5 }}
            viewport={{ once: true, amount: 0.4 }}
            className="rounded-lg border bg-card p-5"
          >
            <Icon className="mb-5 text-primary" />
            <h2 className="font-semibold">{t(`landing.${key}`)}</h2>
            <p className="mt-2 text-sm text-muted-foreground">
              {t(`landing.${key}Text`)}
            </p>
          </motion.article>
        ))}
      </section>

      <footer className="flex items-center justify-between border-t px-6 py-5 text-sm text-muted-foreground">
        <span>{t("landing.rights", { year: new Date().getFullYear() })}</span>
        <div role="group" aria-label={t("landing.language")}>
          {(["ru", "en"] as const).map((code) => (
            <Button
              key={code}
              size="sm"
              variant={code === lang ? "secondary" : "ghost"}
              aria-pressed={code === lang}
              onClick={() => setLang(code)}
            >
              {code.toUpperCase()}
            </Button>
          ))}
        </div>
      </footer>
    </main>
  );
}
