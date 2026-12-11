# ADR 0001: Core stack -- Python/FastAPI, LiveKit Agents, Next.js, Postgres+pgvector, Celery/Redis, S3

Status: accepted (2026-10) · Design: `docs/DESIGN.md` section 4

## Context

The product is a live voice-and-video interview with an 800 ms (p50) speak-after-candidate
budget, strict PII residency per region, and a requirement to run end-to-end with no paid
credentials. Each vendor (LLM, STT, TTS, IDV) must be swappable; the team is small and
wants one language across API, agent and background work.

## Decision

- **Backend in Python 3.13 with FastAPI and Pydantic v2.** LiveKit Agents is Python-native;
  one language and one dependency tree (uv) for API, agent and workers.
- **LiveKit (self-hosted on Kubernetes, LiveKit Cloud by configuration) with the LiveKit
  Agents framework** for WebRTC, VAD, turn detection, barge-in and server-side Egress
  recording.
- **Anthropic API direct**: Claude Sonnet 5.5 for live turns, Opus 5.5 for grading, Haiku 5.5
  for sidecar classifiers, with prompt caching; Bedrock through the same adapter where a
  jurisdiction requires in-region inference.
- **Deepgram Nova-3** (STT) and **Cartesia Sonic** (TTS, ElevenLabs as the second adapter),
  with local faster-whisper / Piper stand-ins.
- **PostgreSQL 16 + pgvector with row-level security** as the system of record; **Redis 7**
  for live checkpoints, pub/sub and the Celery broker.
- **S3-compatible object storage** (MinIO locally), one bucket set per region, SSE-KMS,
  Object Lock on audit prefixes.
- **Next.js 15 / React 19 / Tailwind / shadcn** in two separate apps (console, candidate)
  sharing `packages/ui`.
- **Kubernetes (EKS) with Terraform and Helm; GitHub Actions** for CI. Nothing depends on an
  AWS-only service, so GCP/Azure remain viable.

## Consequences

- Every paid vendor has a mock; the prototype runs on a laptop with `docker compose`.
- Python on the hot path means careful async discipline; sidecars run concurrently and
  never block the reply (section 15).
- Two frontend deployments double the build matrix but keep the candidate boundary hard.
- Self-hosting LiveKit requires host networking and UDP ranges in the cell; LiveKit Cloud is
  the escape hatch per region.
- Rejected: TypeScript/NestJS backend (no first-class agent SDK), Pipecat/Daily and Vapi
  (smaller ecosystem or less PII control), OpenFGA/OPA for authorization (see ADR 0003).
