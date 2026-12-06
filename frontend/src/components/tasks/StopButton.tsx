import { useEffect, useState } from "react";
import { CircleStop, Skull } from "lucide-react";
import { Button, type ButtonProps } from "@/shared/ui/button";
import { useToast } from "@/shared/ui/toast";
import { useI18n } from "@/shared/lib/i18n";
import { api, type TaskStatus } from "@/shared/lib/api";
import { cn } from "@/shared/lib/utils";

const FINISHED: TaskStatus[] = ["done", "failed", "stopped", "cancelled", "killed"];

/**
 * One stop control, three placements (task console, dashboard worker card,
 * history rows).  The optimistic label is the point: the click has to feel
 * like it landed before the worker's next checkpoint answers, which can take
 * a couple of seconds.
 */
export function StopButton({
  taskId,
  status,
  onSettled,
  size = "sm",
  className,
  confirm = false,
}: {
  taskId: string;
  status: TaskStatus | string;
  onSettled?: () => void;
  size?: ButtonProps["size"];
  className?: string;
  confirm?: boolean;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [pending, setPending] = useState(false);

  // A worker checkpoint can take a moment; drop the optimistic state only when
  // the row actually moves.
  useEffect(() => setPending(false), [status]);

  const finished = FINISHED.includes(status as TaskStatus);
  const stopping = pending || status === "cancelling";
  // Square sizes carry no room for a label; the tooltip does the naming.
  const compact = size === "icon-sm" || size === "icon";

  const stop = async () => {
    if (confirm && !window.confirm(t("queue.stopConfirm"))) return;
    setPending(true);
    try {
      await api.cancelTask(taskId);
      toast.success(t("queue.stopRequested"));
      onSettled?.();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
      setPending(false);
      onSettled?.();
    }
  };

  return (
    <Button
      variant="destructive"
      size={size}
      className={cn(className)}
      disabled={stopping || finished}
      onClick={stop}
      aria-label={t("queue.stop")}
      title={finished ? t("queue.stopFinished") : t("queue.stop")}
    >
      <CircleStop className="h-3.5 w-3.5" />
      {!compact && (stopping ? t("queue.stopping") : t("queue.stop"))}
    </Button>
  );
}

/**
 * Revealed only after the server reports a `cancel_timeout`: the cooperative
 * path has been silent for 30 s, so the operator gets the blunt instrument.
 */
export function KillButton({
  taskId,
  onSettled,
  className,
}: {
  taskId: string;
  onSettled?: () => void;
  className?: string;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState(false);

  const kill = async () => {
    if (!window.confirm(t("queue.killConfirm"))) return;
    setBusy(true);
    try {
      await api.killTask(taskId);
      toast.success(t("toast.killed"));
      onSettled?.();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : t("toast.error"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Button
      variant="outline"
      size="sm"
      className={cn("border-destructive/40 text-destructive", className)}
      disabled={busy}
      onClick={kill}
    >
      <Skull className="h-3.5 w-3.5" />
      {t("queue.kill")}
    </Button>
  );
}