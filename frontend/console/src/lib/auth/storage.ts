import type { DevPrincipal } from "./dev";

export interface TokenSet {
  access_token: string;
  refresh_token?: string;
  id_token?: string;
  /** Epoch milliseconds. */
  expires_at: number;
  refresh_expires_at?: number;
}

export interface PkceState {
  state: string;
  nonce: string;
  verifier: string;
  returnTo: string;
  created_at: number;
}

const TOKENS_KEY = "ia.console.tokens";
const PKCE_KEY = "ia.console.pkce";
const DEV_PRINCIPAL_KEY = "ia.console.dev-principal";

function read<T>(key: string): T | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.sessionStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

function write(key: string, value: unknown): void {
  if (typeof window === "undefined") return;
  try {
    if (value === null || value === undefined) window.sessionStorage.removeItem(key);
    else window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage may be unavailable (private mode); the in-memory copy still works for this tab.
  }
}

export const tokenStorage = {
  load: () => read<TokenSet>(TOKENS_KEY),
  save: (tokens: TokenSet) => write(TOKENS_KEY, tokens),
  clear: () => write(TOKENS_KEY, null),
};

export const pkceStorage = {
  save: (state: PkceState) => write(PKCE_KEY, state),
  /** Read and remove in one step so a code can only be exchanged once. */
  take: (): PkceState | null => {
    const value = read<PkceState>(PKCE_KEY);
    write(PKCE_KEY, null);
    return value;
  },
};

export const devPrincipalStorage = {
  load: () => read<DevPrincipal>(DEV_PRINCIPAL_KEY),
  save: (principal: DevPrincipal) => write(DEV_PRINCIPAL_KEY, principal),
  clear: () => write(DEV_PRINCIPAL_KEY, null),
};
