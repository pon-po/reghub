/**
 * Backend readiness reasons are stable English strings, on purpose: they are
 * the contract between `services.providers.readiness` and any surface that
 * renders them. This maps the known ones to the UI language and passes an
 * unknown string through untouched, so a new reason is visible immediately
 * instead of silently blank.
 */
const REASON_KEYS: Record<string, string> = {
  "provider unknown": "ready.providerUnknown",
  "provider has no config entry": "ready.noConfig",
  "provider is disabled": "ready.disabled",
  "telegram bot token is empty": "ready.tgToken",
  "telegram owner id is empty": "ready.tgOwner",
  "mail credential is empty (TEMP_MAIL_API_KEY / DROPMAIL_TOKEN)":
    "ready.mailKey",
};

const PROXY_PREFIX = "proxy file missing:";
const GATE_PREFIX = "signup is blocked:";

/**
 * Warnings are codes from the plugin class (`warning_code`), never prose, so
 * the panel can say the same thing in either language.  A code the UI does not
 * know yet renders as itself: a new warning shows up loudly, not silently.
 */
const WARNING_KEYS: Record<string, { label: string; hint: string }> = {
  "prompt-harvest": {
    label: "providers.warning.promptHarvest",
    hint: "providers.warning.promptHarvestHint",
  },
};

export function describeWarning(
  code: string,
  t: (key: string, vars?: Record<string, string | number>) => string,
): { label: string; hint: string } {
  const keys = WARNING_KEYS[code];
  if (!keys) return { label: code, hint: code };
  return { label: t(keys.label), hint: t(keys.hint) };
}

export function describeReason(
  reason: string,
  t: (key: string, vars?: Record<string, string | number>) => string,
): string {
  if (reason.startsWith(PROXY_PREFIX)) {
    return t("ready.proxyFile", {
      path: reason.slice(PROXY_PREFIX.length).trim(),
    });
  }
  if (reason.startsWith(GATE_PREFIX)) {
    return t("ready.gate", {
      gate: reason.slice(GATE_PREFIX.length).trim(),
    });
  }
  const key = REASON_KEYS[reason];
  return key ? t(key) : reason;
}