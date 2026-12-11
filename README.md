# Interview Agent

An AI interviewer that runs a 45–60 minute live voice-and-video technical interview, grades
the candidate per topic on a four-grade scale calibrated to one of six experience bands, and
hands a human reviewer an evidence-backed draft report. Recruiters create roles and upload
topic sheets and resumes; reviewers override and publish; compliance gets ID verification,
integrity flags and a hash-chained audit trail. Everything runs locally on mock vendors and
switches to Anthropic, Deepgram, Cartesia, LiveKit Cloud and Persona/Onfido by configuration.

## Architecture in one paragraph

A **regional cell** is two Next.js apps (candidate room, internal console), one **FastAPI**
API, a **LiveKit** media server, a **LiveKit Agents** voice worker and a pool of **Celery**
workers over **PostgreSQL 16 + pgvector**, **Redis 7** and **S3** (MinIO locally). The
candidate's browser sends media to LiveKit and only a join token to the API; the agent worker
is the only caller of speech and LLM vendors during an interview; Celery workers run the
pre-interview fan-out (resume and topic-sheet parsing, planning) and the post-interview
fan-out (per-topic grading, synthesis, IDV finalisation). Every console request is authorised
by **Cerbos** (RBAC + ABAC on region, business unit, assignment and clearances) with Postgres
row-level security underneath. Recordings, transcripts, ID frames and reports never leave the
candidate's region. Full design: [docs/DESIGN.md](docs/DESIGN.md); authorization contract:
[docs/AUTHZ.md](docs/AUTHZ.md); room protocol: [docs/PROTOCOL.md](docs/PROTOCOL.md);
operations: [docs/RUNBOOK.md](docs/RUNBOOK.md); decisions: [docs/adr/](docs/adr/).

## Quickstart

> On Windows with Docker Desktop, follow the step-by-step guide in [RUN.md](RUN.md) (setup, how to
> start every service, URLs and logins, and troubleshooting). The summary below uses Podman and `make`.

Prerequisites: [Podman Desktop](https://podman-desktop.io/) (with a running Podman machine and
the Compose extension; `make` uses `podman compose`, or pass `CONTAINER=docker` to use Docker), [uv](https://docs.astral.sh/uv/), Node 22 and
pnpm 10 (`corepack enable`, or `npm install -g pnpm@10.28.0` on Node 26, which ships without
corepack), `make`.

```bash
cp .env.example .env          # mocks everywhere, no credentials needed
make setup                    # uv sync (backend) + pnpm install (frontend)
make dev-up                   # postgres, redis, minio, livekit, keycloak, cerbos
make migrate                  # alembic upgrade head
make seed                     # demo requisition, topic sheet, candidate, interview
```

Then, in separate terminals:

```bash
make api          # FastAPI on :8000 (reload)
make worker       # Celery worker
make agent        # LiveKit voice agent (dev mode) -- needs `uv sync --extra voice` once
make console      # recruiter console on :3000
make candidate    # candidate room on :3001
```

Or run the whole application as containers with the compose `app` profile
(`make app-up`): `migrate` runs once, then `api`, `worker`, `agent`, `console`, `candidate`.

Open <http://localhost:3000>, sign in with one of the dev users, open the demo interview, copy
the join link and open it in another browser window to run the interview against the mock
agent. `make demo` runs a scripted end-to-end interview in-process against the mock LLM with
no browser (`interview_agent.core.simulate`).

### Dev users (Keycloak realm `interview`, password `password`)

Keycloak admin console: <http://localhost:8080> (`admin` / `admin`). The console is the public
OIDC client `console`; the API validates audience `api`.

| user | role | regions | business units | what they can do |
| --- | --- | --- | --- | --- |
| `recruiter` | recruiter | `ap-south-1` | `Digital` | create roles, upload topic sheets and resumes, schedule and watch interviews, IDV verdicts (with `idv` clearance), published reports |
| `reviewer` | reviewer | `ap-south-1` | `Digital` | draft reports, transcripts and recordings (`pii`) for assigned requisitions; override with a reason; publish |
| `hiring_manager` | hiring_manager | `eu-central-1` | `Cloud` | published reports and transcripts (`pii`) for assigned requisitions; comment; never override |
| `admin` | admin | `global` | `all` | users and role assignments; requisition metadata; no candidate PII without clearances |
| `interviewer` | interviewer | `ap-south-1` | `Digital` | sees assigned requisitions and their interviews; runs **interviewer copilot** interviews for them: curated questions from the resume, follow-ups, answer capture; reads the transcript and the draft report, never publishes |
| `compliance` | compliance | `global` | `all` | read-only: audit log, IDV records, published reports, transcripts/recordings with `pii` |

Clearances (`pii`, `idv`) and requisition assignments are user attributes managed in the
console (or `X-Dev-Principal` when `AUTH_MODE=dev`). The seed assigns `reviewer` and
`hiring_manager` to the demo requisition; note the hiring manager's region is deliberately
`eu-central-1`, so they are denied the `ap-south-1` demo report until an admin widens their
regions -- a quick way to see the ABAC rules work.

## Provider matrix

Every vendor sits behind an interface with a mock; selection is by environment variable
(see `.env.example` and `backend/interview_agent/config.py`).

| variable | options | needs | enables |
| --- | --- | --- | --- |
| `LLM_PROVIDER` | `mock` \| `anthropic` | `ANTHROPIC_API_KEY`, `LLM_CONVERSATION_MODEL` (Sonnet), `LLM_GRADING_MODEL` (Opus), `LLM_SIDECAR_MODEL` (Haiku) | live turns, sidecar classifiers, grading and report synthesis |
| `STT_PROVIDER` | `mock` \| `deepgram` \| `whisper_local` \| `windows_speech` | `DEEPGRAM_API_KEY`; `whisper_local` needs `uv sync --extra local-speech` and a downloaded model (`WHISPER_MODEL`); `windows_speech` uses the built-in Windows recognizer | streaming transcription with interim results |
| `TTS_PROVIDER` | `mock` \| `cartesia` \| `elevenlabs` \| `piper_local` \| `windows_sapi` | `CARTESIA_API_KEY` or `ELEVENLABS_API_KEY`; `piper_local` needs the `local-speech` extra and a voice file (`PIPER_MODEL_PATH`); `windows_sapi` uses the installed Windows voices (`SAPI_VOICE`, `SAPI_RATE`) | the interviewer's voice |
| `INTERVIEW_MODE` | `question_bank` (default) \| `plan` | -- | the **default** format for new interviews. Each interview picks its own format when it is scheduled (console: *Schedule interview → Interview format*; API: `interview_mode` on `POST /api/v1/interviews`), the row keeps it, and the agent asks the API which flow to run per room (`GET /agent/v1/interviews/{id}/mode`), so switching needs no restart. `question_bank` is the fixed five-question bank interview (see below); `plan` is the adaptive topic-sheet interviewer described in the design; `copilot` is the interviewer copilot (a human asks, see below) |
| `SIDECAR_TIMEOUT_MS`, `GUARD_TIMEOUT_MS` | milliseconds, default 4000 each | -- | per-turn budget for the Haiku sidecars and per-sentence budget for the disclosure guard; a late answer score is still recorded as grading evidence |
| `IDV_PROVIDER` / `IDV_FALLBACK_PROVIDER` | `mock` \| `persona` \| `onfido` \| `inhouse_facematch` | `PERSONA_API_KEY` or `ONFIDO_API_TOKEN`; `inhouse_facematch` needs the `vision` extra | ID document check, liveness and face match |
| `FACE_DETECTION_PROVIDER` | `mock` \| `mediapipe` | `vision` extra (`uv sync --extra vision`) | multiple-face / left-frame integrity flags |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | self-hosted (`ws://localhost:7880`, `devkey`/`devsecret`) \| LiveKit Cloud (`wss://<project>.livekit.cloud` + project keys) | -- | WebRTC rooms, egress recording, agent dispatch |
| `STORAGE_PROVIDER`, `S3_ENDPOINT_URL` | `s3` (MinIO at `http://localhost:9000` or AWS when empty) \| `memory` (tests) | `S3_ACCESS_KEY`/`S3_SECRET_KEY` locally, IRSA in Kubernetes | per-region buckets `recordings-<region>`, `idv-vault-<region>`, `uploads` |
| `WORKFLOW_RUNNER` | `celery` \| `inprocess` | `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | pre/post-interview fan-out; `inprocess` for tests and `make demo` |
| `AUTH_MODE` | `oidc` \| `dev` | `OIDC_ISSUER`, `OIDC_AUDIENCE`, optional `OIDC_JWKS_URL`; `dev` only honoured when `APP_ENV` is `dev`/`test` | bearer-token auth, or `X-Dev-Principal` JSON for local work |
| `CERBOS_URL` | PDP address | `policies/cerbos/` | every authorization decision |
| `LANGFUSE_*`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `SENTRY_DSN` | empty = off | self-hosted Langfuse, OTel collector, Sentry | LLM traces, latency spans per turn, errors |

### Switching from mocks to real vendors

Edit `.env` (nothing else changes) and restart the processes. Keep secrets out of `.env`:
set `ANTHROPIC_API_KEY` and the other vendor keys as environment variables of the shell (on
Windows a user environment variable, see RUN.md section 3); a real environment variable always
wins over `.env`, and the compose override passes the Anthropic key through to the containers.

```dotenv
LLM_PROVIDER=anthropic
# ANTHROPIC_API_KEY comes from the environment, not from this file
STT_PROVIDER=deepgram
DEEPGRAM_API_KEY=...
TTS_PROVIDER=cartesia
CARTESIA_API_KEY=...
IDV_PROVIDER=persona            # or onfido
PERSONA_API_KEY=...             # or ONFIDO_API_TOKEN=...
IDV_FALLBACK_PROVIDER=inhouse_facematch   # optional, needs the vision extra
# LiveKit Cloud instead of the compose LiveKit:
LIVEKIT_URL=wss://<project>.livekit.cloud
LIVEKIT_API_KEY=API...
LIVEKIT_API_SECRET=...
NEXT_PUBLIC_LIVEKIT_URL=wss://<project>.livekit.cloud   # rebuild the candidate app
```

The agent needs the voice extra: `cd backend && uv sync --extra voice` (the `agent` compose
service and Helm image are built with `UV_EXTRAS=voice`). Prompt caching keeps the
conversational prefix cached for the whole interview, so the switch does not change latency
behaviour materially. Each vendor's data-retention terms are recorded per region in the
provider configuration and a region can disable a vendor (section 12 of the design).

## Question-bank interview

A standalone interview that asks 5 questions (2 screening, then 3 concept; `--screening N` changes
the split) drawn at random from
`backend/interview_agent/qa_interview/questions.json`, weighted toward the candidate's resume,
and writes a text report.

```bash
make qa-interview NAME="Asha Rao" RESUME=path/to/resume.pdf
# or: cd backend && uv run python -m interview_agent.qa_interview --name "Asha Rao" --resume resume.pdf
```

- Each question has a **definition** and a **why it matters** part; if the first answer does
  not cover the why, the interviewer asks "And why does that matter?" once.
- The candidate only hears fixed wording (the question, neutral acknowledgements, a patient
  nudge after 60 s of silence, verbatim repeats on request). Reference answers and scores are
  never spoken, and the model is used only to grade. No hints.
- The whole interview ends at 20 minutes (`--minutes`); no new question starts with under
  45 s left. Unreached questions score 0 and the report says so.
- The bank has two kinds of question; each interview draws 2 of the 5 screening questions, in
  random order and weighted by the resume, then 3 concept questions. **Concept** questions (12) have a definition and a
  "why". **Screening** questions (5) are experience checks with a "good answer" and a
  "red flag / do not schedule" note from the screening guide; they get no automatic "why"
  follow-up, each is scored 1 for matching a good answer and 1 for no red flag, and any red
  flag is listed at the top of the report for a reviewer to confirm. The fifth screening
  question has no red-flag text in the guide, so its good-answer score is simply doubled.
- Report: `reports/<Name>_<YYYY-MM-DD>_<HH-MM-SS>.txt` at the repository root (git-ignored),
  with the score out of 10 (2 points per question: 1 definition, 1 why), per-question detail
  against the reference, and the full transcript. Grading uses the Anthropic grading model
  when `LLM_PROVIDER=anthropic`, otherwise a keyword fallback.

## Interviewer copilot

A third format for interviews a human engineer runs themselves, for example on a Teams call:
the console's **Copilot** tab (role `interviewer`, assigned to the requisition, or the
recruiter) supplies the questions and records the answers; the candidate never uses the
candidate app and never sees the tab.

- **Curated list from the resume.** When a `copilot` interview is scheduled, the worker runs
  `copilot.curate`: one topic per resume claim (the parsed profile is reused as-is), two
  questions per topic written by the conversational model with an *answer guide* and the
  public *references* it drew on (documentation, books, talks). It is an ordinary interview
  plan, so the Plan tab shows it too.
- **One question at a time.** *New topic* takes the next unasked curated question (or the
  first of a topic the interviewer picks); *Follow up on this topic* asks the model for one
  follow-up on the same question, steered by how the last answer scored (climb, hold, pivot).
- **Answer capture.** Type or paste, or capture audio: the microphone, or the Teams window's
  audio via screen-share-with-audio, sent as a short WAV clip to `POST .../copilot/transcribe`
  (the configured STT provider; the API image carries local Whisper). The interviewer edits
  the transcript before recording it.
- **Scoring and report.** Every recorded answer is scored by the same answer scorer as the
  live engine and stored as a turn evaluation with the question and answer as transcript
  segments; *End interview* starts the usual fan-out (per-topic grading, report synthesis,
  reviewer workflow, audit trail).
- **Teams.** Nothing joins the meeting: capture happens on the interviewer's machine. A
  Microsoft Graph meeting bot (visible in the roster, with Teams' own recording notice) is a
  possible later phase. Tell the candidate the conversation is recorded for review.

## Make targets

| target | what it does |
| --- | --- |
| `setup` | `uv sync` + `pnpm install` |
| `dev-up` / `dev-down` | start / stop the infra stack (postgres, redis, minio, livekit, keycloak, cerbos) |
| `app-up` / `app-down` | infra + application containers (compose profile `app`) |
| `migrate` / `seed` | `alembic upgrade head` / `python scripts/seed.py` |
| `api`, `worker`, `agent`, `console`, `candidate` | run one process on the host with reload |
| `demo` | scripted end-to-end interview against the mock LLM (`interview_agent.core.simulate`) |
| `test` | backend pytest with coverage + frontend typecheck |
| `policy-test` | compile Cerbos policies and run `policies/cerbos/tests` |
| `lint`, `fmt`, `typecheck` | ruff / eslint, ruff format, mypy / tsc |
| `tf-validate`, `helm-lint` | `terraform fmt -check` + `validate`, `helm lint` |

## Security notes

- **Regions.** Every candidate row carries a `region`; recordings, transcripts, ID frames
  and reports are written only to that region's buckets and database partition. Cross-region
  reads require the `global` principal attribute and are logged. Production is one cell per
  region (`ap-south-1`, `eu-central-1`, `us-east-1`); the join link encodes the region.
- **PII.** Transcripts and recordings need the `pii` clearance, IDV records the `idv`
  clearance, on top of role and scope. Admins have no PII access by default. Resume PII other
  than skills and project descriptions is redacted before it reaches the LLM; ID frames go to
  the vault bucket only, with 5-minute pre-signed URLs and a separate KMS key.
- **RBAC/ABAC.** Six roles (recruiter, reviewer, hiring_manager, interviewer, admin, compliance) and five
  conditions (`region_ok`, `bu_ok`, `assigned`, `is_owner`, `scope_ok`) in
  `policies/cerbos/policies/`, exactly as specified in `docs/AUTHZ.md`; 323 policy tests run
  in CI. Postgres RLS enforces the region boundary a second time.
- **Audit.** Append-only, hash-chained `audit_events` (logins, policy decisions, uploads,
  IDV verdicts and confirmations, report views, overrides with reasons, publishes, deletions),
  exported nightly to an S3 Object Lock (COMPLIANCE) prefix; Cerbos decision logs go to
  stdout in dev and the log pipeline in production.
- **Candidate boundary.** The candidate app has its own one-time, interview-scoped token,
  its own API routes and its own origin; it never sees grades, rubric or integrity flags.
- **Retention.** Defaults per region: recordings and ID images 90 days after the requisition
  closes, transcripts and reports 24 months, audit 7 years; S3 lifecycle rules in Terraform
  plus the `retention.sweep` task, which writes a deletion event for every object.

## Repository layout

```
interview-agent/
  backend/                 Python 3.13, uv; Dockerfile (api/worker/agent, UV_EXTRAS=voice)
    interview_agent/
      core/                bands, grades, topics, plan, state machine, ladder, grading, simulate
      prompts/             versioned prompt templates and phrase banks
      providers/           llm, stt, tts, idv, face, storage, workflow (+ mocks)
      api/                 FastAPI routers, auth (OIDC), authz (Cerbos), schemas
      db/                  SQLAlchemy models, RLS, repositories
      workers/             Celery app and tasks
      agent/               LiveKit Agents worker
      integrity/           face sampling, focus events, audio heuristics
    alembic/               migrations
    scripts/               seed.py and one-shot tools
    tests/
  frontend/                pnpm workspace; console/ (:3000), candidate/ (:3001), packages/ui/
  policies/cerbos/         .cerbos.yaml, policies/ (schemas, derived roles, resource policies), tests/
  infra/
    terraform/             modules/cell, modules/global, envs/{staging,prod} (one tfvars per cell)
    helm/interview-agent/  chart: api, worker, agent, console, candidate, cerbos, ingress, netpols
    keycloak/              dev realm export (five users)
    livekit/ postgres/     dev server config, init.sql (pgvector, pgcrypto)
  docs/                    DESIGN.md, AUTHZ.md, PROTOCOL.md, RUNBOOK.md, adr/
  docker-compose.yml       infra stack; profile `app` for the application containers
  .github/workflows/ci.yml backend, frontend, policies, compose, docker, infra jobs
  Makefile
```

## Testing

```bash
make test            # backend: pytest --cov (engine, API, agent); frontend: tsc
make policy-test     # Cerbos: compile + 323 policy tests
make lint typecheck  # ruff, eslint, mypy, tsc
make demo            # scripted end-to-end interview on the mock LLM, in-process
make e2e             # whole backend over HTTP: API + real agent session (text mode) + grading + review + publish
```

`make e2e` starts the API with dev auth and the in-process runner, then plays recruiter,
candidate app, voice-agent session (the real `InterviewSession`, `IdCheckStep` and
`AgentApiClient` over the data-channel protocol), reviewer, hiring manager and compliance,
asserting 33 checks including the one-time join link, ID-check gate, tier-C disclosure guard,
override rules, role and region boundaries and the audit hash chain. It needs Postgres and
Redis (`make dev-up`, or native services with the compose credentials). Pointed at the
containerised API with `--api-url`, it reports false failures for plan generation and the
post-interview state, because the Celery runner answers those asynchronously (RUN.md 7a).

CI (`.github/workflows/ci.yml`) runs the same on every push and pull request: `backend`
(ruff, mypy, pytest against Postgres+pgvector and Redis services), `frontend` (lint, build
`@interview/ui`, console and candidate, typecheck), `policies` (Cerbos compile + tests in the
official image), `compose-validate` (all profiles), `docker` (backend, console and candidate
images, no push) and `infra` (`terraform fmt`/`validate`, `helm lint`). Golden-set
evaluations and red-team guardrail tests are described in section 16 of the design.

## Roadmap

Prototype (this repository) -> pilot in one region with sandbox vendor keys -> production in
three cells with Terraform apply, Entra/Okta OIDC, retention jobs and Temporal behind the
`WorkflowRunner` interface -> extensions (Hindi/Hinglish, periodic face re-match, ATS
adapters, optional live coding). Details, risks and open questions:
[docs/DESIGN.md section 19](docs/DESIGN.md#19-roadmap-risks-and-open-questions).
