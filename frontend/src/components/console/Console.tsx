import { useEffect, useMemo, useRef, useState } from "react";
import { cn, formatTime } from "@/shared/lib/utils";
import type { TaskEvent } from "@/shared/lib/api";

const LEVEL_TONE: Record<string, string> = {
  success: "text-success",
  info: "text-muted-foreground",
  warn: "text-warning",
  warning: "text-warning",
  error: "text-destructive",
  debug: "text-muted-foreground/70",
};

const LEVEL_MARK: Record<string, string> = {
  success: "✓",
  info: "·",
  warn: "!",
  warning: "!",
  error: "×",
  debug: "·",
};

export type ConsoleFilter = "all" | "warn" | "error";

const FILTERS: { id: ConsoleFilter; label: string }[] = [
  { id: "all", label: "all" },
  { id: "warn", label: "warn+" },
  { id: "error", label: "errors" },
];

const NOISY = new Set(["debug", "info", "success"]);

function visible(events: TaskEvent[], filter: ConsoleFilter): TaskEvent[] {
  if (filter === "all") return events;
  if (filter === "error") {
    return events.filter((event) => event.level === "error");
  }
  return events.filter((event) => !NOISY.has(event.level));
}

export function Console({
  events,
  connected,
  emptyLabel,
  className,
  rows = 260,
}: {
  events: TaskEvent[];
  connected?: boolean;
  emptyLabel: string;
  className?: string;
  rows?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const [filter, setFilter] = useState<ConsoleFilter>("all");

  const shown = useMemo(() => visible(events, filter), [events, filter]);

  useEffect(() => {
    const node = ref.current;
    if (!node || !pinned.current) return;
    node.scrollTop = node.scrollHeight;
  }, [shown]);

  return (
    <div
      className={cn(
        "relative overflow-hidden rounded-md border border-border bg-[#07070b] dark:bg-[#07070b]",
        className,
      )}
      style={{ height: rows }}
    >
      <div className="pointer-events-none absolute inset-0 noise opacity-40" />
      <div className="relative flex h-7 items-center justify-between border-b border-white/5 px-3">
        <div className="flex items-center gap-1.5">
          <span className="h-2 w-2 rounded-full bg-[#ff5f57]/70" />
          <span className="h-2 w-2 rounded-full bg-[#febc2e]/70" />
          <span className="h-2 w-2 rounded-full bg-[#28c840]/70" />
        </div>
        <div className="pointer-events-auto flex items-center gap-2">
          <span className="font-mono text-[10px] text-white/25">
            {shown.length}
            {shown.length === events.length ? "" : `/${events.length}`}
          </span>
          <div className="flex items-center gap-0.5">
            {FILTERS.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setFilter(item.id)}
                className={cn(
                  "rounded px-1.5 py-0.5 font-mono text-[10px] transition-colors",
                  filter === item.id
                    ? "bg-white/10 text-white/80"
                    : "text-white/25 hover:text-white/50",
                )}
              >
                {item.label}
              </button>
            ))}
          </div>
          <span
            className={cn(
              "font-mono text-[10px]",
              connected ? "text-emerald-400/80" : "text-white/30",
            )}
          >
            {connected ? "live" : "idle"}
          </span>
        </div>
      </div>
      <div
        ref={ref}
        onScroll={(event) => {
          const node = event.currentTarget;
          pinned.current =
            node.scrollHeight - node.scrollTop - node.clientHeight < 40;
        }}
        className="h-[calc(100%-1.75rem)] overflow-y-auto px-3 py-2 font-mono text-[11px] leading-relaxed"
      >
        {shown.length === 0 ? (
          <p className="text-white/25">{emptyLabel}</p>
        ) : (
          shown.map((event) => (
            <div
              key={event.id}
              className="flex gap-2 whitespace-pre-wrap break-words"
            >
              <span className="shrink-0 text-white/25">
                {formatTime(event.ts)}
              </span>
              <span
                className={cn(
                  "shrink-0",
                  LEVEL_TONE[event.level] ?? "text-white/40",
                )}
              >
                {LEVEL_MARK[event.level] ?? "·"}
              </span>
              {event.step && (
                <span className="shrink-0 text-indigo-300/60">
                  {event.step}
                </span>
              )}
              <span className="text-white/75">{event.msg}</span>
            </div>
          ))
        )}
      </div>
    </div>
  );
}