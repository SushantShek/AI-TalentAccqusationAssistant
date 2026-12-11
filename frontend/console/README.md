# @interview/console

Internal console for Interview Agent: recruiters create requisitions and schedule interviews,
reviewers grade and publish reports, compliance reads the audit log. Next.js 15 (App Router),
React 19, TypeScript, Tailwind 4, React Query. Shares components with the candidate app through
`@interview/ui` (`frontend/packages/ui`, consumed from source).

Runs on <http://localhost:3000>. Everything here is internal and confidential; every page shows a
banner saying so, and the API logs every access.

## Environment variables

All variables are `NEXT_PUBLIC_*` because they are inlined into the browser bundle at build time.
Put them in `frontend/console/.env.local` (git-ignored) or export them before `pnpm dev`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | FastAPI base URL; all calls go to `/api/v1/...` under it |
| `NEXT_PUBLIC_AUTH_MODE` | `oidc` | `oidc` for Keycloak sign-in, `dev` for the role picker (see below) |
| `NEXT_PUBLIC_OIDC_ISSUER` | `http://localhost:8080/realms/interview` | OIDC issuer; discovery is read from `/.well-known/openid-configuration` |
| `NEXT_PUBLIC_OIDC_CLIENT_ID` | `console` | Public (PKCE) client id in the realm |
| `NEXT_PUBLIC_OIDC_SCOPE` | `openid profile email` | Scopes requested |

The OIDC redirect URI is always `<origin>/auth/callback`; the dev realm already allows
`http://localhost:3000/*`.

## Running

```bash
cd frontend
pnpm install                      # once, from the workspace root
pnpm dev:console                  # http://localhost:3000
```

or `make console` from the repository root. Requires the API on port 8000 (`make api`) and, in
OIDC mode, Keycloak on port 8080 (`make dev-up`). Dev realm users: `recruiter`, `reviewer`,
`hiring_manager`, `admin`, `compliance`, all with password `password`.

### Dev auth mode

With `NEXT_PUBLIC_AUTH_MODE=dev` (and the API started with `AUTH_MODE=dev`), `/sign-in` shows a
role picker instead of redirecting to Keycloak. Pick a preset (one per role, with the same
region and business-unit attributes as the Keycloak dev users), toggle the `pii` / `idv`
clearances and optionally paste assigned requisition ids. The chosen principal is kept in
`sessionStorage` and sent on every request as the `X-Dev-Principal` JSON header. Never enable
this outside local development.

### OIDC mode

Authorization Code + PKCE, hand-rolled with `fetch` and Web Crypto (no auth library). Tokens live
in memory and `sessionStorage`; the access token is refreshed silently with the refresh token
shortly before it expires, and a `401` from the API clears the session and returns you to
`/sign-in`. Sign out calls the realm's end-session endpoint.

## Quality gates

```bash
cd frontend
pnpm --filter @interview/ui exec tsc --noEmit
pnpm --filter @interview/console exec tsc --noEmit
pnpm --filter @interview/console lint
pnpm --filter @interview/console build
```

## Layout

```
src/app/
  (auth)/sign-in, (auth)/auth/callback   sign-in (OIDC button or dev role picker), OIDC callback
  (console)/                             authenticated shell: dashboard, requisitions, candidates,
                                         interviews (plan / live / transcript / ID check / integrity),
                                         reports, audit, settings
src/lib/api/      types.ts (wire types mirroring backend schemas.py), client.ts, hooks.ts, sse.ts
src/lib/auth/     oidc.ts, pkce.ts, storage.ts, dev.ts, AuthProvider.tsx
src/components/   shell, banner, error notice, copy button, drop zone, candidate form
```

Wire types keep the backend's snake_case field names. The live view uses the SSE endpoint
`GET /api/v1/interviews/{id}/live` over `fetch` (so auth headers can be sent) and reconnects with
exponential backoff.

### API contract (confirmed against the backend)

- `POST /api/v1/candidates` is multipart with each `CandidateCreate` field as a form field plus
  an optional `resume` file.
- Parsed resume claims are read from `GET /api/v1/candidates/{id}/resume` (`ResumeProfileOut`).
- `GET /api/v1/interviews/{id}/plan` returns `404` until a plan exists. `POST .../plan` returns
  the plan directly with the in-process runner, and `202 {run_id, state: "running"}` with the
  Celery runner (the compose default); the page then polls `GET` until the plan appears.
