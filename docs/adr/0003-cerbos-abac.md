# ADR 0003: Authorization as policy-as-code with Cerbos (RBAC + ABAC)

Status: accepted (2026-10) · Contract: `docs/AUTHZ.md` · Design: `docs/DESIGN.md` section 12

## Context

Reports, recordings and ID images are internal and sensitive. Access depends on a role
(recruiter, reviewer, hiring manager, admin, compliance) **and** on attributes: the user's
regions and business units must cover the requisition's, reviewers and hiring managers must
be assigned to it, and PII/IDV data needs explicit clearances. The rules must be reviewable
by compliance, testable in CI, and fast enough to run on every request. Postgres row-level
security already enforces the region boundary at the data layer and stays as a second line.

## Decision

- **Cerbos** as the policy decision point: one resource policy per resource kind
  (`requisition`, `candidate`, `interview`, `transcript`, `recording`, `idv_check`,
  `report`, `audit_event`, `user`), shared **exported variables** for the four conditions
  (`region_ok`, `bu_ok`, `assigned`, `scope_ok`) plus clearance and ownership helpers, and
  **derived roles** (`recruiter_in_scope`, `reviewer_assigned`, `hiring_manager_in_scope`,
  `hiring_manager_assigned`, `admin_in_scope`, `compliance_in_region`) so each role+scope
  combination is defined once.
- The API calls `CheckResources` on every console request with the principal from the OIDC
  token (roles) and the `users` table (regions, business units, clearances, assignments),
  and resource attributes from the row. JSON schemas for principal and resources are
  enforced (`warn` in dev, `reject` in production).
- Policies live in `policies/cerbos/` with a test suite that covers every row of the rules
  table (299 assertions) and runs in CI; the PDP runs as a sidecar or a small deployment and
  pulls policies from git, so a policy change is a reviewed PR, not an image rebuild.
- Every decision is written to the Cerbos decision log and mirrored to the hash-chained
  `audit_events` table.
- Application-level checks stay in the application where they depend on state Cerbos does
  not see: publish is additionally blocked when the IDV check is unconfirmed or an override
  lacks a reason; `read_draft` vs `read_published` is chosen by the API from the report
  status.

## Consequences

- Authorization rules are data, reviewable by compliance and diffable in git; adding a role
  or a region is a policy change with tests, not a code change.
- Two layers (Cerbos + RLS) mean a bug in one does not leak another region's data.
- Principal attributes must be complete: the policies guard list attributes with `has()`
  so a token without `clearances` is denied cleanly rather than erroring.
- Cerbos does not model relationships (who reviews what) beyond what we put in attributes;
  assignments are therefore a principal attribute synced from the `users` table. If
  relationship graphs grow (teams, delegations), OpenFGA is the candidate replacement
  behind the same `authz` module.
- Rejected: OPA (more generic, weaker testing story for this shape), OpenFGA (relationship
  model heavier than needed for five roles), hand-written checks in the API (not
  reviewable, not testable in isolation).
