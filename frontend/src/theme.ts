import { useEffect, useMemo, useState } from "react";

/** Light / dark theme. The choice is per browser (localStorage); "system" follows the OS setting. */
export type ThemeChoice = "dark" | "light" | "system";
export type Theme = "dark" | "light";

// a new name on 23 Dec 2026: choices saved under the old "theme" are ignored, so everyone starts on white once
const KEY = "theme-choice";
const EVENT = "themechange";
const media = () => window.matchMedia("(prefers-color-scheme: light)");

export const themeChoice = (): ThemeChoice => {
  const v = localStorage.getItem(KEY);
  return v === "dark" || v === "system" ? v : "light";
};
const resolve = (c: ThemeChoice): Theme => (c === "system" ? (media().matches ? "light" : "dark") : c);
export const currentTheme = (): Theme => resolve(themeChoice());

export function applyTheme(): void {
  const t = currentTheme();
  document.documentElement.dataset.theme = t;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", t === "light" ? "#fcfcfc" : "#0a0a0a");
  window.dispatchEvent(new Event(EVENT));
}

export function setThemeChoice(c: ThemeChoice): void {
  localStorage.setItem(KEY, c);
  applyTheme();
}

/** Call once at start-up: applies the saved theme and follows OS changes while "system" is chosen. */
export function initTheme(): void {
  applyTheme();
  media().addEventListener("change", () => themeChoice() === "system" && applyTheme());
}

/** Re-renders when the theme changes; returns the resolved theme. */
export function useTheme(): Theme {
  const [t, setT] = useState(currentTheme);
  useEffect(() => {
    const on = () => setT(currentTheme());
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
  }, []);
  return t;
}

/** Canvas charts cannot read CSS variables: resolve the theme tokens to concrete colours. */
export function chartColors() {
  const s = getComputedStyle(document.documentElement);
  const v = (name: string) => s.getPropertyValue(name).trim();
  return {
    surface: v("--surface"), grid: v("--chart-grid"), text: v("--text-2"), accent: v("--chart-blue"),
    good: v("--good"), bad: v("--bad"), warn: v("--warn"), muted: v("--text-muted"), pink: v("--chart-pink"),
  };
}

/** Chart colours for the current theme, recomputed when it changes. */
export function useChartColors() {
  const theme = useTheme();
  // the data-theme attribute is set before the change event fires, so the computed values are already new
  return useMemo(chartColors, [theme]);
}
