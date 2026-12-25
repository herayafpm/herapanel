import { useEffect, useRef, useState } from "react";
import { readTabState, writeTabState } from "./tabState";

const MAX_FIELDS = 80;

export function useEditorDraft(storageKey: string, context: string, initialOwner: number | undefined) {
  const initial = useRef<Partial<{ context: string; values: Record<string, string> }> | null>(null);
  if (initial.current === null) initial.current = readTabState<{ context: string; values: Record<string, string> }>(storageKey);
  const draft = initial.current.context === context && initial.current.values && typeof initial.current.values === "object" ? initial.current.values : {};
  const [owner, choose] = useState<number | undefined>(() => {
    const saved = Number(draft.owner);
    return Number.isSafeInteger(saved) && saved > 0 ? saved : initialOwner;
  });
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => {
    const node = form.current;
    if (!node) return;
    const save = () => {
      const values: Record<string, string> = {};
      let count = 0;
      for (const element of Array.from(node.elements)) {
        if (count >= MAX_FIELDS) break;
        if (!(element instanceof HTMLInputElement || element instanceof HTMLSelectElement || element instanceof HTMLTextAreaElement)) continue;
        if (!element.name || element.type === "password" || element.type === "file" || element.name === "confirm") continue;
        if (element instanceof HTMLInputElement && (element.type === "checkbox" || element.type === "radio")) {
          if (!element.checked) continue;
          values[element.name] = element.value || "on";
        } else {
          values[element.name] = element.value;
        }
        count += 1;
      }
      writeTabState(storageKey, { context, values });
    };
    node.addEventListener("input", save);
    node.addEventListener("change", save);
    return () => {
      node.removeEventListener("input", save);
      node.removeEventListener("change", save);
    };
  }, [storageKey, context]);
  const value = (name: string, fallback?: string) => {
    const saved = draft[name];
    return typeof saved === "string" ? saved : fallback;
  };
  return { value, owner, choose, form };
}
