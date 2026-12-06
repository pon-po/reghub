import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertOctagon,
  Bot,
  Check,
  Eye,
  EyeOff,
  FileCode2,
  LayoutDashboard,
  Loader2,
  Mail,
  Network,
  RotateCcw,
  Save,
  Settings2,
  Sparkles,
} from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/shared/ui/card";
import { Input } from "@/shared/ui/input";
import { Label } from "@/shared/ui/label";
import { Switch } from "@/shared/ui/switch";
import { Select } from "@/shared/ui/select";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/shared/ui/tabs";
import { useToast } from "@/shared/ui/toast";
import { ACCENTS, useAppearance } from "@/shared/lib/appearance";
import { useI18n } from "@/shared/lib/i18n";
import { api } from "@/shared/lib/api";
import { cn } from "@/shared/lib/utils";

type Config = Record<string, any>;

const SECRET_SET = "__SET__";

const WIDGET_IDS = [
  "accounts",
  "success_rate",
  "queue",
  "proxies",
  "activity",
  "recent",
  "task_queue",
  "worker",
  "system",
] as const;

export function SettingsPage({ onSaved }: { onSaved: () => void }) {
  const { t, lang, setLang } = useI18n();
  const toast = useToast();
  const appearance = useAppearance();
  const [config, setConfig] = useState<Config | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState<"mail" | "tg" | null>(null);
  const [revealToken, setRevealToken] = useState(false);

  const load = useCallback(async () => {
    try {
      const payload = await api.settings();
      setConfig(payload.config);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    }
  }, [t, toast]);

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const update = (section: string, key: string, value: unknown) =>
    setConfig((prev) =>
      prev
        ? {
            ...prev,
            [section]: { ...(prev[section] ?? {}), [key]: value },
          }
        : prev,
    );

  const save = async (quiet = false) => {
    if (!config) return false;
    setSaving(true);
    try {
      const payload = structuredClone(config);
      // Keep the appearance in sync with the backend copy too.
      payload.general.theme = appearance.theme;
      payload.general.style = appearance.style;
      payload.general.accent = appearance.accent;
      payload.general.default_language = lang;
      const saved = await api.saveSettings(payload);
      setConfig(saved.config);
      if (!quiet) toast.success(t("settings.saved"));
      onSaved();
      return true;
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const reset = async () => {
    if (!window.confirm(t("settings.resetConfirm"))) return;
    try {
      const payload = await api.resetSettings();
      setConfig(payload.config);
      toast.success(t("settings.saved"));
      onSaved();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    }
  };

  const testMail = async () => {
    setTesting("mail");
    try {
      // The endpoint reads the saved config, and the operator is looking at
      // the unsaved form: test what is on screen, not what was there before.
      if (!(await save(true))) return;
      const result = await api.mailTest();
      if (result.ok) toast.success(t("settings.mailOk", { address: result.address }));
      else toast.error(result.error);
    } finally {
      setTesting(null);
    }
  };

  const testTelegram = async () => {
    setTesting("tg");
    try {
      const result = await api.telegramTest();
      if (result.ok) toast.success(t("settings.tgOk"));
      else toast.error(result.error);
    } finally {
      setTesting(null);
    }
  };

  const hidden = useMemo<string[]>(
    () => config?.dashboard?.hidden_widgets ?? [],
    [config],
  );

  if (!config) {
    return (
      <Card>
        <CardContent className="flex items-center gap-2 py-16 text-xs text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          {t("common.loading")}
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-[11px] text-muted-foreground">
          {t("settings.secretEnv")}
        </p>
        <div className="ml-auto flex items-center gap-1.5">
          <Button variant="outline" size="sm" onClick={reset}>
            <RotateCcw className="h-3.5 w-3.5" />
            {t("settings.reset")}
          </Button>
          <Button size="sm" onClick={() => void save()} disabled={saving}>
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Save className="h-3.5 w-3.5" />
            )}
            {t("common.save")}
          </Button>
        </div>
      </div>

      <Tabs defaultValue="general">
        <TabsList className="flex-wrap">
          <TabsTrigger value="general">
            <Settings2 className="h-3 w-3" />
            {t("settings.tab.general")}
          </TabsTrigger>
          <TabsTrigger value="telegram">
            <Bot className="h-3 w-3" />
            {t("settings.tab.telegram")}
          </TabsTrigger>
          <TabsTrigger value="mail">
            <Mail className="h-3 w-3" />
            {t("settings.tab.mail")}
          </TabsTrigger>
          <TabsTrigger value="proxies">
            <Network className="h-3 w-3" />
            {t("settings.tab.proxies")}
          </TabsTrigger>
          <TabsTrigger value="dashboard">
            <LayoutDashboard className="h-3 w-3" />
            {t("settings.tab.dashboard")}
          </TabsTrigger>
          <TabsTrigger value="advanced">
            <Sparkles className="h-3 w-3" />
            {t("settings.tab.advanced")}
          </TabsTrigger>
        </TabsList>

        <TabsContent value="general">
          <Card>
            <CardContent className="grid gap-4 p-4 sm:grid-cols-2">
              <div>
                <Label>{t("settings.language")}</Label>
                <div className="mt-1.5 flex gap-1.5">
                  {(["ru", "en"] as const).map((code) => (
                    <Button
                      key={code}
                      size="sm"
                      variant={lang === code ? "default" : "outline"}
                      onClick={() => setLang(code)}
                    >
                      {code.toUpperCase()}
                    </Button>
                  ))}
                </div>
              </div>

              <div>
                <Label>{t("settings.theme")}</Label>
                <div className="mt-1.5 flex gap-1.5">
                  {(["dark", "light"] as const).map((mode) => (
                    <Button
                      key={mode}
                      size="sm"
                      variant={appearance.theme === mode ? "default" : "outline"}
                      onClick={() => appearance.setTheme(mode)}
                    >
                      {t(`topbar.${mode}`)}
                    </Button>
                  ))}
                </div>
              </div>

              <div>
                <Label>{t("settings.style")}</Label>
                <div className="mt-1.5 flex gap-1.5">
                  {(["strict", "warm"] as const).map((style) => (
                    <Button
                      key={style}
                      size="sm"
                      variant={appearance.style === style ? "default" : "outline"}
                      onClick={() => appearance.setStyle(style)}
                    >
                      {t(`settings.style.${style}`)}
                    </Button>
                  ))}
                </div>
              </div>

              <div>
                <Label>{t("settings.accent")}</Label>
                <div className="mt-1.5 flex gap-1.5">
                  {ACCENTS.map((accent) => (
                    <button
                      key={accent.id}
                      onClick={() => appearance.setAccent(accent.id)}
                      className={cn(
                        "grid h-8 w-8 place-items-center rounded-md border transition-transform hover:scale-105",
                        appearance.accent === accent.id
                          ? "border-foreground/40"
                          : "border-border",
                      )}
                      title={accent.label}
                    >
                      <span
                        className="h-4 w-4 rounded-full"
                        style={{ background: accent.swatch }}
                      />
                    </button>
                  ))}
                </div>
              </div>

              <div className="sm:col-span-2">
                <Label htmlFor="default-password">
                  {t("settings.defaultPassword")}
                </Label>
                <Input
                  id="default-password"
                  type="password"
                  className="mt-1.5 font-mono"
                  value={config.general?.default_password ?? ""}
                  onChange={(event) =>
                    update("general", "default_password", event.target.value)
                  }
                />
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="telegram">
          <Card>
            <CardContent className="grid gap-4 p-4 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <Label htmlFor="tg-token">{t("settings.tgToken")}</Label>
                <div className="mt-1.5 flex gap-1.5">
                  <Input
                    id="tg-token"
                    type={revealToken ? "text" : "password"}
                    className="font-mono"
                    value={config.telegram?.bot_token ?? ""}
                    placeholder={
                      config.telegram?.bot_token === SECRET_SET
                        ? t("settings.secretSet")
                        : ""
                    }
                    onChange={(event) =>
                      update("telegram", "bot_token", event.target.value)
                    }
                  />
                  <Button
                    variant="outline"
                    size="icon"
                    onClick={() => setRevealToken((v) => !v)}
                    title={t("settings.secretHint")}
                  >
                    {revealToken ? (
                      <EyeOff className="h-3.5 w-3.5" />
                    ) : (
                      <Eye className="h-3.5 w-3.5" />
                    )}
                  </Button>
                </div>
              </div>
              <div>
                <Label htmlFor="tg-owner">{t("settings.tgOwner")}</Label>
                <Input
                  id="tg-owner"
                  className="mt-1.5 font-mono"
                  value={config.telegram?.owner_id ?? ""}
                  onChange={(event) =>
                    update("telegram", "owner_id", event.target.value)
                  }
                />
              </div>
              <div>
                <Label htmlFor="tg-group">{t("settings.tgGroup")}</Label>
                <Input
                  id="tg-group"
                  className="mt-1.5 font-mono"
                  value={config.telegram?.group_chat_id ?? ""}
                  onChange={(event) =>
                    update("telegram", "group_chat_id", event.target.value)
                  }
                />
              </div>
              <label className="flex items-center justify-between rounded-md border border-border bg-panel/40 px-3 py-2">
                <span className="text-[12px]">{t("settings.tgEnabled")}</span>
                <Switch
                  checked={Boolean(config.telegram?.enabled)}
                  onCheckedChange={(value) =>
                    update("telegram", "enabled", value)
                  }
                />
              </label>
              <div className="flex items-end">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={testTelegram}
                  disabled={testing === "tg"}
                >
                  {testing === "tg" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Check className="h-3.5 w-3.5" />
                  )}
                  {t("settings.tgTest")}
                </Button>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="mail">
          <Card>
            <CardContent className="grid gap-4 p-4 sm:grid-cols-2">
              <div>
                <Label>{t("settings.mailProvider")}</Label>
                <div className="mt-1.5">
                  <Select
                    value={config.temp_mail?.provider ?? "dropmail"}
                    onChange={(event) =>
                      update("temp_mail", "provider", event.target.value)
                    }
                    options={[
                      { value: "dropmail", label: "dropmail.me" },
                      { value: "tempmail", label: "temp.tf" },
                    ]}
                  />
                </div>
              </div>
              <div>
                <Label htmlFor="mail-base">{t("settings.mailBase")}</Label>
                <Input
                  id="mail-base"
                  className="mt-1.5 font-mono"
                  value={config.temp_mail?.base_url ?? ""}
                  onChange={(event) =>
                    update("temp_mail", "base_url", event.target.value)
                  }
                />
              </div>
              {(config.temp_mail?.provider ?? "dropmail") === "dropmail" && (
                <div className="sm:col-span-2">
                  <Label htmlFor="mail-key">{t("settings.mailKey")}</Label>
                  <Input
                    id="mail-key"
                    type="password"
                    className="mt-1.5 font-mono"
                    value={
                      config.temp_mail?.api_key === SECRET_SET
                        ? ""
                        : config.temp_mail?.api_key ?? ""
                    }
                    placeholder={
                      config.temp_mail?.api_key === SECRET_SET
                        ? t("settings.secretSet")
                        : "af_..."
                    }
                    onChange={(event) =>
                      update("temp_mail", "api_key", event.target.value)
                    }
                  />
                </div>
              )}
              <div>
                <Label htmlFor="poll">{t("settings.mailPoll")}</Label>
                <Input
                  id="poll"
                  type="number"
                  className="mt-1.5 font-mono"
                  value={config.temp_mail?.poll_interval_sec ?? 5}
                  onChange={(event) =>
                    update(
                      "temp_mail",
                      "poll_interval_sec",
                      Number(event.target.value) || 5,
                    )
                  }
                />
              </div>
              <div>
                <Label htmlFor="timeout">{t("settings.mailTimeout")}</Label>
                <Input
                  id="timeout"
                  type="number"
                  className="mt-1.5 font-mono"
                  value={config.temp_mail?.poll_timeout_sec ?? 300}
                  onChange={(event) =>
                    update(
                      "temp_mail",
                      "poll_timeout_sec",
                      Number(event.target.value) || 300,
                    )
                  }
                />
              </div>
              <div className="sm:col-span-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={testMail}
                  disabled={testing === "mail"}
                >
                  {testing === "mail" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Mail className="h-3.5 w-3.5" />
                  )}
                  {t("settings.mailTest")}
                </Button>
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="proxies">
          <Card>
            <CardContent className="grid gap-4 p-4 sm:grid-cols-2">
              <div>
                <Label htmlFor="proxy-file">{t("settings.proxyFile")}</Label>
                <Input
                  id="proxy-file"
                  className="mt-1.5 font-mono"
                  value={config.proxies?.file ?? ""}
                  onChange={(event) =>
                    update("proxies", "file", event.target.value)
                  }
                />
              </div>
              <div>
                <Label htmlFor="proxy-timeout">
                  {t("settings.proxyTimeout")}
                </Label>
                <Input
                  id="proxy-timeout"
                  type="number"
                  className="mt-1.5 font-mono"
                  value={config.proxies?.check_timeout_sec ?? 10}
                  onChange={(event) =>
                    update(
                      "proxies",
                      "check_timeout_sec",
                      Number(event.target.value) || 10,
                    )
                  }
                />
              </div>
              <div>
                <Label htmlFor="proxy-parallel">
                  {t("settings.proxyParallel")}
                </Label>
                <Input
                  id="proxy-parallel"
                  type="number"
                  className="mt-1.5 font-mono"
                  value={config.proxies?.parallel_checks ?? 10}
                  onChange={(event) =>
                    update(
                      "proxies",
                      "parallel_checks",
                      Number(event.target.value) || 10,
                    )
                  }
                />
              </div>
              <label className="flex items-center justify-between rounded-md border border-border bg-panel/40 px-3 py-2">
                <span className="text-[12px]">{t("settings.proxyAuto")}</span>
                <Switch
                  checked={Boolean(config.proxies?.auto_check_on_start)}
                  onCheckedChange={(value) =>
                    update("proxies", "auto_check_on_start", value)
                  }
                />
              </label>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="dashboard">
          <Card>
            <CardHeader>
              <CardTitle>{t("settings.hiddenWidgets")}</CardTitle>
            </CardHeader>
            <CardContent className="grid gap-2 sm:grid-cols-2">
              {WIDGET_IDS.map((id) => (
                <label
                  key={id}
                  className="flex items-center justify-between rounded-md border border-border bg-panel/40 px-3 py-2"
                >
                  <span className="text-[12px]">{t(`widget.${id}`)}</span>
                  <Switch
                    checked={!hidden.includes(id)}
                    onCheckedChange={(value) => {
                      const next = value
                        ? hidden.filter((item) => item !== id)
                        : [...hidden, id];
                      setConfig((prev) =>
                        prev
                          ? {
                              ...prev,
                              dashboard: {
                                ...(prev.dashboard ?? {}),
                                hidden_widgets: next,
                              },
                            }
                          : prev,
                      );
                    }}
                  />
                </label>
              ))}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="advanced">
          <div className="space-y-3">
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-1.5">
                  <FileCode2 className="h-3.5 w-3.5" />
                  {t("settings.outputTitle")}
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <p className="text-[11.5px] leading-relaxed text-muted-foreground">
                  {t("settings.outputHint")}
                </p>
                <div>
                  <Label htmlFor="row-format">
                    {t("settings.rowFormat")}
                  </Label>
                  <Input
                    id="row-format"
                    className="mt-1.5 font-mono text-[11.5px]"
                    placeholder="{n}|{api_key}"
                    value={config.output?.row_format ?? ""}
                    onChange={(event) =>
                      update("output", "row_format", event.target.value)
                    }
                  />
                </div>
                <div>
                  <Label htmlFor="provider-row-format">
                    {t("settings.providerRowFormat")}
                  </Label>
                  <Input
                    id="provider-row-format"
                    className="mt-1.5 font-mono text-[11.5px]"
                    placeholder="{provider}|{n}|{api_key}"
                    value={config.output?.provider_row_format ?? ""}
                    onChange={(event) =>
                      update(
                        "output",
                        "provider_row_format",
                        event.target.value,
                      )
                    }
                  />
                </div>
                <div>
                  <Label htmlFor="credentials-format">
                    {t("settings.credentialsFormat")}
                  </Label>
                  <Input
                    id="credentials-format"
                    className="mt-1.5 font-mono text-[11.5px]"
                    placeholder="{provider}|{n}|{email}|{password}"
                    value={config.output?.credentials_format ?? ""}
                    onChange={(event) =>
                      update(
                        "output",
                        "credentials_format",
                        event.target.value,
                      )
                    }
                  />
                </div>
                <p className="font-mono text-[10.5px] text-muted-foreground/70">
                  {t("settings.outputFields")}
                </p>
              </CardContent>
            </Card>

            <Card className="border-destructive/30">
              <CardHeader>
                <CardTitle className="flex items-center gap-1.5 text-destructive">
                  <AlertOctagon className="h-3.5 w-3.5" />
                  {t("settings.danger")}
                </CardTitle>
              </CardHeader>
              <CardContent>
                <Button variant="destructive" size="sm" onClick={reset}>
                  <RotateCcw className="h-3.5 w-3.5" />
                  {t("settings.reset")}
                </Button>
              </CardContent>
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </div>
  );
}
