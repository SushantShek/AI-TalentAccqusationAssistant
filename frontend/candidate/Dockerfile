# syntax=docker/dockerfile:1.7
# -----------------------------------------------------------------------------
# @interview/candidate -- Next.js app built inside the pnpm workspace.
#
# Build from the workspace root so packages/ui and the lockfile are in the context:
#   docker build -f candidate/Dockerfile -t interview-agent/candidate \
#     --build-arg NEXT_PUBLIC_API_BASE_URL=https://api.example.com \
#     --build-arg NEXT_PUBLIC_LIVEKIT_URL=wss://livekit.example.com frontend
#
# NOTE on `output: "standalone"`: this Dockerfile deliberately works with a plain
# `next build` + `next start` (the app's next.config.ts is owned by the frontend team and
# does not set `output`). If they switch it on, the runtime stage can shrink to
# `COPY .next/standalone` + `.next/static` + `public` and `CMD ["node", "server.js"]`;
# nothing else here needs to change.
# -----------------------------------------------------------------------------
ARG NODE_VERSION=22

# Empty by default; compose / --build-context corpca=infra/certs replaces it (infra/certs/README.md).
FROM scratch AS corpca

# ---- base: node + pnpm (version pinned by package.json "packageManager") ------
FROM node:${NODE_VERSION}-alpine AS base
ENV PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH \
    NEXT_TELEMETRY_DISABLED=1 \
    CI=1
# Optional corporate root CA (named build context `corpca`, see infra/certs/README.md): appended
# to the system trust store so apk / pnpm / node can verify through a TLS-inspecting proxy.
COPY --from=corpca / /tmp/corp-certs/
RUN set -eu; for f in /tmp/corp-certs/*.crt; do [ -f "$f" ] || continue; cat "$f" >> /etc/ssl/certs/ca-certificates.crt; done; rm -rf /tmp/corp-certs
ENV NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt
# libc6-compat: required by Next.js SWC / sharp native binaries on Alpine.
RUN apk add --no-cache libc6-compat \
 && corepack enable \
 && corepack prepare pnpm@10.28.0 --activate
WORKDIR /repo

# ---- deps: full install for the build (filtered to this app + its workspace deps) --
FROM base AS deps
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
# Every workspace manifest, so --frozen-lockfile sees the same importers as the lockfile.
COPY console/package.json console/
COPY candidate/package.json candidate/
COPY packages/ui/package.json packages/ui/
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store \
    pnpm install --frozen-lockfile --store-dir /pnpm/store --filter "@interview/candidate..."

# ---- build ------------------------------------------------------------------
FROM deps AS build
# NEXT_PUBLIC_* values are inlined into the browser bundle at build time.
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
ARG NEXT_PUBLIC_LIVEKIT_URL=ws://localhost:7880
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL \
    NEXT_PUBLIC_LIVEKIT_URL=$NEXT_PUBLIC_LIVEKIT_URL \
    NODE_ENV=production
COPY packages/ui packages/ui
COPY candidate candidate
RUN pnpm --filter "@interview/candidate" build \
 && rm -rf candidate/.next/cache \
 && mkdir -p candidate/public   # keep the runtime COPY valid even if public/ is empty or absent

# ---- prod-deps: production-only node_modules, same workspace layout --------------
FROM base AS prod-deps
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
# Every workspace manifest, so --frozen-lockfile sees the same importers as the lockfile.
COPY console/package.json console/
COPY candidate/package.json candidate/
COPY packages/ui/package.json packages/ui/
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store \
    pnpm install --frozen-lockfile --store-dir /pnpm/store --filter "@interview/candidate..."

# ---- runtime ----------------------------------------------------------------
FROM base AS runtime
ENV NODE_ENV=production \
    PORT=3001 \
    HOSTNAME=0.0.0.0
# The workspace layout is preserved so pnpm's relative symlinks
# (candidate/node_modules/@interview/ui -> ../../../packages/ui) stay valid.
COPY --from=prod-deps --chown=node:node /repo/node_modules ./node_modules
COPY --from=prod-deps --chown=node:node /repo/candidate/node_modules ./candidate/node_modules
COPY --from=build     --chown=node:node /repo/packages/ui ./packages/ui
COPY --from=build     --chown=node:node /repo/candidate/.next ./candidate/.next
COPY --from=build     --chown=node:node /repo/candidate/public ./candidate/public
COPY --from=build     --chown=node:node /repo/candidate/package.json /repo/candidate/next.config.ts ./candidate/
USER node
WORKDIR /repo/candidate
EXPOSE 3001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD wget -qO- http://127.0.0.1:3001/ >/dev/null 2>&1 || exit 1
CMD ["node_modules/.bin/next", "start", "-p", "3001", "-H", "0.0.0.0"]
