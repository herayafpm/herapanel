import { useEffect, useRef } from "react";
import type { RefObject } from "react";
import { readTabState, writeTabState } from "./tabState";

type Control = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;
type Stored = { values?: Record<string, string> };

function draftable(el: Control) {
  if (el.hasAttribute("data-no-draft")) return false;
  if (el instanceof HTMLInputElement) {
    if (["password", "file", "hidden", "submit", "button", "reset", "image"].includes(el.type)) return false;
  }
  return true;
}

function contextOf(el: Control) {
  const form = el.closest("form");
  if (form) {
    const heading = form.querySelector("h2,h3,legend");
    return ((heading?.textContent || form.getAttribute("aria-label") || "") + "").trim().slice(0, 80);
  }
  const section = el.closest("section[aria-label],details");
  if (section) {
    if (section instanceof HTMLDetailsElement) {
      return ((section.querySelector("summary")?.textContent || "") + "").trim().slice(0, 80);
    }
    return (section.getAttribute("aria-label") || "").slice(0, 80);
  }
  return "";
}

function labelText(el: Control) {
  const label = el.closest("label");
  if (!label) return "";
  const copy = label.cloneNode(true) as HTMLElement;
  for (const node of Array.from(copy.querySelectorAll("input,select,textarea,button"))) node.remove();
  return (copy.textContent || "").trim().slice(0, 60);
}

function signature(el: Control) {
  return [el.tagName, el.getAttribute("type") || "", el.getAttribute("name") || "", el.getAttribute("aria-label") || "", el.getAttribute("placeholder") || "", labelText(el)].join("|");
}

function keyFor(el: Control, all: Control[]) {
  const ctx = contextOf(el);
  const sig = signature(el);
  let index = 0;
  for (const other of all) {
    if (other === el) break;
    if (contextOf(other) === ctx && signature(other) === sig) index += 1;
  }
  return ctx + "||" + sig + "||" + index;
}

export function useFormDraft(storageKey: string, rootRef: RefObject<HTMLElement | null>) {
  const saved = useRef<Record<string, string> | null>(null);
  if (saved.current === null) {
    const stored = readTabState<Stored>(storageKey);
    saved.current = stored.values && typeof stored.values === "object" ? stored.values : {};
  }
  const restoring = useRef(false);
  const restored = useRef(new Set<string>());
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const controls = () => Array.from(root.querySelectorAll<Control>("input,select,textarea")).filter(draftable);
    const capture = () => {
      if (restoring.current) return;
      const all = controls();
      const values: Record<string, string> = {};
      for (const el of all) {
        const key = keyFor(el, all);
        if (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio")) {
          values[key] = el.checked ? "1" : "0";
        } else {
          values[key] = el.value;
        }
      }
      saved.current = values;
      writeTabState(storageKey, { values });
    };
    const restore = () => {
      const all = controls();
      restoring.current = true;
      try {
        for (const el of all) {
          if (el.disabled) continue;
          const key = keyFor(el, all);
          if (restored.current.has(key)) continue;
          const value = saved.current?.[key];
          if (value === undefined) continue;
          restored.current.add(key);
          if (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio")) {
            const want = value === "1";
            if (el.checked !== want) el.click();
          } else if (el.value !== value) {
            const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
            const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
            setter?.call(el, value);
            el.dispatchEvent(new Event("input", { bubbles: true }));
            el.dispatchEvent(new Event("change", { bubbles: true }));
          }
        }
      } finally {
        restoring.current = false;
      }
    };
    root.addEventListener("input", capture, true);
    root.addEventListener("change", capture, true);
    const observer = new MutationObserver(() => restore());
    observer.observe(root, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled", "readonly"] });
    restore();
    return () => {
      root.removeEventListener("input", capture, true);
      root.removeEventListener("change", capture, true);
      observer.disconnect();
    };
  }, [storageKey]);
}
