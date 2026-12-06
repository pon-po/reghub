import { useCallback, useEffect, useMemo, useState } from "react";
import { Download, RefreshCw, ScrollText } from "lucide-react";
import { Button } from "@/shared/ui/button";
import { Card, CardContent } from "@/shared/ui/card";
import { Badge } from "@/shared/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableEmpty,
  TableHead,
  TableHeader,
  TableRow,
} from "@/shared/ui/table";
import { useI18n } from "@/shared/lib/i18n";
import { api } from "@/shared/lib/api";
import { cn, formatTime } from "@/shared/lib/utils";

const LEVELS = ["all", "info", "warn", "error"] as const;

const LEVEL_LABEL: Record<(typeof LEVELS)[number], string> = {
  all: "logs.filter.all",
  info: "logs.filter.info",
  warn: "logs.filter.warn",
  error: "logs.filter.error",
};

export function LogsPage() {
  const { t } = useI18n();
  const [lines, setLines] = useState<
    { ts: number; level: string; message: string }[]
  >([]);
  const [level, setLevel] = useState<(typeof LEVELS)[number]>("all");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await api.logs(400);
      setLines(result.items);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const timer = window.setInterval(load, 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  const visible = useMemo(() => {
    const filtered =
      level === "all"
        ? lines
        : lines.filter((line) =>
            line.level.toLowerCase().startsWith(level.slice(0, 4)),
          );
    return [...filtered].reverse();
  }, [lines, level]);

  const download = () => {
    const blob = new Blob(
      [visible.map((line) => `${new Date(line.ts * 1000).toISOString()} ${line.level} ${line.message}`).join("\n")],
      { type: "text/plain" },
    );
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "reghub.log";
    anchor.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <div className="flex items-center gap-1 rounded-lg border border-border bg-panel/50 p-1">
          {LEVELS.map((item) => (
            <button
              key={item}
              onClick={() => setLevel(item)}
              className={cn(
                "rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors",
                level === item
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {t(LEVEL_LABEL[item])}
            </button>
          ))}
        </div>
        <span className="text-[11px] text-muted-foreground">
          {visible.length} / {lines.length}
        </span>
        <div className="ml-auto flex items-center gap-1.5">
          <Button variant="outline" size="sm" onClick={load}>
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            {t("common.refresh")}
          </Button>
          <Button variant="ghost" size="sm" onClick={download}>
            <Download className="h-3.5 w-3.5" />
            {t("logs.download")}
          </Button>
        </div>
      </div>

      <Card>
        <CardContent className="p-0">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-[100px]">{t("logs.time")}</TableHead>
                <TableHead className="w-[90px]">{t("logs.level")}</TableHead>
                <TableHead>{t("logs.message")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {visible.length === 0 && (
                <TableEmpty colSpan={3}>
                  <span className="inline-flex items-center gap-2">
                    <ScrollText className="h-3.5 w-3.5" />
                    {t("logs.empty")}
                  </span>
                </TableEmpty>
              )}
              {visible.map((line, index) => (
                <TableRow key={`${line.ts}-${index}`}>
                  <TableCell className="font-mono text-[10.5px] text-muted-foreground">
                    {formatTime(line.ts)}
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        line.level.startsWith("err")
                          ? "destructive"
                          : line.level.startsWith("warn")
                            ? "warning"
                            : "outline"
                      }
                    >
                      {line.level}
                    </Badge>
                  </TableCell>
                  <TableCell className="font-mono text-[11px] text-muted-foreground">
                    {line.message}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
    </div>
  );
}
