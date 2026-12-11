"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { AUTH_MODE, SIGN_IN_PATH, TOKEN_REFRESH_SKEW_MS, type AuthMode } from "./config";
import { devPrincipalHeader, type DevPrincipal } from "./dev";
import { beginLogin, buildLogoutUrl, completeLogin, refreshTokens } from "./oidc";
import { decodeJwtPayload } from "./pkce";
import { setAuthHeaderProvider, setUnauthorizedHandler } from "./session";
import { devPrincipalStorage, tokenStorage, type TokenSet } from "./storage";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

export interface AuthUser {
  id: string;
  email: string | null;
  name: string | null;
  roles: string[];
}

export interface AuthContextValue {
  mode: AuthMode;
  status: AuthStatus;
  user: AuthUser | null;
  devPrincipal: DevPrincipal | null;
  error: string | null;
  /** Start sign-in; in OIDC mode this redirects to the identity provider. */
  signIn: (returnTo?: string) => Promise<void>;
  signOut: () => Promise<void>;
  /** Dev mode only: pick the principal sent as `X-Dev-Principal`. */
  setDevPrincipal: (principal: DevPrincipal) => void;
  /** OIDC callback page: exchange the code and return where to go next. */
  handleCallback: (params: URLSearchParams) => Promise<string>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

interface KeycloakClaims {
  sub?: string;
  email?: string;
  name?: string;
  preferred_username?: string;
  realm_access?: { roles?: string[] };
  roles?: string[];
}

function userFromTokens(tokens: TokenSet): AuthUser | null {
  const claims = decodeJwtPayload<KeycloakClaims>(tokens.id_token ?? tokens.access_token);
  if (!claims?.sub) return null;
  const roles = claims.roles ?? claims.realm_access?.roles ?? [];
  return {
    id: claims.sub,
    email: claims.email ?? null,
    name: claims.name ?? claims.preferred_username ?? null,
    roles: roles.filter((role) => !role.startsWith("default-roles") && role !== "offline_access"),
  };
}

function userFromDevPrincipal(principal: DevPrincipal): AuthUser {
  return { id: principal.id, email: principal.email, name: principal.id, roles: principal.roles };
}

function currentPath(): string {
  if (typeof window === "undefined") return "/";
  return `${window.location.pathname}${window.location.search}`;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<AuthUser | null>(null);
  const [devPrincipal, setDevPrincipalState] = useState<DevPrincipal | null>(null);
  const [error, setError] = useState<string | null>(null);

  const tokensRef = useRef<TokenSet | null>(null);
  const refreshPromiseRef = useRef<Promise<TokenSet | null> | null>(null);

  const applyTokens = useCallback((tokens: TokenSet | null) => {
    tokensRef.current = tokens;
    if (tokens) {
      tokenStorage.save(tokens);
      setUser(userFromTokens(tokens));
      setStatus("authenticated");
    } else {
      tokenStorage.clear();
      setUser(null);
      setStatus("unauthenticated");
    }
  }, []);

  /** Return a valid access token, refreshing when close to expiry; null when signed out. */
  const getAccessToken = useCallback(async (): Promise<string | null> => {
    const tokens = tokensRef.current;
    if (!tokens) return null;
    if (tokens.expires_at - Date.now() > TOKEN_REFRESH_SKEW_MS) return tokens.access_token;
    if (!tokens.refresh_token) {
      applyTokens(null);
      return null;
    }
    if (!refreshPromiseRef.current) {
      refreshPromiseRef.current = refreshTokens(tokens.refresh_token)
        .then((next) => {
          applyTokens(next);
          return next;
        })
        .catch(() => {
          applyTokens(null);
          return null;
        })
        .finally(() => {
          refreshPromiseRef.current = null;
        });
    }
    const refreshed = await refreshPromiseRef.current;
    return refreshed?.access_token ?? null;
  }, [applyTokens]);

  // Initial session restore.
  useEffect(() => {
    if (AUTH_MODE === "dev") {
      const stored = devPrincipalStorage.load();
      if (stored) {
        setDevPrincipalState(stored);
        setUser(userFromDevPrincipal(stored));
        setStatus("authenticated");
      } else {
        setStatus("unauthenticated");
      }
      return;
    }
    const stored = tokenStorage.load();
    if (!stored) {
      setStatus("unauthenticated");
      return;
    }
    tokensRef.current = stored;
    if (stored.expires_at - Date.now() > TOKEN_REFRESH_SKEW_MS) {
      applyTokens(stored);
    } else {
      void getAccessToken();
    }
  }, [applyTokens, getAccessToken]);

  // Wire the API client.
  useEffect(() => {
    setAuthHeaderProvider(async (): Promise<Record<string, string>> => {
      if (AUTH_MODE === "dev") {
        const principal = devPrincipal ?? devPrincipalStorage.load();
        return principal ? { "X-Dev-Principal": devPrincipalHeader(principal) } : {};
      }
      const token = await getAccessToken();
      return token ? { Authorization: `Bearer ${token}` } : {};
    });
    setUnauthorizedHandler(() => {
      if (AUTH_MODE === "dev") {
        devPrincipalStorage.clear();
        setDevPrincipalState(null);
        setUser(null);
      } else {
        applyTokens(null);
      }
      setStatus("unauthenticated");
      setError("Your session has expired. Please sign in again.");
    });
  }, [devPrincipal, getAccessToken, applyTokens]);

  // Proactive silent refresh a little before expiry.
  useEffect(() => {
    if (AUTH_MODE === "dev" || status !== "authenticated") return;
    const tokens = tokensRef.current;
    if (!tokens?.refresh_token) return;
    const delay = Math.max(5_000, tokens.expires_at - Date.now() - TOKEN_REFRESH_SKEW_MS * 2);
    const timer = setTimeout(() => void getAccessToken(), delay);
    return () => clearTimeout(timer);
  }, [status, user, getAccessToken]);

  const signIn = useCallback(async (returnTo?: string) => {
    setError(null);
    const target = returnTo ?? currentPath();
    if (AUTH_MODE === "dev") {
      window.location.assign(`${SIGN_IN_PATH}?next=${encodeURIComponent(target)}`);
      return;
    }
    await beginLogin(target);
  }, []);

  const signOut = useCallback(async () => {
    if (AUTH_MODE === "dev") {
      devPrincipalStorage.clear();
      setDevPrincipalState(null);
      setUser(null);
      setStatus("unauthenticated");
      window.location.assign(SIGN_IN_PATH);
      return;
    }
    const idToken = tokensRef.current?.id_token;
    applyTokens(null);
    const logoutUrl = await buildLogoutUrl(idToken, `${window.location.origin}${SIGN_IN_PATH}`);
    window.location.assign(logoutUrl ?? SIGN_IN_PATH);
  }, [applyTokens]);

  const setDevPrincipal = useCallback((principal: DevPrincipal) => {
    devPrincipalStorage.save(principal);
    setDevPrincipalState(principal);
    setUser(userFromDevPrincipal(principal));
    setStatus("authenticated");
    setError(null);
  }, []);

  const handleCallback = useCallback(
    async (params: URLSearchParams) => {
      const result = await completeLogin(params);
      applyTokens(result.tokens);
      return result.returnTo;
    },
    [applyTokens],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      mode: AUTH_MODE,
      status,
      user,
      devPrincipal,
      error,
      signIn,
      signOut,
      setDevPrincipal,
      handleCallback,
    }),
    [status, user, devPrincipal, error, signIn, signOut, setDevPrincipal, handleCallback],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within <AuthProvider>");
  return ctx;
}
