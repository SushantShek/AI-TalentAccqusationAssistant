# Authorization contract (API <-> Cerbos policies)

The API asks Cerbos `CheckResources` with the principal below and one resource per row.
Policies live in `policies/cerbos/policies/`. Postgres row filtering by region is applied
before the check as a second layer.

## Principal

`id` = OIDC subject. Roles come from the token's `roles` claim; attributes from claims
or the `users` table.

| attribute | type | values |
| --- | --- | --- |
| `regions` | list[str] | region codes (`ap-south-1`, ...) or `global` |
| `business_units` | list[str] | unit names or `all` |
| `clearances` | list[str] | `pii`, `idv` |
| `assigned_requisitions` | list[str] | requisition ids (uuid strings) |

Roles: `recruiter`, `reviewer`, `hiring_manager`, `interviewer`, `admin`, `compliance`.

## Resources, attributes and actions

Common attributes on every resource: `region` (str), `business_unit` (str),
`requisition_id` (str), `owner_id` (str, may be empty).

| resource kind | extra attributes | actions |
| --- | --- | --- |
| `requisition` | `status` | `create`, `read`, `update`, `close`, `upload_topic_sheet`, `assign_reviewer` |
| `candidate` | `contains_pii: true` | `create`, `read`, `upload_resume` |
| `interview` | `state` | `create`, `read`, `read_live`, `read_plan`, `edit_plan`, `abort`, `run_copilot` |
| `transcript` | `contains_pii: true` | `read` |
| `recording` | `contains_pii: true` | `read` |
| `idv_check` | `contains_idv: true` | `read`, `decide` |
| `report` | `status` (draft, in_review, published, blocked, incomplete) | `read_draft`, `read_published`, `override`, `publish`, `comment` |
| `audit_event` | - | `read` |
| `user` | - | `read`, `manage` |

## Rules (section 12 of the design)

Helper conditions:

- `region_ok`: `"global" in P.attr.regions || R.attr.region in P.attr.regions`
- `bu_ok`: `"all" in P.attr.business_units || R.attr.business_unit in P.attr.business_units`
- `assigned`: `R.attr.requisition_id in P.attr.assigned_requisitions`
- `is_owner`: `R.attr.owner_id != "" && R.attr.owner_id == P.id` (the requisition's owner)
- `scope_ok`: `region_ok && bu_ok`

Note on `is_owner` in dev mode: the API stores `owner_id` as a uuid5 of a non-UUID dev
principal id, and the local Python authorizer accepts either form, but the Cerbos expression
compares the raw `P.id`. With OIDC subjects (UUIDs) both agree; with `X-Dev-Principal` ids
such as `dev-recruiter`, Cerbos denies the owner path (use `assigned_requisitions` instead).

| role | allowed |
| --- | --- |
| recruiter | requisition: all actions when `scope_ok`; candidate: create/read/upload_resume when `scope_ok`; interview: create/read/read_live/read_plan/edit_plan/abort/run_copilot when `scope_ok`; idv_check: read when `scope_ok` and `idv` in clearances; decide when also `assigned` or owner; report: read_published when `scope_ok`; transcript/recording: read when `scope_ok` and `pii` in clearances |
| reviewer | interview: read/read_plan when `scope_ok && assigned`; transcript: read when `scope_ok && assigned` (recording additionally needs `pii`); report: read_draft/read_published/override/publish when `scope_ok && assigned`; idv_check: read when `scope_ok && assigned && idv in clearances` |
| interviewer | requisition: read when `scope_ok && assigned`; interview: read/read_plan/run_copilot when `scope_ok && assigned`; transcript: read when `scope_ok && assigned`; report: read_draft when `scope_ok && assigned`; never publishes or overrides |
| hiring_manager | requisition: read when `scope_ok`; interview: read when `scope_ok && assigned`; report: read_published/comment when `scope_ok && assigned`; transcript: read when `scope_ok && assigned && pii in clearances` |
| admin | user: read/manage; requisition: read when `scope_ok`; no candidate PII by default (no transcript/recording/idv_check unless clearances present) |
| compliance | audit_event: read when `region_ok`; idv_check: read when `region_ok`; report: read_published when `region_ok`; transcript/recording: read when `region_ok && pii in clearances`; everything read-only |

Publish is additionally blocked by the application (not Cerbos) when the IDV check is not
confirmed or any override lacks a reason.

## Dev mode

`AUTH_MODE=dev` lets the API accept `X-Dev-Principal` (JSON of the principal) instead
of an OIDC token, for local work and tests. Never enabled outside `APP_ENV=dev|test`.
