# Interview flow: sequence diagram

End-to-end flow as exercised in the Docker verification run (recruiter setup, candidate join
over LiveKit, the live interview loop with sidecars, the Celery post-interview fan-out, and
review and publish). Participants are the compose services.

```mermaid
sequenceDiagram
    autonumber
    actor R as Recruiter (console :3000)
    participant KC as Keycloak (OIDC)
    participant API as API (FastAPI :8000)
    participant CB as Cerbos (PDP)
    participant PG as Postgres + pgvector
    participant S3 as MinIO (S3)
    participant Q as Redis (Celery broker)
    participant W as Celery worker
    participant LLM as Anthropic (Sonnet / Haiku / Opus)
    actor C as Candidate (app :3001)
    participant LK as LiveKit (SFU)
    participant AG as Voice agent (livekit-agents)
    actor V as Reviewer / Hiring manager

    rect rgb(240, 244, 255)
    note over R,W: 1. Set-up (pre-interview)
    R->>KC: sign in (password / PKCE, client `console`)
    KC-->>R: access token (iss localhost:8080, realm interview)
    R->>API: POST /api/v1/requisitions (Bearer)
    API->>KC: fetch JWKS, verify token
    API->>CB: check(recruiter, requisition, create)
    CB-->>API: allow (scope_ok)
    API->>PG: insert requisition (+ audit event, hash chain)
    R->>API: POST /requisitions/{id}/topic-sheets (CSV)
    API->>PG: topics v1
    R->>API: POST /api/v1/candidates (resume file)
    API->>S3: put resume (uploads bucket)
    API->>PG: candidate + parsed resume claims
    R->>API: POST /api/v1/interviews (scheduled_at)
    API->>PG: interview (state scheduled) + one-time join token
    API-->>R: join_url
    R->>API: POST /interviews/{id}/plan
    API->>Q: submit plan.generate
    API-->>R: 202 {run_id, state: running}
    Q->>W: plan.generate
    W->>LLM: seed questions per topic (Sonnet, structured)
    W->>PG: InterviewPlan (sheet + resume merged, ladders)
    end

    rect rgb(240, 255, 244)
    note over C,AG: 2. Candidate joins
    C->>API: POST /candidate/v1/join {token}
    API->>PG: consume one-time token, state lobby
    API-->>C: livekit_token, room interview-<id>, session token
    C->>API: POST /candidate/v1/interviews/{id}/consent
    C->>LK: connect(ws://livekit:7880, token) as candidate-<id>
    LK->>AG: job request for room interview-<id>
    AG->>LK: accept, join as agent-<id> "Interviewer"
    AG->>API: GET /agent/v1/interviews/{id}/context (service token)
    API->>PG: plan, band, candidate, idv attempts
    API-->>AG: context (waits for plan.generate if still running)
    AG-->>C: data: audio_mode, state=id_check
    AG-->>C: id_capture start / hold_still
    C-->>AG: id_frame (id, selfie)
    AG->>S3: put frames (idv-vault-<region>)
    AG->>API: POST idv attempt (mock provider verdict)
    AG-->>C: state=intro, greeting (caption + agent_text, TTS audio)
    end

    rect rgb(255, 250, 235)
    note over C,LLM: 3. Interview loop (per candidate turn)
    C-->>AG: speech (Whisper STT) or candidate_text
    par sidecars (Haiku, budget sidecar_timeout_ms)
        AG->>LLM: answer scorer
        AG->>LLM: drift detector
        AG->>LLM: clarification detector
    end
    note right of AG: late answer score is kept and<br/>recorded on a later turn
    AG->>LLM: next question (Sonnet, streamed, cached prefix)
    loop each sentence
        AG->>LLM: disclosure guard (Haiku, guard_timeout_ms)
        AG-->>C: caption + agent_text (+ Piper TTS audio)
    end
    AG->>API: POST batch: segments, turn evaluations, integrity flags, checkpoint
    API->>PG: transcript_segments, turn_evaluations, flags
    C->>API: POST /candidate/v1/interviews/{id}/events (visibility_hidden ...)
    API->>PG: integrity flag focus_lost
    end

    rect rgb(255, 240, 240)
    note over AG,W: 4. End of interview and fan-out
    AG-->>C: state=closing, closing script, state=ended
    AG->>API: POST state ended
    API->>Q: fan-out
    par post-interview tasks
        Q->>W: grading.topic x N
        W->>PG: topic window (segments scored under the topic)
        W->>LLM: grade topic (Opus, line grades + evidence)
        Q->>W: idv.finalise
        Q->>W: recording.finalise (egress; skipped when unavailable)
        Q->>W: integrity.summarise
    end
    Q->>W: grading.synthesise
    W->>LLM: report synthesis (Opus)
    W->>PG: Report (draft), interview state in_review
    end

    rect rgb(245, 240, 255)
    note over V,CB: 5. Review and publish
    V->>API: GET /interviews/{id}/report (reviewer, assigned)
    API->>CB: check(reviewer, report, read_draft)
    API-->>V: draft (publish_blockers: idv_not_confirmed)
    R->>API: POST /interviews/{id}/idv/decision confirmed (assigned/owner recruiter)
    V->>API: POST /reports/{id}/overrides (reason required, 422 if thin)
    V->>API: POST /reports/{id}/publish
    API->>PG: report published, state published, audit event
    V->>API: GET /interviews/{id}/report (hiring manager)
    API->>CB: check(hiring_manager, report, read_published)
    API-->>V: published report
    V->>API: GET /api/v1/audit/verify (compliance)
    API-->>V: {ok: true, checked: N}
    end
```

Notes

- Every API call carries a Keycloak bearer token (console users) or the service token (agent).
  Authorization goes through Cerbos; the local Python table is the fallback for tests.
- With `WORKFLOW_RUNNER=celery` (compose default) plan generation and grading are asynchronous:
  the API answers `202 {run_id, state: running}` and clients poll the interview.
- With mock STT or TTS the room runs in text mode and the candidate app sends `candidate_text`.

## Interviewer copilot format

```mermaid
sequenceDiagram
    autonumber
    actor R as Recruiter (console)
    actor I as Interviewer (console Copilot tab)
    participant API as API
    participant W as Celery worker
    participant LLM as Anthropic (Sonnet / Haiku / Opus)
    participant STT as STT (Whisper in the API image)
    participant PG as Postgres
    actor C as Candidate (on the interviewer's Teams call)

    R->>API: POST /api/v1/interviews {interview_mode: copilot}
    API->>W: copilot.curate
    W->>LLM: questions per resume claim (answer guide, references)
    W->>PG: interview plan (generated_by copilot)
    I->>API: GET /copilot (resume claims reused, curated topics)
    I->>API: POST /copilot/start
    API->>PG: state questioning
    loop each question
        I->>API: POST /copilot/next {new_topic | follow_up}
        opt follow_up
            API->>LLM: one follow-up from the last answer and its score
        end
        API-->>I: current question + answer guide (interviewer only)
        I->>C: asks the question aloud
        C-->>I: answers
        alt audio capture
            I->>API: POST /copilot/transcribe (WAV from mic or Teams window)
            API->>STT: transcribe
            API-->>I: text
        end
        I->>API: POST /copilot/answer {text}
        API->>LLM: answer scorer (Haiku)
        API->>PG: transcript segments + turn evaluation
    end
    I->>API: POST /copilot/end
    API->>W: grading fan-out (same as the other formats)
    W->>LLM: per-topic grading, report synthesis (Opus)
    W->>PG: draft report, state in_review
```

