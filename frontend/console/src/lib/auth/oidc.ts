/** OIDC Authorization Code + PKCE against Keycloak, hand-rolled with fetch and Web Crypto. */

import { OIDC_CLIENT_ID, OIDC_ISSUER, OIDC_REDIRECT_PATH, OIDC_SCOPE } from "./config";
import { createPkcePair, randomUrlSafe } from "./pkce";
import { pkceStorage, type TokenSet } from "./storage";

export interface OidcDiscovery {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
}

let discoveryPromise: Promise<OidcDiscovery> | null = null;

/** Fetch the discovery document once; fall back to Keycloak's conventional paths if unreachable. */
export function discover(): Promise<OidcDiscovery> {
  if (!discoveryPromise) {
    discoveryPromise = fetch(`${OIDC_ISSUER}/.well-known/openid-configuration`, { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(`discovery failed: ${res.status}`);
        return (await res.json()) as OidcDiscovery;
      })
      .catch(() => ({
        issuer: OIDC_ISSUER,
        authorization_endpoint: `${OIDC_ISSUER}/protocol/openid-connect/auth`,
        token_endpoint: `${OIDC_ISSUER}/protocol/openid-connect/token`,
        end_session_endpoint: `${OIDC_ISSUER}/protocol/openid-connect/logout`,
      }));
  }
  return discoveryPromise;
}

export function redirectUri(): string {
  return `${window.location.origin}${OIDC_REDIRECT_PATH}`;
}

interface TokenResponse {
  access_token: string;
  refresh_token?: string;
  id_token?: string;
  expires_in?: number;
  refresh_expires_in?: number;
  token_type?: string;
  error?: string;
  error_description?: string;
}

function toTokenSet(body: TokenResponse): TokenSet {
  const now = Date.now();
  return {
    access_token: body.access_token,
    refresh_token: body.refresh_token,
    id_token: body.id_token,
    expires_at: now + (body.expires_in ?? 300) * 1000,
    refresh_expires_at: body.refresh_expires_in ? now + body.refresh_expires_in * 1000 : undefined,
  };
}

async function postToken(params: Record<string, string>): Promise<TokenSet> {
  const { token_endpoint } = await discover();
  const res = await fetch(token_endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(params).toString(),
  });
  const body = (await res.json().catch(() => ({}))) as TokenResponse;
  if (!res.ok || !body.access_token) {
    throw new Error(body.error_description ?? body.error ?? `token request failed (${res.status})`);
  }
  return toTokenSet(body);
}

/** Start the login: stash PKCE state and redirect the browser to the authorization endpoint. */
export async function beginLogin(returnTo = "/"): Promise<void> {
  const { authorization_endpoint } = await discover();
  const { verifier, challenge } = await createPkcePair();
  const state = randomUrlSafe(16);
  const nonce = randomUrlSafe(16);
  pkceStorage.save({ state, nonce, verifier, returnTo, created_at: Date.now() });

  const url = new URL(authorization_endpoint);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("client_id", OIDC_CLIENT_ID);
  url.searchParams.set("redirect_uri", redirectUri());
  url.searchParams.set("scope", OIDC_SCOPE);
  url.searchParams.set("state", state);
  url.searchParams.set("nonce", nonce);
  url.searchParams.set("code_challenge", challenge);
  url.searchParams.set("code_challenge_method", "S256");
  window.location.assign(url.toString());
}

export interface LoginResult {
  tokens: TokenSet;
  returnTo: string;
}

/** Finish the login on the callback page: validate state and exchange the code. */
export async function completeLogin(params: URLSearchParams): Promise<LoginResult> {
  const error = params.get("error");
  if (error) throw new Error(params.get("error_description") ?? error);
  const code = params.get("code");
  const state = params.get("state");
  if (!code || !state) throw new Error("The sign-in response is missing the authorization code.");

  const stored = pkceStorage.take();
  if (!stored || stored.state !== state) {
    throw new Error("The sign-in state did not match. Please start again.");
  }
  if (Date.now() - stored.created_at > 10 * 60 * 1000) {
    throw new Error("The sign-in took too long. Please start again.");
  }

  const tokens = await postToken({
    grant_type: "authorization_code",
    client_id: OIDC_CLIENT_ID,
    code,
    redirect_uri: redirectUri(),
    code_verifier: stored.verifier,
  });
  return { tokens, returnTo: stored.returnTo || "/" };
}

export function refreshTokens(refreshToken: string): Promise<TokenSet> {
  return postToken({
    grant_type: "refresh_token",
    client_id: OIDC_CLIENT_ID,
    refresh_token: refreshToken,
  });
}

/** Build the RP-initiated logout URL, or null when the IdP does not advertise one. */
export async function buildLogoutUrl(idToken: string | undefined, postLogoutRedirect: string): Promise<string | null> {
  const { end_session_endpoint } = await discover();
  if (!end_session_endpoint) return null;
  const url = new URL(end_session_endpoint);
  url.searchParams.set("client_id", OIDC_CLIENT_ID);
  url.searchParams.set("post_logout_redirect_uri", postLogoutRedirect);
  if (idToken) url.searchParams.set("id_token_hint", idToken);
  return url.toString();
}
