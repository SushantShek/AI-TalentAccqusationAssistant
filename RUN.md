# Running the Interview Agent locally (Windows + Docker)

Everything below was run on Windows 11 with Docker Desktop (Docker 29.9, Compose v5.7), Python 3.14,
Node 26, `uv` 0.13 and `pnpm` 10.28. All vendors default to **mocks**; only the Anthropic LLM is real
if you set a key. For the architecture see [README.md](README.md) and [docs/](docs/).

## 1. What runs where

| Service | URL / port | Notes |
| --- | --- | --- |
| Recruiter console | <http://localhost:3000> | Next.js; sign in through Keycloak |
| Candidate room | <http://localhost:3001> | Next.js; opened from a one-time join link |
| API | <http://localhost:8000> (`/healthz`, `/docs`) | FastAPI; `/docs` is off when `APP_ENV=prod` |
| Keycloak | <http://localhost:8080> (`admin` / `admin`) | OIDC realm `interview` |
| LiveKit | `ws://localhost:7880` | media server (UDP 52000-52100 with the local override) |
| Cerbos | <http://localhost:3592/_cerbos/health> | authorization decisions |
| MinIO (S3) | <http://localhost:9000> (`minioadmin` / `minioadmin`) | object storage |
| Postgres + pgvector | `localhost:5432` (`interview` / `interview`) | database `interview` |
| Redis | `localhost:6379` | cache, Celery broker |
| Celery worker, voice agent | no port | background processes |
| Langfuse (optional) | <http://localhost:3100> | compose profile `observability` only |

## 2. Prerequisites

| Tool | Version | Install |
| --- | --- | --- |
| Docker Desktop (with Compose) | recent | <https://www.docker.com/products/docker-desktop/> |
| `uv` | 0.13+ | `winget install astral-sh.uv` |
| Python | 3.13+ | `uv` can fetch it; the project needs `>=3.13` |
| Node.js | 22+ | `winget install OpenJS.NodeJS` |
| `pnpm` | **10.28.0** (pinned in `frontend/package.json`) | `npm install -g pnpm@10.28.0` (Node 26 does not ship `corepack`) |
| GNU Make (optional) | any | `winget install ezwinports.make`, then **open a new terminal** |
| Git | any | `winget install Git.Git` |

Docker is the container runtime. The Makefile defaults to Podman, so pass `CONTAINER=docker` to every
container target (`make dev-up CONTAINER=docker`). Everything in this guide also works without `make`.

## 3. Configure

```powershell
Copy-Item .env.example .env        # skip if .env already exists
```

`.env` is for non-secret settings. The defaults use mocks everywhere. To grade and converse with
Claude, set `LLM_PROVIDER=anthropic` in `.env` and keep the **key out of the file** by storing it as a
Windows user environment variable:

```powershell
[Environment]::SetEnvironmentVariable('ANTHROPIC_API_KEY', '<your key>', 'User')
```

Then **close and reopen every terminal** (and the editor) so new processes see it. A real environment
variable wins over anything in `.env`. Leave `ANTHROPIC_API_KEY=` out of `.env`.

> **Important:** the backend reads `.env` relative to the *working directory*. Commands run from
> `backend/` do not find the repo-root `.env`, and silently fall back to `LLM_PROVIDER=mock`. Always
> run backend commands with `uv run --env-file ../.env ...` from `backend/` (used throughout below).

Other switches in `.env`: `STT_PROVIDER`, `TTS_PROVIDER`, `IDV_PROVIDER`, `FACE_DETECTION_PROVIDER`
(all `mock` by default; real ones need vendor keys, see the provider matrix in the README) and
`AUTH_MODE` (`oidc` uses Keycloak; `dev` skips it, see section 7).

Latency budgets for the Haiku sidecars: `SIDECAR_TIMEOUT_MS` (answer scorer, drift and
clarification detectors, per turn; default 4000) and `GUARD_TIMEOUT_MS` (disclosure guard, per
sentence; default 4000). A late answer score is still recorded as grading evidence on a later
turn; a late drift or clarification verdict is dropped. Raise both if the model API is reached
through a slow proxy and the logs show `engine.sidecar_timeout` or `engine.guard_timeout` on
most turns.

## 4. One-time install

```powershell
cd backend
uv sync --extra voice --extra local-speech     # name EVERY extra you want
cd ..\frontend
pnpm install
cd ..
```

`uv sync` removes packages from extras you do not list, so always pass all the extras together
(`--extra vision` too if you use real face detection).

## 5. Start the infrastructure

```powershell
docker compose up -d
docker ps -a --format "{{.Names}} | {{.Status}}"
```

Expect `postgres`, `redis`, `minio`, `livekit`, `keycloak` and `cerbos` to be `healthy`, and
`interview-minio-init` to be `Exited (0)` (it creates the buckets). Keycloak takes about a minute.

`docker-compose.override.yml` is picked up automatically and holds local fixes:

- **MinIO** images from the `bitnamilegacy` mirror (the official ones were withdrawn).
- **LiveKit** media ports moved to UDP `52000-52100` (see `infra/livekit/livekit.local.yaml`),
  because Microsoft Teams holds UDP ports around 50088 and Windows reserves 50000-50059.
- **Keycloak** data volume ownership is fixed by a one-shot `keycloak-init` container.

If `minio-init` fails with "connection refused", it raced MinIO's startup: run `docker compose up -d`
again.

## 6. Database

```powershell
cd backend
uv run --env-file ../.env alembic upgrade head
uv run --env-file ../.env python scripts/seed.py
```

The seed creates the demo requisition, topic sheet, candidate, an interview and a **one-time join
link** (printed as `join_url`, valid for about 3 hours; run the seed again for a fresh one).
`uv` may print `InsecureKeyLengthWarning` and PowerShell may show a red `NativeCommandError`; both are
harmless noise from stderr output, not failures.

## 7. Start the applications

There are two ways: everything in containers (compose profile `app`), or the infrastructure in
containers and the application processes on the host with hot reload (the usual inner loop).

### 7a. Everything in containers

```powershell
docker compose --profile app up -d --build
docker ps -a --format "{{.Names}} | {{.Status}}"
```

This builds the backend, agent (voice and local-speech extras), console and candidate images and
starts `migrate` (schema plus seed, exits 0), `api`, `worker`, `agent`, `console` and `candidate`
next to the infrastructure. Sections 4 and 6 are not needed for this route. The join link is in
the migrate container's output:

```powershell
docker logs interview-migrate | Select-String join_url
```

Notes for this route:

- `ANTHROPIC_API_KEY` is read from the shell that runs `docker compose` (the override passes it
  through), so the user environment variable must be visible in that terminal.
- The worker is the Celery runner, so plan generation and post-interview grading are
  asynchronous: the API answers `202 {run_id, state: running}` and the console polls. Expect
  the plan a minute after it is requested and the report a minute after the interview ends.
- `scripts/e2e_text_interview.py --api-url http://localhost:8000` reports false failures on
  those two steps for the same reason; run it without `--api-url` (it then starts its own
  in-process API) or wait and re-read.
- Stop with `docker compose --profile app down` (`-v` also deletes the data volumes).

### 7b. Application processes on the host

Run each in its own terminal (or in the background).

```powershell
# API (http://localhost:8000)
cd backend; uv run --env-file ../.env uvicorn interview_agent.api.main:app --reload --host 0.0.0.0 --port 8000

# Celery worker (pre/post-interview processing and grading). -P solo is needed on Windows
cd backend; uv run --env-file ../.env celery -A interview_agent.workers.celery_app worker -l info -P solo

# Voice agent (LiveKit); needs the voice extra. Runs the interview over text while STT/TTS are mocks
cd backend; uv run --env-file ../.env python -m interview_agent.agent.main dev

# Web apps
cd frontend; pnpm dev:console      # http://localhost:3000
cd frontend; pnpm dev:candidate    # http://localhost:3001
```

With `make` in a **new** terminal (the install above only updates the path for new shells) the
equivalents are `make dev-up CONTAINER=docker`, `make migrate`, `make seed`, `make api`,
`make worker`, `make agent`, `make console`, `make candidate`. Note the plain targets do not pass
`--env-file`, so for the backend prefer the commands above or export your variables first.

Check everything is up:

```powershell
foreach ($u in 'http://localhost:8000/healthz','http://localhost:3000','http://localhost:3001','http://localhost:8080/realms/interview','http://localhost:3592/_cerbos/health') {
  "{0,-50} {1}" -f $u, (Invoke-WebRequest $u -UseBasicParsing -TimeoutSec 60).StatusCode }
```

## 8. How to access the app

**Recruiter console** — <http://localhost:3000>. Sign in with a Keycloak dev user, password
`password`:

| User | Role | Can do |
| --- | --- | --- |
| `recruiter` | recruiter | create roles, upload topic sheets and resumes, schedule interviews, copy join links |
| `reviewer` | reviewer | read draft reports and transcripts, override grades with a reason, publish |
| `hiring_manager` | hiring_manager | read published reports (region `eu-central-1`, so the `ap-south-1` demo is denied until an admin widens it) |
| `admin` | admin | users and role assignments |
| `interviewer` | interviewer | runs interviewer-copilot interviews for assigned requisitions (Copilot tab) |
| `compliance` | compliance | read-only audit log and ID verification records |

**Candidate interview** — open the one-time `join_url` printed by the seed in a **different browser
window** (or get a fresh one from the console: *Requisitions → role → interview → Join link*). The
candidate app walks through consent, device check and the room. With mock speech providers the
interview runs as text in the room.

**Without Keycloak** — set `AUTH_MODE=dev` for the API and `NEXT_PUBLIC_AUTH_MODE=dev` for the console
(only honoured when `APP_ENV` is `dev` or `test`); the console then shows a role picker. **Without any
backend** — set `NEXT_PUBLIC_MOCK_ROOM=1` and open <http://localhost:3001/join/demo> for a scripted
in-browser agent.

### Interview flow in the candidate room

Each interview has a format, chosen when it is scheduled (console: *Schedule interview → 2. Interview
format*; API: `interview_mode` on `POST /api/v1/interviews`). `INTERVIEW_MODE` in `.env` is only the
default for interviews that did not choose, including those scheduled before the field existed. The
agent reads the format from the API per room, so both formats can run back to back without a
restart.

With the **question bank** format (`question_bank`, the default) the interviewer in the room: greets the candidate,
explains the process, asks for a brief introduction, asks 5 questions from the question bank (2
screening + 3 concept, resume-weighted, "why?" follow-ups, no hints), ends when the questions are
done, the 20-minute limit passes, or the candidate presses *End interview*, and writes the scored
report to `reports/<Name>_<date>_<time>.txt`. With the **adaptive plan** format (`plan`) the
interviewer runs the ID check, then the plan generated from the topic sheet and the resume: depth
ladders per topic, live scoring, per-topic grades and a reviewed report (see `docs/SEQUENCE.md`).
Changing `INTERVIEW_MODE` only changes the default for interviews scheduled afterwards.

### Interviewer copilot (a human interviewer, for example on Teams)

Schedule the interview with format **Interviewer copilot**. The recruiter does not need a join
link: the candidate joins the interviewer's own meeting. The assigned interviewer (dev user
`interviewer`, password `password`; the recruiter can also run it) opens the interview in the
console and uses the **Copilot** tab:

1. **Start interview**: the curated list (built from the resume when the interview was
   scheduled) is shown on the left, grouped by claim; the resume claims sit above it.
2. **First question** / **New topic** hands you one question; click a topic to jump to it.
   *What a strong answer covers* and the references are for you only.
3. Capture the answer: type or paste, or **Microphone**, or **Capture Teams audio** (pick the
   Teams window or tab in the share dialog and tick *Share audio*; stop when the candidate
   finishes and the transcript lands in the box). Edit, then **Record answer**.
4. **Follow up on this topic** writes one follow-up from the answer; **New topic** moves on.
5. **End interview** grades the answers and drafts the report for the reviewer.

The Keycloak realm is imported only on a fresh volume. On an existing dev stack add the role
and user once with the admin API (`admin` / `admin`): create realm role `interviewer`, create
user `interviewer` with attributes `region=ap-south-1`, `business_unit=Digital`, assign the
role; then run the seed again so the user row is assigned to the demo requisition.

Server-side transcription uses `STT_PROVIDER`; the backend image is built with the
`local-speech` extra and the override mounts the Whisper model into the API container.
Recording consent: tell the candidate the conversation is recorded for review.

### Voice (no keys, no downloads)

Set `STT_PROVIDER=windows_speech` and `TTS_PROVIDER=windows_sapi` in `.env` and restart the voice
agent. The interviewer speaks with the installed Windows voices (Microsoft David or Zira) and
listens with the Windows desktop recognizer (en-US), both offline. Accuracy is below Whisper's:
use a headset and speak clearly; the typing box stays available. Check what is installed with:

```powershell
Add-Type -AssemblyName System.Speech
(New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | % { $_.VoiceInfo.Name }
[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | % { $_.Name }
```

Pick a voice with `SAPI_VOICE="Microsoft Zira Desktop"` and speed with `SAPI_RATE` (-10 to 10).
With `whisper_local` or `piper_local` instead, models must be downloaded from Hugging Face; set
`WHISPER_MODEL` to a folder and `PIPER_MODEL_PATH` to the voice file when that site is blocked.

## 9. Question-bank interview (console, no infrastructure needed)

A standalone 20-minute interview: 2 of the 5 screening questions plus 3 concept questions, drawn at
random and weighted by the candidate's resume, no hints, then a text report. Needs only the backend
environment and (for good grading) the Anthropic key.

```powershell
cd backend
uv run --env-file ../.env python -m interview_agent.qa_interview --name "Asha Rao" --resume path\to\resume.pdf
```

Options: `--questions 5`, `--screening 2`, `--minutes 20`, `--grader auto|llm|keyword`, `--seed N`,
`--reports-dir DIR`. The report is written to `reports/<Name>_<YYYY-MM-DD>_<HH-MM-SS>.txt` at the repo
root (git-ignored, it contains candidate data) with the score out of 10, per-question detail against
the reference answers, screening red flags and the full transcript. The question bank is
`backend/interview_agent/qa_interview/questions.json`.

## 10. Grading evaluation, tests and quality

```powershell
cd backend
uv run python -m interview_agent.evals.runner                                   # offline replay, gated
uv run --env-file ../.env python -m interview_agent.evals.runner --mode live --repeats 5   # real model + stability
uv run pytest                          # backend tests
uv run ruff check . ; uv run mypy interview_agent
cd ..\frontend ; pnpm typecheck
```

See [backend/interview_agent/evals/README.md](backend/interview_agent/evals/README.md). Replay only
checks the code around the model; live mode measures quality against human-labelled cases.

## 11. Stop and reset

```powershell
docker compose down            # stop containers, keep data
docker compose down -v         # also delete the database, MinIO and Keycloak volumes (full reset)
```

Stop the API, worker, agent and web apps with Ctrl+C in their terminals. After `down -v`, repeat
sections 5 and 6.

## 12. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| LiveKit: `ports are not available ... UDP 0.0.0.0:500xx` | Teams or Hyper-V holds the port. The override moves the range to 52000-52100; check with `netstat -ano -p udp` and `netsh interface ipv4 show excludedportrange protocol=udp` if you change it. |
| Keycloak exits with `Could not open file ... keycloakdb.mv.db` | Volume owned by root. The `keycloak-init` service in the override fixes it; make sure the override file is present. |
| `minio-init` exits 1 | Started before MinIO was ready. Run `docker compose up -d` again. |
| Backend uses `mock` although `LLM_PROVIDER=anthropic` is in `.env` | Not run with `--env-file ../.env` from `backend/` (the settings file path is relative to the working directory). |
| Anthropic key "not set" | Set it as a user environment variable and open a **new** terminal. |
| `make`: command not found | Installed but the path only updates in new terminals; or install it (section 2). Use the explicit commands otherwise. |
| `faster_whisper` / `piper` missing after `uv sync` | You synced without `--extra local-speech`. Re-run with every extra (section 4). |
| Cannot connect to Podman | The Makefile defaults to Podman. Use `CONTAINER=docker`, or start the Podman machine. `run.ps1` is the Podman-behind-a-proxy route and tunnels the Podman socket to `tcp://127.0.0.1:2375`. |
| Image pulls fail or hang | Corporate proxy: configure the proxy in Docker Desktop settings. |
| Console or candidate image build fails: `apk add ... HTTP 403: Forbidden`, `libc6-compat (no such package)` | The proxy blocks the Alpine package mirror (`dl-cdn.alpinelinux.org`). The backend images are Debian-based and unaffected. Build the two web apps from a Debian base: copy `frontend/console/Dockerfile` (and candidate), change `node:${NODE_VERSION}-alpine` to `node:${NODE_VERSION}-bookworm-slim`, add `RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates wget && rm -rf /var/lib/apt/lists/*` before the corporate-CA step, and replace the `apk add --no-cache libc6-compat` line with just `corepack enable`. Build with `docker build -f <copy> -t interview-agent/console:dev --build-context corpca=infra/certs frontend`, then start without `--build`. |
| A new or changed Cerbos policy is ignored (`... denied` although the policy tests pass) | `watchForChanges` relies on file events that Docker Desktop bind mounts on Windows do not deliver. `docker compose restart cerbos` after editing `policies/cerbos/`. |
| Report endpoint returns 500 `column qa_interviews.interview_id does not exist` | The Postgres volume ran an earlier version of migration `0002_qa_interviews`. `docker compose down -v` and start again (section 5), or add the column by hand if the data matters. |
| Every topic graded `not_enough_evidence`, `turn_evaluations` empty | The answer scorer never finished within its budget (logs: `engine.sidecar_timeout` on each turn) or its JSON was cut off (`engine.sidecar_failed`). Raise `SIDECAR_TIMEOUT_MS` (section 3) and restart the agent. |
| MinIO console on :9001 does not load | The S3 API on :9000 is what the app uses and is healthy; the console is not required. |
| Sign-in loop or 401 in the console | Keycloak not healthy yet (wait a minute), or API and console disagree on `AUTH_MODE`. |
| Join link says expired or invalid | Links are one-time and short-lived. Re-run the seed or generate a new one in the console. |
