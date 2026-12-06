import { AlertTriangle } from "lucide-react";
import { Badge } from "@/shared/ui/badge";
import { useI18n } from "@/shared/lib/i18n";
import { describeWarning } from "@/shared/lib/reasons";

/**
 * A warning travels as a code, not a sentence: the plugin states the fact, the
 * panel says it in the operator's language.  It renders beside the ready state
 * rather than inside the blockers because a warning is not a blocker -- the
 * provider stays selectable, it just should not be trusted with anything
 * private.
 */
export function ProviderWarning({
  code,
  className,
}: {
  code: string;
  className?: string;
}) {
  const { t } = useI18n();
  const { label, hint } = describeWarning(code, t);
  return (
    <div
      className={
        "space-y-1.5 rounded-md border border-warning/30 bg-warning/10 px-2 py-1.5 " +
        (className ?? "")
      }
    >
      <Badge variant="warning">
        <AlertTriangle className="h-3 w-3" />
        {label}
      </Badge>
      <p className="text-[11px] leading-snug text-warning">{hint}</p>
    </div>
  );
}