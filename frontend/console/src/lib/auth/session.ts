/**
 * Bridge between the auth provider (React) and the API client (plain functions).
 * The provider registers how to obtain headers and what to do on a 401.
 */

export type AuthHeaderProvider = () => Promise<Record<string, string>>;

let headerProvider: AuthHeaderProvider = async () => ({});
let unauthorizedHandler: () => void = () => {};

export function setAuthHeaderProvider(provider: AuthHeaderProvider): void {
  headerProvider = provider;
}

export function setUnauthorizedHandler(handler: () => void): void {
  unauthorizedHandler = handler;
}

export function getAuthHeaders(): Promise<Record<string, string>> {
  return headerProvider();
}

export function notifyUnauthorized(): void {
  unauthorizedHandler();
}
