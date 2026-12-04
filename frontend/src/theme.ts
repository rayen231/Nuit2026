import { useCallback, useEffect, useState } from "react";

export type Theme = "light" | "dark";
const KEY = "docagent.theme";

const systemDark = () => typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches;
function initial(): Theme {
  try { const t = localStorage.getItem(KEY); if (t === "dark" || t === "light") return t; } catch { /* storage blocked */ }
  return systemDark() ? "dark" : "light";
}

export function useTheme() {
  const [theme, setTheme] = useState<Theme>(initial);
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  const toggle = useCallback(() => setTheme((t) => {
    const n = t === "dark" ? "light" : "dark";
    try { localStorage.setItem(KEY, n); } catch { /* ignore */ }
    return n;
  }), []);
  return { theme, toggle };
}
