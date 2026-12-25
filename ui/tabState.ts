export function readTabState<T>(key: string): Partial<T> {
  try {
    if (typeof sessionStorage === "undefined") return {};
    const raw = sessionStorage.getItem(key);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed as Partial<T> : {};
  } catch {
    return {};
  }
}

export function writeTabState(key: string, value: object) {
  try {
    if (typeof sessionStorage !== "undefined") sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage can be unavailable; tab state still works in memory for the current view.
  }
}

export function clearTabState(key: string) {
  try {
    if (typeof sessionStorage !== "undefined") sessionStorage.removeItem(key);
  } catch {
    // Ignore unavailable storage.
  }
}
