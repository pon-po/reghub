import { useEffect, useRef, useState } from "react";
import type { TaskEvent } from "@/shared/lib/api";
import { sseUrl } from "@/shared/lib/api";

// The console now mirrors every progress line of a run, so the cap has to hold
// a whole short run instead of a dozen status rows.  Ids arrive in order, so
// the dedupe compares against the tail instead of scanning the buffer.
const TASK_BUFFER = 4000;
const GLOBAL_BUFFER = 1500;

export type TaskStatusFrame = {
  status?: string;
  success_count?: number;
  fail_count?: number;
  count?: number;
  cancel_requested_at?: number | null;
  worker_pid?: number | null;
};

/**
 * Subscribe to a task's SSE stream.  The API polls SQLite every 500 ms, so the
 * client never has to poll and the console can stay open for a whole run.
 *
 * `killHint` flips once the server says the cooperative stop has overstayed
 * its 30 s grace: that is the only signal the hard-kill control listens to.
 */
export function useTaskStream(taskId: string | null, active: boolean) {
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [status, setStatus] = useState<TaskStatusFrame>({});
  const [connected, setConnected] = useState(false);
  const [killHint, setKillHint] = useState(false);
  const sourceRef = useRef<EventSource | null>(null);

  useEffect(() => {
    if (!taskId || !active) return;
    setEvents([]);
    setKillHint(false);
    const source = new EventSource(sseUrl(`/api/tasks/${taskId}/stream`));
    sourceRef.current = source;

    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);

    source.addEventListener("event", (raw) => {
      try {
        const event = JSON.parse((raw as MessageEvent).data) as TaskEvent;
        setEvents((prev) => {
          const last = prev[prev.length - 1]?.id ?? 0;
          if (event.id <= last) return prev;
          const next = prev.concat(event);
          return next.length > TASK_BUFFER ? next.slice(-TASK_BUFFER) : next;
        });
      } catch {
        /* malformed frame: ignore */
      }
    });

    source.addEventListener("task", (raw) => {
      try {
        setStatus(JSON.parse((raw as MessageEvent).data) as TaskStatusFrame);
      } catch {
        /* ignore */
      }
    });

    source.addEventListener("status_change", (raw) => {
      try {
        const frame = JSON.parse((raw as MessageEvent).data) as {
          status: string;
          success_count: number;
          fail_count: number;
        };
        setStatus((prev) => ({ ...prev, ...frame }));
        if (frame.status !== "cancelling") setKillHint(false);
      } catch {
        /* ignore */
      }
    });

    source.addEventListener("cancel_timeout", () => setKillHint(true));

    source.addEventListener("done", () => {
      setConnected(false);
      source.close();
    });

    return () => {
      source.close();
      sourceRef.current = null;
      setConnected(false);
    };
  }, [taskId, active]);

  return { events, status, connected, killHint };
}

/** Global console: the last events across every recent task. */
export function useGlobalStream(enabled: boolean) {
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!enabled) return;
    const source = new EventSource(sseUrl("/api/stream"));
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);
    source.addEventListener("event", (raw) => {
      try {
        const event = JSON.parse((raw as MessageEvent).data) as TaskEvent;
        setEvents((prev) => {
          const last = prev[prev.length - 1]?.id ?? 0;
          if (event.id <= last) return prev;
          const next = prev.concat(event);
          return next.length > GLOBAL_BUFFER ? next.slice(-GLOBAL_BUFFER) : next;
        });
      } catch {
        /* ignore */
      }
    });
    return () => source.close();
  }, [enabled]);

  return { events, connected };
}