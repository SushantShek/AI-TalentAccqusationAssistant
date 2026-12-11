/**
 * Per-tab persistence so a reload during the interview does not spend the one-time link
 * again or re-ask for consent. sessionStorage is cleared when the tab closes.
 */

function safeGet(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeSet(key: string, value: string): void {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    /* private mode or disabled storage: proceed without persistence */
  }
}

function safeRemove(key: string): void {
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    /* ignore */
  }
}

export function readJson<T>(key: string): T | null {
  const raw = safeGet(key);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

export function writeJson(key: string, value: unknown): void {
  safeSet(key, JSON.stringify(value));
}

export function remove(key: string): void {
  safeRemove(key);
}

export const storageKeys = {
  join: (token: string) => `candidate:join:${token}`,
  consent: (interviewId: string) => `candidate:consent:${interviewId}`,
  captions: "candidate:captions-on",
};
