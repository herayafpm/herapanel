// Language and theme preferences. Source text is Indonesian and doubles as the translation key,
// so t("Simpan") is the text itself in Indonesian and en["Simpan"] in English.
import { en } from "./en";
import { useSyncExternalStore } from "react";

export type Lang = "id" | "en";
export type Theme = "auto" | "light" | "dark";
export const langs: Lang[] = ["id", "en"];
export const themes: Theme[] = ["auto", "light", "dark"];

const read = (name: string) => {
  try { return localStorage.getItem(name); } catch { return null; }
};
const write = (name: string, value: string) => {
  try { localStorage.setItem(name, value); } catch { /* A blocked store only loses persistence. */ }
};
export const parseLang = (v: string | null | undefined): Lang => (v === "en" ? "en" : "id");
export const parseTheme = (v: string | null | undefined): Theme => (v === "light" || v === "dark" ? v : "auto");
/** Whether the page should use the dark palette for this choice. */
export const isDark = (theme: Theme, systemDark: boolean) => theme === "dark" || (theme === "auto" && systemDark);

let lang: Lang = parseLang(read("hera.lang"));
let theme: Theme = parseTheme(read("hera.theme"));
let version = 0;
const listeners = new Set<() => void>();
const media = typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)") : null;

function apply() {
  if (typeof document === "undefined") return;
  document.documentElement.classList.toggle("dark", isDark(theme, !!media?.matches));
  document.documentElement.lang = lang;
}
function changed() {
  version++;
  apply();
  listeners.forEach((f) => f());
}
media?.addEventListener("change", () => theme === "auto" && changed());
apply();

export const getLang = () => lang;
export const getTheme = () => theme;
export const locale = () => (lang === "en" ? "en-US" : "id-ID");
export const setLang = (next: Lang) => { lang = next; write("hera.lang", next); changed(); };
export const setTheme = (next: Theme) => { theme = next; write("hera.theme", next); changed(); };
/** Re-renders the calling component when the language or theme changes. Call it once in the root. */
export const useI18n = () => useSyncExternalStore((f) => (listeners.add(f), () => listeners.delete(f)), () => version);

export function t(text: string, vars?: Record<string, string | number>): string {
  const base = lang === "en" ? en[text] ?? text : text;
  return vars ? base.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m)) : base;
}
export const stamp = (value: number | string | Date) => new Date(value).toLocaleString(locale());
