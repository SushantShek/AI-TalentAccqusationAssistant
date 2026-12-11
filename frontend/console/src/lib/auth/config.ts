export type AuthMode = "oidc" | "dev";

export const AUTH_MODE: AuthMode = process.env.NEXT_PUBLIC_AUTH_MODE === "dev" ? "dev" : "oidc";

export const OIDC_ISSUER = (
  process.env.NEXT_PUBLIC_OIDC_ISSUER ?? "http://localhost:8080/realms/interview"
).replace(/\/$/, "");

export const OIDC_CLIENT_ID = process.env.NEXT_PUBLIC_OIDC_CLIENT_ID ?? "console";

export const OIDC_SCOPE = process.env.NEXT_PUBLIC_OIDC_SCOPE ?? "openid profile email";

export const OIDC_REDIRECT_PATH = "/auth/callback";

/** Refresh the access token when it expires within this window. */
export const TOKEN_REFRESH_SKEW_MS = 30_000;

export const SIGN_IN_PATH = "/sign-in";
