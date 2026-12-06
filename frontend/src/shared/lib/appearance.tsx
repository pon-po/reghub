import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

export type ThemeMode = "dark" | "light";
export type StyleMode = "strict" | "warm";
export type Accent = "indigo" | "violet" | "cyan" | "emerald" | "amber";

export const ACCENTS: { id: Accent; label: string; swatch: string }[] = [
  { id: "indigo", label: "Indigo", swatch: "#6366f1" },
  { id: "violet", label: "Violet", swatch: "#a855f7" },
  { id: "cyan", label: "Cyan", swatch: "#22d3ee" },
  { id: "emerald", label: "Emerald", swatch: "#34d399" },
  { id: "amber", label: "Amber", swatch: "#fbbf24" },
];

type Appearance = {
  theme: ThemeMode;
  style: StyleMode;
  accent: Accent;
  setTheme: (t: ThemeMode) => void;
  setStyle: (s: StyleMode) => void;
  setAccent: (a: Accent) => void;
  toggleTheme: () => void;
};

const AppearanceContext = createContext<Appearance | null>(null);
const KEY = "af.appearance";

type Stored = { theme: ThemeMode; style: StyleMode; accent: Accent };

function read(): Stored {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Stored>;
      return {
        theme: parsed.theme === "light" ? "light" : "dark",
        style: parsed.style === "warm" ? "warm" : "strict",
        accent: (ACCENTS.find((a) => a.id === parsed.accent)?.id ??
          "indigo") as Accent,
      };
    }
  } catch {
    /* defaults below */
  }
  return { theme: "dark", style: "strict", accent: "indigo" };
}

function apply(value: Stored) {
  const root = document.documentElement;
  root.classList.toggle("dark", value.theme === "dark");
  root.dataset.style = value.style;
  root.dataset.accent = value.accent;
  root.style.colorScheme = value.theme;
}

export function AppearanceProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Stored>(read);

  useEffect(() => {
    apply(state);
    localStorage.setItem(KEY, JSON.stringify(state));
  }, [state]);

  const value = useMemo<Appearance>(
    () => ({
      ...state,
      setTheme: (theme) => setState((s) => ({ ...s, theme })),
      setStyle: (style) => setState((s) => ({ ...s, style })),
      setAccent: (accent) => setState((s) => ({ ...s, accent })),
      toggleTheme: () =>
        setState((s) => ({ ...s, theme: s.theme === "dark" ? "light" : "dark" })),
    }),
    [state],
  );

  return (
    <AppearanceContext.Provider value={value}>
      {children}
    </AppearanceContext.Provider>
  );
}

export function useAppearance() {
  const ctx = useContext(AppearanceContext);
  if (!ctx) throw new Error("useAppearance must be inside AppearanceProvider");
  return ctx;
}