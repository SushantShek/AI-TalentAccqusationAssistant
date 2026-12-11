# ADR 0002: Celery on Redis now, Temporal later, behind a `WorkflowRunner` interface

Status: accepted (2026-10) · Design: `docs/DESIGN.md` sections 4, 15

## Context

Pre-interview (resume parse, topic-sheet parse, plan) and post-interview (per-topic grading
fan-out, synthesis, integrity summary, IDV and recording finalisation) are fan-out/join
flows that must survive worker crashes and be idempotent. Temporal is the better long-term
engine for durable workflows, but it adds a cluster, a schema and operational weight the
prototype and pilot do not need. The live conversation itself is not a queue task in either
design: it is a long-lived agent process with Redis checkpoints.

## Decision

- Ship **Celery 5 on Redis** now: chords for fan-out/join, idempotent tasks keyed by
  interview id, task state in Postgres so retries are safe, `acks_late`.
- All callers use a **`WorkflowRunner`** interface (`submit`, `fan_out`, `status`) from
  `interview_agent.providers.workflow`; implementations: `celery` and `inprocess` (tests and
  `make demo`).
- **Temporal** is planned for the production phase: each pre/post-interview flow becomes a
  workflow and each task an activity; the live interview becomes a single long-running
  workflow wrapping the agent process. Callers do not change.

## Consequences

- Operationally simple today: Redis is already in the cell for live state.
- Celery's chord/join semantics are weaker than Temporal's (no history, retries are
  per-task); we compensate with Postgres task state and idempotency keys, and accept that
  a partially failed fan-out is resumed by re-enqueueing (see `docs/RUNBOOK.md` section 3).
- Nothing outside `providers/workflow` may import Celery directly; CI lint enforces it.
- Queue-depth autoscaling is a KEDA ScaledObject on the Redis list length; the Helm chart
  ships a CPU HPA as the placeholder.
- Rejected: Dramatiq (same class, smaller ecosystem); Temporal first (too much operational
  surface for the prototype); Step Functions (AWS-only).
