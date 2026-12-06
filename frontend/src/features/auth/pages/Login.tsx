import { useEffect, useState, type FormEvent } from "react";
import { ArrowLeft, Loader2 } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Input } from "@/shared/ui/input";
import { Label } from "@/shared/ui/label";
import { api, ApiError, tokenKey } from "@/shared/lib/api";
import { useI18n } from "@/shared/lib/i18n";

/** `reghub_onboarded`, with `af.onboarded` kept for older local installs. */
function onboarded(): boolean {
  return (
    localStorage.getItem("reghub_onboarded") === "1" ||
    localStorage.getItem("af.onboarded") === "1"
  );
}

export function Login() {
  const { t } = useI18n();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // An already-valid session should not see the form again.
  useEffect(() => {
    let active = true;
    if (!localStorage.getItem(tokenKey)) return;
    api
      .me()
      .then(() => {
        if (active) location.replace(onboarded() ? "/dashboard" : "/onboarding");
      })
      .catch(() => {
        /* the interceptor clears the stale token */
      });
    return () => {
      active = false;
    };
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!username.trim() || !password || busy) return;
    setBusy(true);
    setError("");
    try {
      const { token } = await api.login(username.trim(), password);
      localStorage.setItem(tokenKey, token);
      location.replace(onboarded() ? "/dashboard" : "/onboarding");
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 401
          ? "auth.invalid"
          : "auth.network",
      );
      setBusy(false);
    }
  }

  return (
    <main className="grid min-h-screen place-items-center bg-background p-4">
      <form
        onSubmit={submit}
        className="w-full max-w-sm space-y-5 rounded-lg border bg-card p-7 text-card-foreground"
      >
        <h1 className="text-2xl font-semibold">{t("auth.title")}</h1>
        <div>
          <Label htmlFor="username">{t("auth.username")}</Label>
          <Input
            id="username"
            autoComplete="username"
            autoFocus
            required
            value={username}
            onChange={(event) => setUsername(event.target.value)}
          />
        </div>
        <div>
          <Label htmlFor="password">{t("auth.password")}</Label>
          <Input
            id="password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {t(error)}
          </p>
        )}
        <Button className="w-full" disabled={busy || !username.trim() || !password}>
          {busy && <Loader2 className="animate-spin" />}
          {t(busy ? "auth.busy" : "auth.enter")}
        </Button>
        <a
          href="/"
          className="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft size={15} />
          {t("auth.home")}
        </a>
      </form>
    </main>
  );
}
