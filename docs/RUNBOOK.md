# Runbook

Operational procedures for a regional cell. Companion to `docs/DESIGN.md` (sections 5,
11, 12, 17) and `infra/`. Every action below that touches candidate data is itself an
audit event.

## 1. Deploy a cell

Prerequisites: AWS account with the state bucket and lock table for the environment
(`infra/terraform/README.md`), an ECR namespace for the images, a Route 53 zone, the
OIDC provider details, and Secrets Manager entries under
`interview-agent/<env>/<region>/{database,redis,livekit,app,vendors,observability}`.

1. **Infrastructure.**
   ```bash
   cd infra/terraform/envs/prod
   terraform init -backend-config=backend.hcl
   terraform workspace select -or-create eu-central-1
   terraform plan  -var-file=eu-central-1.tfvars -out=plan.out
   terraform apply plan.out            # manual approval step in the pipeline
   terraform output -json cell > /tmp/cell.json
   ```
   Outputs give the cluster name, IRSA role ARNs, RDS/Redis endpoints, bucket names,
   KMS key ARNs and the LiveKit NLB.
2. **Cluster add-ons** (Helm, once per cluster): AWS Load Balancer Controller, metrics
   server, External Secrets Operator with a `ClusterSecretStore` named
   `aws-secrets-manager`, prometheus-adapter (rule for `livekit_agent_rooms_per_pod`),
   OpenTelemetry collector, Langfuse, and LiveKit (host networking on the `agent-cpu`
   pool, `TargetGroupBinding` to the NLB target groups).
3. **Secrets.** Create the application DB user from the RDS master secret and write
   `database.async_url` / `sync_url`; generate the Redis AUTH token, LiveKit keys,
   `app.candidate_token_secret`, `app.service_token`; add vendor keys for the region.
4. **Images.** CI builds `backend`, `agent` (`UV_EXTRAS=voice`), `console` and
   `candidate` tagged with the git SHA; push to the cell's ECR.
5. **Application.**
   ```bash
   helm upgrade --install interview-agent infra/helm/interview-agent \
     -n interview-agent --create-namespace \
     -f infra/helm/interview-agent/values-prod.example.yaml \
     --set image.tag=sha-<commit> \
     --set-json 'serviceAccounts.api.annotations={"eks.amazonaws.com/role-arn":"<api role arn>"}' \
     --set-json 'serviceAccounts.worker.annotations={"eks.amazonaws.com/role-arn":"<worker role arn>"}' \
     --set-json 'serviceAccounts.agent.annotations={"eks.amazonaws.com/role-arn":"<agent role arn>"}'
   ```
   The `migrate` hook runs `alembic upgrade head` before pods roll. Check
   `kubectl -n interview-agent get externalsecret,hpa,pods`.
6. **DNS.** Add the cell to `cells` in the home-region (`us-east-1`) tfvars and apply the
   global layer: latency records for `candidate.`, `console.`, `api.` and the pinned
   `<region>.join.` / `<region>.livekit.` names.
7. **Smoke test.** Sign in to the console, create a requisition in the new region, run
   `make demo` equivalent via the API (`POST /interviews` with a synthetic candidate), and
   confirm that the recording lands in `recordings-<region>` and that a Cerbos decision
   log line appears for the request.

Rollback: `helm rollback interview-agent <rev>`; agent pods drain for up to an hour, so
a rollback never cuts an interview.

## 2. Rotate vendor keys

Keys live only in Secrets Manager; pods read them through the ExternalSecret
(`refreshInterval: 1h`), and the providers re-read `Settings` on process start.

1. Create the new key in the vendor console (Anthropic, Deepgram, Cartesia, ElevenLabs,
   Persona/Onfido, LiveKit Cloud). Keep the old one active.
2. `aws secretsmanager put-secret-value --secret-id interview-agent/<env>/<region>/vendors --secret-string file://vendors.json`
   (all keys in the document; only change the rotated one).
3. Force the sync: `kubectl -n interview-agent annotate externalsecret interview-agent-secrets force-sync=$(date +%s) --overwrite`.
4. Roll the consumers: `kubectl -n interview-agent rollout restart deploy/interview-agent-api deploy/interview-agent-worker`.
   The agent must drain: `kubectl rollout restart deploy/interview-agent-agent` surges new
   pods and lets the old ones finish their interviews (up to 60 min). Old pods keep the old
   key, so do **not** revoke it until `kubectl get pods -l app.kubernetes.io/component=agent`
   shows only new pods.
5. Revoke the old key at the vendor. Record the rotation in the change log (the prototype
   does not yet write an audit event for key rotation).

LiveKit keys: candidates hold room tokens signed with the old secret for up to 3 hours
(`candidate_token_ttl_seconds`); add the new key alongside the old one in the LiveKit
config, switch `LIVEKIT_API_KEY`, and remove the old key only after that window.

## 3. Handle a stuck interview

Symptoms: the console live view stops updating, the candidate hears silence, or the
interview stays in `Questioning` after the room closed.

1. **Locate.** `GET /api/v1/interviews/{id}` gives `state`, `room_name`, `started_at`.
   `redis-cli GET interview:{id}:checkpoint` shows the last checkpoint (plan position,
   ladder level, last turns) and its age.
2. **Agent alive?** `kubectl -n interview-agent logs -l app.kubernetes.io/component=agent --since=10m | grep {room_name}`.
   LiveKit: `lk room list` / `lk room participants {room_name}` (the agent participant is
   `agent-<interview_id>`, see `docs/PROTOCOL.md`).
3. **Agent died mid-interview.** A replacement worker resumes from the Redis checkpoint
   automatically when LiveKit re-dispatches the job. If no agent joins within 60 s, check
   HPA capacity (`kubectl get hpa interview-agent-agent`) and the `agent-cpu` node group;
   scale manually with `kubectl scale deploy/interview-agent-agent --replicas=N`.
4. **Vendor stall.** Spans in Grafana/Tempo show which stage is slow (STT final, LLM first
   token, TTS first byte). The agent speaks a filler phrase after 1.5 s and falls back to
   the secondary STT/TTS adapter; if the LLM is down, abort gracefully (step 6).
5. **Candidate network.** The candidate app reports device and visibility events; a run
   of `focus_lost` plus ICE restarts points at the candidate's side. The closing script
   offers a reschedule.
6. **Abort.** `POST /api/v1/interviews/{id}/abort` (recruiter, needs `scope_ok`) closes the
   room, finalises the Egress recording up to that point and marks the report
   `incomplete`. Never delete the checkpoint before aborting: it is the evidence for what
   the candidate was asked.
7. **Room closed but state not advanced.** Re-enqueue the post-interview flow. There is no
   CLI yet; from a backend shell with the compose environment:
   ```bash
   cd backend && uv run python -c "from interview_agent.workers.celery_app import celery_app; celery_app.send_task('recording.finalise', args=[{'interview_id': '<id>'}])"
   ```
   (every task in `workers/tasks.py` is registered under its dotted name and takes one payload
   dict; the worker must be running). Tasks are idempotent and keyed by
   interview id, so re-running is safe. A candidate who leaves the room before the interview
   ends can also leave it in `intro` or `questioning`: the agent job is cancelled by LiveKit
   before its reconnect grace elapses, so the fan-out never runs; abort (step 6) instead.

## 4. Retention sweep

`retention.sweep` (Celery beat, nightly per region) deletes recordings and ID frames 90
days after the requisition closed, transcripts and reports after 24 months, and keeps
audit exports 7 years (Object Lock makes earlier deletion impossible). S3 lifecycle rules
in `infra/terraform/modules/cell/s3.tf` are the backstop.

**Prototype status:** `retention.sweep` is registered but is a stub that deletes nothing
(`workers/tasks.py`); the dry run, erasure command and legal-hold flag below are the intended
behaviour for the pilot and do not exist yet. Until then, the S3 lifecycle rules are the only
deletion that happens.

- Dry run (planned): a `--dry-run` mode listing objects and rows that would be deleted.
- Each deletion writes a `retention.deleted` audit event with the object key hash; the
  sweep refuses to run if the audit chain head does not verify.
- Erasure request (planned): one operation that finds every object by candidate id and
  region (recordings, transcripts, ID frames, resume, plan, report) and deletes them,
  leaving the audit events, which hold no PII. Legal hold (planned): a flag on the
  requisition that the sweep skips, with an S3 legal hold on the objects.
- Changing defaults: per-region values are Terraform variables
  (`recordings_retention_days`, `idv_retention_days`, `uploads_retention_days`,
  `audit_retention_days`) and the matching settings in the region's Helm values; change
  both in the same PR.

## 5. Incident checklist: suspected integrity issue

Integrity flags (`multiple_faces`, `left_frame`, `focus_lost`, `second_voice`,
`reading_cadence`, `lip_sync_mismatch`) are review items, never verdicts. Use this when
a reviewer, recruiter or an automated threshold raises a suspicion about an interview.

1. **Freeze.** Set the report to `blocked` (`POST /reports/{id}/overrides` with reason
   category `integrity`) so it cannot be published; do not notify the candidate.
2. **Preserve.** Apply an S3 legal hold on the recording and ID frames; export the audit
   events for the interview (section 6). Note the audit chain head hash.
3. **Review the evidence** with `pii`/`idv` clearances only: play the recording at the
   flagged timestamps, read the transcript spans, compare the IDV verdict, match score and
   the recruiter's confirmation. Check the candidate app's focus events against the
   agent's turn log for a consistent timeline.
4. **Rule out false positives.** Known causes: a family member walking past
   (`multiple_faces`), a second monitor (`focus_lost`), speakerphone echo
   (`second_voice`), network jitter (`lip_sync_mismatch`). Thresholds are in
   `integrity/` and tuned on pilot data; record the case for calibration either way.
5. **Decide.** Reviewer and a second reviewer (senior bands) record the outcome as an
   override with a reason; the report is published, marked `incomplete`, or the candidate
   is invited to a repeat interview. The candidate never sees flags.
6. **If the system is suspected** (agent compromised, prompt injection, vendor leak):
   rotate keys (section 2), pull the agent image digest in question from the pipeline,
   check Langfuse for the interview's prompts and outputs, and verify the disclosure guard
   logs show no tier-C release. Open a security incident; preserve the Cerbos decision
   logs for the window.
7. **Close.** Write the incident note with the audit export hash; schedule a golden-set run
   if a prompt or threshold changed.

## 6. Export the audit log

Compliance role, region-scoped (`audit_event: read when region_ok`).

- **API:** `GET /api/v1/audit?region=eu-central-1` returns the events (JSON list) with
  `prev_hash`/`hash`; `GET /api/v1/audit/verify` recomputes the chain server-side and returns
  `{ok, checked, broken_at}`; `GET /api/v1/audit/events/{id}` returns one event. Date-range
  filters, NDJSON streaming and an offline verifier are planned, not implemented.
- **Nightly export (planned):** an `audit.export` task writing `audit/<region>/<date>.ndjson.gz`
  to the recordings bucket with Object Lock COMPLIANCE and the retention date; S3 Inventory
  lists them. Reading requires the compliance IRSA role; the objects cannot be modified or
  deleted by anyone until retention expires. The task is not in the prototype yet.
- **Cerbos decisions:** every allow/deny is in the PDP's stdout decision log (shipped to
  the region's log store) and mirrored to `audit_events` with `action=policy.decision`.
- **Regulator request:** export by region and date range, attach the chain verification
  output, and the `terraform output cell.kms_key_arns` entry proving the key per bucket
  class. Cross-region exports require a `global` compliance principal and are themselves
  logged.
