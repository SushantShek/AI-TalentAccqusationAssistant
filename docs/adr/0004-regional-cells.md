# ADR 0004: Self-contained regional cells with a thin global layer

Status: accepted (2026-10) · Design: `docs/DESIGN.md` sections 12, 17 · Infra: `infra/terraform`

## Context

Candidates sit in several jurisdictions; recordings, transcripts, ID images and reports must
stay in the candidate's region, media round-trip time must stay low, and a regulator may
require in-region inference. Recruiters and compliance work across regions and need to find
a candidate without pulling their data across a border.

## Decision

- Each serving region (`ap-south-1`, `eu-central-1`, `us-east-1` initially) is a
  **self-contained cell**: its own VPC, EKS cluster with three node groups (general,
  agent-cpu, integrity), RDS PostgreSQL 16 Multi-AZ, ElastiCache Redis Multi-AZ, S3 buckets
  (`recordings-`, `idv-vault-`, `uploads-<region>`), one KMS CMK per bucket class, IRSA
  roles, LiveKit behind an NLB, observability in-cell. Vendor egress is through NAT with a
  per-region allow-list; a region can disable a vendor.
- A cell is one Terraform module instance (`modules/cell`) in its own workspace, deployed
  with one Helm release; a fourth cell is a `*.tfvars` file and a DNS record.
- A **thin global layer** (`modules/global`, home region `us-east-1`): Route 53 latency
  routing for the console and candidate app, **region-pinned join hostnames**
  (`<region>.join.<domain>`, encoded in the join link so a candidate in India never lands in
  Frankfurt), and a small candidate-id -> region index (a pointer, never data). Identity
  (OIDC) is the customer's provider and global by nature.
- Every candidate-bearing row carries `region`; the API sets the caller's region claims as a
  session variable so Postgres RLS filters rows before any policy check. Cross-region reads
  require the `global` principal attribute and are logged.

## Consequences

- No shared database or bucket across regions: a cell outage affects one region, and
  compliance evidence (keys, buckets, logs) is per region by construction.
- Cost scales with cells (three clusters, three databases); staging runs one cell.
- Cross-region search returns pointers, so recruiter UX redirects to the cell; reports for
  a requisition that spans regions are read per cell.
- Operations are repetitive by design (`docs/RUNBOOK.md` section 1): one procedure, N cells.
- Rejected: one global cluster with region-tagged buckets (data residency by discipline
  only), Aurora Global Database (replicates PII across regions), a single LiveKit region
  (latency).
