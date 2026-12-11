<!-- Exported from the Claude Doc 'Interview Agent — System Design'. Diagrams are rendered in the doc; see https://claude.ai/artifact/YL8WPUjcF7SBUEfRty71kM -->

# Interview Agent — System Design

Oct 29, 2026 · @Sushant Shekhar

## 1. Executive summary

The Interview Agent runs a 45–60 minute live voice-and-video technical interview, grades the candidate per topic on a four-grade proficiency scale calibrated to one of six experience bands, and hands a human reviewer an evidence-backed draft report. The candidate talks to a polite, adaptive interviewer; recruiters and hiring managers get per-topic, per-line-of-questioning grades with transcript evidence; compliance gets ID verification, integrity flags and an immutable audit trail.

Four groups use it:

- **Candidates** join from a one-time link, verify their ID on camera, and hold a spoken conversation. They never see grades, rubric, internal notes or integrity flags.
- **Recruiters / coordinators** create roles, upload the topic sheet and the candidate's resume, schedule the interview and watch progress live.
- **Reviewers / hiring managers** read the draft report, override any grade with a reason, and publish. Nothing is final until a human signs off.
- **Admins / compliance** manage access policies, retention and audit exports.

Decisions confirmed in the requirements questionnaire:

| Area | Decision |
| --- | --- |
| Modality | Live voice + video; full audio/video recording and transcript |
| Cloud | AWS (cloud-portable Kubernetes deployment) |
| LLM | Anthropic API direct: Claude Sonnet 5.5 (conversation), Opus 5.5 (grading), Haiku 5.5 (sidecar checks) |
| Workflow engine | Celery + Redis now; interface designed for a Temporal migration |
| ID verification | Third-party IDV and in-house face match, both pluggable; human confirms |
| Internal sign-in | Generic OIDC, any identity provider |
| Regions | Global multi-region; recordings and PII pinned to the candidate's region |
| Interview format | 45–60 min conversational technical deep-dive; no live coding in v1 |
| Inputs | Recruiter uploads topic sheet (CSV/JSON/DOCX) and resume (PDF/DOCX) in the console |
| Grading governance | Agent drafts with evidence; human reviewer overrides and publishes; overrides audited |
| Languages | English first; speech and prompt layers pluggable per language |
| Integrity signals | Multi-face / left-frame, tab-switch, audio anomaly; flagged for review only |
| Credentials | None today; local stand-ins by default, real vendors by configuration |
| Code location | Local repository now; pushed to git later |

## 2. Requirements traceability

Every requested feature maps to a named design element below; the section column says where it is specified.

| Requirement | Design element | Section |
| --- | --- | --- |
| Grade Beginner / Intermediate / High Intermediate / Advanced in the applied category | Proficiency grade scale calibrated per experience band; grade = f(depth reached, answer quality) | 6, 8 |
| Six experience bands: 0–3 SE, 3–7 Sr SE, 7–11 Tech Lead, 11–15 Sr Tech Lead, 15–19 Architect, 19+ Sr Architect | `ExperienceBand` enum with band-specific expectation descriptors injected into planner, question ladder and grader prompts | 6 |
| Topics mix what we assess and what the resume claims | Topic planner merges the role topic sheet (must-cover, weighted) with resume-extracted claims; each plan item tagged with its origin | 7 |
| Dig 3–4 levels deeper when the candidate answers well | Depth ladder per line of questioning (L1 recall → L4 trade-offs/failure modes); sidecar answer scorer gates ascent; descent or pivot on weak answers | 8 |
| Conversations recorded and transcribed | LiveKit Egress records A/V to the region bucket; streaming STT produces a timestamped, speaker-labelled transcript stored alongside | 10, 13 |
| Human-like discussion; bring the candidate back on topic | Barge-in capable voice pipeline; drift detector sidecar triggers a polite redirect phrase bank | 9, 10 |
| Answer clarifying questions with enough but not too much input | Clarification detector sidecar; the agent restates the question, defines terms or gives a bounded example, never the answer; disclosure guard caps what is revealed | 9 |
| Grading per topic and per line of questioning | `LineGrade` (per ladder) rolls up into `TopicGrade`; both carry evidence spans and confidence | 8, 13 |
| Upload topics for a role / position | Topic sheet upload (CSV/JSON/DOCX) parsed into `TopicSheet` with weights and must-cover flags, versioned per role | 7, 14 |
| Always polite and interactive | System prompt persona + tone guard in the disclosure/tone sidecar; short-turn pacing rules | 9 |
| Neither over-share nor under-share | Disclosure policy with three tiers: always-shareable, shareable-on-request, never-shareable; sidecar enforces before TTS | 9 |
| No internal information shared | Never-shareable tier: rubric, grades, band expectations, topic weights, other candidates, reviewer identities, integrity flags | 9, 12 |
| Close on a friendly note | Mandatory `CLOSING` state: thanks, next-steps script approved by the recruiter, no outcome hints | 5, 9 |
| Reports internal, protected by RBAC and ABAC | Cerbos policies: roles (recruiter, reviewer, hiring manager, admin, compliance) plus attributes (region, business unit, requisition ownership, clearance) | 12 |
| Ask the candidate to show ID, verify it, capture for audit | `ID_VERIFICATION` state before questions begin; IDV provider (third-party or in-house face match) returns a verdict; images and verdict stored in the vault bucket; human confirms | 5, 11 |
| Robust and ultra-responsive | Streaming at every stage, speculative generation on interim transcripts, prompt caching, sidecars off the hot path, durable task queue with idempotent tasks | 10, 15 |
| Parallel processing where needed | Pre-interview fan-out, in-turn sidecar evaluators, post-interview per-topic grading fan-out | 15 |

## 3. Architecture overview

Two browser apps, one media server, one agent worker, one API and a pool of workers make up a regional cell; vendors are reached only through adapters, and nothing but the OIDC sign-in leaves the region.

&#91;embedded content: regional cell architecture · 9 components, data layer, vendor adapters\]

The candidate's browser sends media to LiveKit and only a join token to the API; the agent worker is the sole caller of speech and LLM vendors during an interview, and the Celery workers call the same adapters afterwards for grading and ID verification. The API, agent and workers all read and write the regional data layer; the console reaches data only through the API, after a Cerbos decision.

Main flows:

1. **Setup:** a recruiter signs in through OIDC, creates a requisition, uploads the topic sheet and the resume; the API stores the files in the uploads bucket and enqueues parsing and planning.
2. **Interview:** the candidate opens the join link, the API issues a LiveKit token, the agent worker joins the room, runs the ID check and then the conversation; transcript segments, turn scores and integrity flags stream back to the API while Egress records to the region's bucket.
3. **Grading and review:** on room close the API enqueues the post-interview fan-out; reviewers read the draft in the console, override with reasons and publish.

## 4. Technology stack and rationale

The stack is chosen for one measurable goal: the agent begins speaking within 800 ms (p50) of the candidate finishing, while every interview survives a worker crash and every byte of PII stays in its region. Each layer below is swappable behind an interface; the prototype ships with a local stand-in for every paid vendor.

| Layer | Choice | Why this one | Alternatives considered |
| --- | --- | --- | --- |
| Real-time media | LiveKit (open source, self-hosted on Kubernetes; LiveKit Cloud by config) with the LiveKit Agents framework | WebRTC SFU with built-in VAD, turn detection and barge-in; Egress records server-side; Python-native agent SDK | Pipecat/Daily (smaller ecosystem); Vapi (managed, less PII control) |
| Speech-to-text | Deepgram Nova-3 streaming | \~300 ms partials, strong on Indian, UK and US accents, language switch by parameter | Azure Speech; AssemblyAI; local faster-whisper (dev stand-in) |
| Text-to-speech | Cartesia Sonic; ElevenLabs Flash v2.5 as second adapter | 80–120 ms time-to-first-byte, natural prosody, multilingual later | Azure Neural; local Piper (dev stand-in) |
| LLM | Anthropic API: Claude Sonnet 5.5 (live turns), Claude Opus 5.5 (grading, report), Claude Haiku 5.5 (sidecar classifiers) | Sonnet is the fastest high-quality conversational model; Opus gives the most defensible grades; Haiku runs cheap parallel checks; prompt caching on system prompt, rubric and resume cuts latency and cost | Amazon Bedrock when a jurisdiction requires in-region inference (same adapter) |
| Backend | Python 3.13, FastAPI (async), Pydantic v2 | LiveKit Agents is Python-native; one language across API, agent and workers | TypeScript/NestJS (no first-class agent SDK) |
| Task queue | Celery 5 on Redis, idempotent tasks, result backend in Redis (database 2); task outcomes that matter are written to Postgres by the tasks themselves | Simple to run now; the `WorkflowRunner` interface isolates it so Temporal is a drop-in later | Temporal (planned); Dramatiq |
| Database | PostgreSQL 16 with pgvector and row-level security; Redis 7 for live state and pub/sub | Mature on every cloud; RLS enforces region and tenancy at the data layer | — |
| Object storage | S3-compatible: MinIO locally, S3 in production; one bucket per region; SSE-KMS; Object Lock on audit prefixes; separate vault bucket for ID images with 5-minute pre-signed URLs | Recordings and IDs never cross a region boundary; audit records are immutable | GCS, Azure Blob (same adapter) |
| Authorization | Cerbos (policy-as-code, sidecar, sub-millisecond decisions, decision audit log) | RBAC roles plus ABAC conditions on region, business unit, requisition ownership live in YAML and are unit-tested in CI | OpenFGA (relationship-based); OPA (more generic) |
| Authentication | OIDC via any provider; Keycloak in development | No vendor lock-in; Entra ID, Okta or others plug in by configuration | — |
| ID verification | `IdvProvider` interface: Persona or Onfido adapter; in-house ArcFace face-match adapter; human review queue | Both options requested; either can be primary with the other as fallback | Veriff, Jumio |
| Integrity | MediaPipe face detection on sampled frames; browser Page Visibility API; energy/pitch-based second-voice heuristic (pyannote diarization in production) | Runs off the conversational hot path; outputs review flags, never verdicts | — |
| Frontend | Next.js 15, React 19, TypeScript, Tailwind, shadcn/ui, LiveKit React components; two apps: Candidate Room and Internal Console | Typed, fast, first-party LiveKit components | — |
| Infrastructure | Kubernetes (EKS) with Terraform and Helm; GitHub Actions CI | Cloud-portable by construction | — |
| Observability | OpenTelemetry to Grafana, Tempo and Loki; Langfuse (self-hosted) for LLM traces and grading evals; Sentry | Every agent decision is traceable to a prompt and a transcript span | — |

AWS is the primary cloud: it has the widest region coverage for the candidate base (Mumbai, Hyderabad, Frankfurt, Northern Virginia, Sydney and others), Bedrock offers in-region Claude where a regulator demands it, and S3 Object Lock meets the audit-immutability need. Nothing above depends on AWS-only services, so GCP or Azure remain viable.

## 5. Interview lifecycle

An interview moves through ten states, and two of them are gates no code path can skip: `ID check` before the first question and `In review` before anything is published.

&#91;embedded content: interview lifecycle · 10 states, 2 human gates\]

Questioning loops once per planned topic; the lower row runs right to left after the room closes. An interview can be aborted from any state before Ended (the candidate stops, does not show, or the recruiter cancels); the recording up to that point is kept and the report is marked incomplete.

| State | Exit condition | Owner |
| --- | --- | --- |
| Scheduled | Candidate opens the one-time join link | Candidate |
| Lobby | Camera and microphone pass the device check; consent to recording and ID capture recorded | Candidate app |
| ID check | IDV provider returns pass, or the single retry is used; a fail lets the interview continue but blocks publishing | Agent and IDV provider |
| Intro | Agent has introduced itself, stated the recording notice and confirmed the candidate is ready | Agent |
| Questioning | All planned topics done or the time budget spent; re-planned after each topic | Agent and planner |
| Closing | Thanks and the next-steps script delivered; process questions answered | Agent |
| Ended | Room closed; Egress recording finalised and checksummed | LiveKit and API |
| Grading | Post-interview fan-out complete; report draft written | Celery workers |
| In review | Reviewer has signed off; every override has a reason; a human has confirmed the ID check | Reviewer |
| Published | Readable by roles whose attributes match the requisition | Cerbos |

## 6. Levelling model: bands and grades

A grade is always relative to the band the candidate applied for: the same answer can be Advanced for a Software Engineer and Intermediate for a Tech Lead, because the question ladder and the grader's expectations are different for each band. The report also states which band the candidate's performance best fits, so a candidate who applied at one level can be considered for another.

### Experience bands

| Band | Years | What the interview tests at this band |
| --- | --- | --- |
| Software Engineer | 0–3 | Language and framework fundamentals, data structures, debugging, writing clean tested code, understanding a design handed to them |
| Senior Software Engineer | 3–7 | Owning a feature end to end, module and API design, performance tuning, testing strategy, mentoring juniors |
| Tech Lead | 7–11 | Technical direction of one team, service-level system design, operational ownership (SLOs, incidents), trade-off reasoning, review culture |
| Senior Tech Lead | 11–15 | Multi-team systems, cross-cutting concerns (security, scalability, cost), technical roadmaps, migration strategy |
| Architect | 15–19 | Platform and enterprise architecture, patterns across domains, non-functional governance, build-versus-buy, reference architectures |
| Senior Architect | 19+ | Organisation-wide architecture strategy and standards, large-scale transformation, risk and compliance architecture, influence across business units |

The band is set from the role's requisition, not inferred from the resume. The planner reads the resume's stated years only to flag a mismatch for the recruiter (for example a 12-year resume applying to a 3–7 role).

### Proficiency grades

Each grade is tied to the deepest ladder level the candidate handled well (section 8), so the grade is explainable by the transcript.

| Grade | Deepest level handled well | What the candidate demonstrated |
| --- | --- | --- |
| Beginner | Level 1 (recall) | Names concepts and definitions; cannot apply them to the scenario or explain why |
| Intermediate | Level 2 (apply) | Applies the concept correctly in a standard case and explains the reasoning |
| High Intermediate | Level 3 (analyse) | Compares alternatives, handles edge cases, states trade-offs and when the approach does not fit |
| Advanced | Level 4 (evaluate and extend) | Reasons about failure modes, scale, cost and evolution over time; cites real experience; could teach it |

A grade needs at least two scored answers on the ladder; with fewer, the topic is reported as **Not enough evidence** rather than guessed. Each grade carries a confidence (low, medium, high) from answer count, scorer agreement and transcript quality.

### Band fit

The report summarises band fit in one line: **At band** (most must-cover topics High Intermediate or Advanced), **Below band** (most must-cover topics Beginner or Intermediate), or **Above band** (Advanced across must-cover topics and strong on the next band's probes). The engine spends the last ladder level on a probe written for the next band when the candidate has reached Advanced quickly, which is what makes Above band an evidenced call rather than an impression.

## 7. Topic planning

The plan for an interview is the role's topic sheet merged with claims extracted from the candidate's resume, allocated against a 40-minute questioning budget, and re-planned after every topic from the time left. Every planned item records its origin (sheet, resume or both) so the report can say what was assessed because the role demanded it and what was assessed because the candidate claimed it.

### Inputs

The recruiter uploads a topic sheet per role. CSV, JSON or DOCX tables are accepted; all are parsed into the same structure and versioned, so an interview always records which sheet version it used.

```csv
topic,subtopics,weight,must_cover,target_depth,band_notes
Distributed systems,"consistency;partitioning;idempotency",5,true,4,"TL+: expect production incident stories"
Java and JVM,"concurrency;GC;memory model",4,true,3,"SE: fundamentals; Sr SE: tuning"
Cloud architecture (AWS),"IAM;networking;cost",3,false,3,
Testing strategy,"unit;contract;chaos",2,true,2,
System design,"capacity;caching;queues",5,true,4,"Architect: multi-region"
```

The resume (PDF or DOCX) is parsed into claims: skills with stated years, projects with the technologies used, roles held, and quantified achievements. Each claim keeps the sentence it came from so the agent can quote it back naturally ("You mention moving the billing service to Kafka…").

### Merge

1. Resume claims are matched to sheet topics by embedding similarity (pgvector) with a conservative threshold; a match marks the topic **both** and attaches the claim as question context.
2. Unmatched sheet topics stay **sheet-only**; they are still asked, with generic context for the band.
3. Unmatched resume claims become **resume-only** topics, capped at 25% of the questioning budget. Their purpose is to verify what the candidate asserted.
4. Topics the recruiter pins or excludes in the console preview override the merge.

### Time allocation

Of a 50-minute session, 3 minutes go to the opening, 3 to ID verification, 4 to closing and buffer, and 40 to questioning. Must-cover topics are allocated first in proportion to weight; remaining minutes go to optional and resume-only topics. Each topic gets one or two lines of questioning (ladders), each with a seed question written for the band and the attached resume context.

### Ordering and re-planning

The first topic is the candidate's strongest resume claim that also appears on the sheet, so the conversation opens on ground the candidate knows. Must-cover topics follow, interleaved with resume-only verification so the interview does not feel like two separate blocks. After each topic closes, the planner re-runs with the minutes left: it drops optional topics first, then shortens ladders, and never drops a must-cover topic without recording that it was cut for time.

## 8. Adaptive deep-dive and grading

Each line of questioning is a four-level ladder; the agent climbs one level after each good answer, holds for one lateral probe after a partial answer, and pivots after two weak answers. The deepest level handled well becomes the line's grade, and every grade points at the transcript spans that justify it.

### The ladder

| Level | Cognitive demand | Example on "idempotency" for a Tech Lead |
| --- | --- | --- |
| 1 Recall | Define or name | "What does idempotency mean for a payment API?" |
| 2 Apply | Use it in a standard case | "How would you make the retry of a charge request safe?" |
| 3 Analyse | Compare, find edge cases, state trade-offs | "Your idempotency key store is down. What are your options and what does each cost you?" |
| 4 Evaluate and extend | Failure modes, scale, cost, evolution; real experience | "Tell me about a time duplicate charges happened anyway. What did the post-mortem change?" |
| Next-band probe | One question written for the band above | Asked only after a fast climb to level 4; feeds the band-fit call |

Senior bands (Tech Lead and above) start at level 2; the agent only drops to level 1 if level 2 fails. Each ladder has a time cap (6–8 minutes by weight) so one strong topic cannot consume the interview.

### Per-turn scoring

After every candidate turn, the answer scorer sidecar (Claude Haiku 5.5, running in parallel with the conversational model) returns a structured verdict: correctness, depth and specificity on 0–1 scales, a hedging flag, a needs-clarification flag, and the quote that best supports the score. The conversational model receives only a compact hint (climb, hold, pivot) so its own prompt stays short and fast.

| Composite score | Agent action |
| --- | --- |
| 0.70 or higher | Climb one level; acknowledge briefly and ask the next-level question |
| 0.40 to 0.69 | Hold; one lateral probe at the same level (a different angle or a concrete scenario) |
| Below 0.40 | Mark weak; after two weak answers on a ladder, pivot to the next line or topic with a graceful transition |

### Line and topic grades

- **Line grade** = deepest level with a composite score of at least 0.60, plus the per-level scores, evidence spans (transcript segment ids with start and end timestamps) and the scorer's notes.
- **Topic grade** = the line grades rolled up: the highest level reached well, lowered one step when the lines disagree by two or more levels. The level maps to Beginner, Intermediate, High Intermediate or Advanced as in section 6.
- **Confidence** = high when two or more lines agree and the post-interview grader agrees with the live scorer; medium when one of those holds; low otherwise. Low confidence is shown to the reviewer as a reason to listen to the recording.

### Post-interview grading

When the room closes, one Claude Opus 5.5 call per topic re-grades from the full transcript without seeing the live scores (fan-out, section 15). It returns the same structure plus strengths, gaps and a two-sentence narrative. Where live and post-interview grades differ by more than one step, the topic is flagged **Disagreement** and confidence is set to low. A final synthesis call writes the report summary, the band-fit line and the recruiter-facing next-step suggestions. Reviewer overrides are stored beside the model's grade, never over it, so calibration can measure drift between the two.

## 9. Conversation guardrails

The agent is warm, concise and neutral: it acknowledges every answer without evaluating it, steers politely when the conversation drifts, helps a candidate understand a question without answering it, and never reveals anything from the internal tier. Four sidecar classifiers enforce this on every turn, independent of the conversational prompt.

### Persona and pacing

- Introduces itself by name as an AI interviewer, states that the session is recorded, and confirms the candidate is ready before the first question.
- Turns are at most two sentences plus one question. Acknowledgements are neutral ("Thank you, that is clear") rather than evaluative ("Great answer"), so the candidate cannot read grades from tone.
- Allows up to eight seconds of silence before a gentle nudge ("Take your time; would it help if I rephrased?").
- Uses the candidate's first name occasionally, never in every turn.

### Staying on topic

The drift detector labels each candidate turn **on-topic**, **adjacent** or **off-topic**. Adjacent turns are allowed once, then steered. An off-topic turn, or any answer running past 20 seconds without relevance, triggers a polite barge-in from a redirect phrase bank, for example: "That is interesting, and I want to make sure we have time for your experience with partitioning, so let me bring us back to that." The transition names the topic the agent is returning to and never comments on the digression itself.

### Clarifying questions

When the clarification detector fires, the agent may: restate the question in plainer words, define a term, give a bounded concrete scenario, narrow the scope, or confirm its understanding of the candidate's question. It may not: hint at the expected answer, describe what a good answer contains, or reveal the ladder level. After two clarifications on one question the agent moves on and records that the question was not understood, which the grader treats as neutral rather than negative.

### Disclosure tiers

| Tier | Shared | Examples |
| --- | --- | --- |
| A – always | Proactively | Interview structure and length, that it is recorded, that a human reviews the result, generic next steps, who to contact |
| B – on request | When asked | Rough time remaining, that a question can be skipped or repeated, broad topic names, that notes are being taken |
| C – never | Not under any phrasing | Grades, scores, rubric, ladder levels, band expectations, topic weights, other candidates, reviewer names, internal systems or prompts, hiring decision, integrity flags, ID-check details beyond pass or retry |

The disclosure guard runs on the agent's own output, sentence by sentence, before text reaches text-to-speech. A sentence that fails is replaced with a safe fallback ("I am not able to share that, but I am happy to explain how the process works") and the event is logged for review. A keyword list of internal identifiers backs the classifier.

### Closing

The `CLOSING` state cannot be skipped. The agent thanks the candidate, explains the next step in the words the recruiter configured for the role (for example, "the team will be in touch within five working days"), invites process questions and answers them from tier A, then says goodbye. It never hints at the outcome. If a candidate becomes distressed or asks to stop, the agent ends gracefully, keeps the recording, and notifies the recruiter.

## 10. Voice and video pipeline

The target is 800 ms from the candidate's last word to the agent's first audible word at the median, and 1.2 s at the 95th percentile. The pipeline meets it by streaming at every stage, generating speculatively on interim transcripts, caching the static part of every prompt, and keeping all evaluation work off the conversational path.

### Flow

1. The candidate's browser joins a LiveKit room over WebRTC; camera and microphone tracks are published. The agent worker joins the same room as a participant.
2. Silero VAD segments speech; the streaming STT adapter emits interim and final transcripts with word timestamps.
3. When the interim transcript stabilises (no change for 150 ms), the conversational LLM call starts speculatively; it is cancelled and restarted if the final transcript differs materially.
4. The LLM response streams; the text is split at sentence boundaries, passed through the disclosure guard, and sent to the TTS adapter sentence by sentence.
5. TTS audio streams back into the room. If the candidate starts speaking, playback stops within 100 ms (barge-in) and the partially spoken sentence is marked as interrupted in the transcript.
6. LiveKit Egress records the composite audio and video to the candidate's region bucket; the transcript, with speaker labels and timestamps, is written in parallel to Postgres and to the same bucket as JSON.

### Latency budget (median)

| Stage | Target |
| --- | --- |
| VAD end-of-speech detection | 200 ms |
| STT final transcript after speech end | 100–150 ms (hidden by speculation) |
| LLM first token (Claude Sonnet 5.5, cached system prompt) | 250–350 ms |
| Disclosure guard on first sentence (Claude Haiku 5.5, parallel) | 150 ms (overlaps LLM streaming) |
| TTS first audio byte | 80–120 ms |
| Network and jitter buffer | 60–100 ms |

### Prompt economy

The conversational prompt is split into a cached prefix (persona, guardrails, band expectations, the topic plan, the resume summary, all under Anthropic prompt caching) and a short live suffix (the last six turns, the current ladder position, and the sidecar hint). The suffix stays under 1,500 tokens, which keeps first-token latency flat for the whole interview.

### Degraded modes

- STT vendor outage: automatic fallback to the secondary STT adapter; if both fail, the candidate app shows a typed-answer box and the interview continues in text.
- TTS vendor outage: fallback adapter; last resort is on-screen text of the agent's turn.
- LLM slow response over 2.5 s: the agent plays a short filler ("Let me think about that for a moment") once per turn, never twice.
- Agent worker crash: the interview state is checkpointed in Redis after every turn; a replacement worker rejoins the room and resumes from the last checkpoint with an apology for the pause.
- Candidate connection drop: the room stays open for 10 minutes; on rejoin the agent recaps the question it was on.

### Language

English is the only language in v1. The STT, TTS and prompt layers each take a language code, and phrase banks (redirects, acknowledgements, closing) are stored per language, so adding a language means adding adapters and phrases, not changing the engine.

## 11. Identity verification and interview integrity

No question is asked until the candidate has shown a government ID on camera and the ID verification provider has returned a verdict; a human confirms the verdict before the report is published. During the interview, three integrity detectors raise review flags that reviewers see and candidates never do.

### ID verification step

1. After consent, the agent asks the candidate to hold their ID up to the camera, guides framing ("a little closer, please") using live face and document detection, and captures the best frame plus a live selfie frame.
2. The captured images go straight to the region's ID vault bucket (never to the recordings bucket, never to the LLM). The transcript records only that the step occurred.
3. The configured `IdvProvider` runs:
   - **Third-party** (Persona or Onfido): document authenticity, data extraction, liveness and face match against the selfie. Returns pass, fail or needs-review with reason codes.
   - **In-house face match**: ArcFace embeddings of the ID photo and the selfie, cosine similarity against a tuned threshold, plus a basic document-region check. Returns match score and verdict.
   - Either can be primary with the other as fallback; both can run and disagree, in which case the result is needs-review.
4. A pass lets the interview proceed. A needs-review or fail lets the agent offer one retry; after that the interview still proceeds (so the candidate's time is not wasted) but the report is blocked from publishing until a human resolves the check.
5. The recruiter sees the verdict, the captured frames via a 5-minute pre-signed URL, and the provider's reason codes, and records confirm or reject. That decision, the provider payload hash and the frame object keys are written to the immutable audit log.

Stored data: ID image, selfie frame, provider verdict and reason codes, match score, reviewer decision. Retention follows the region's policy (section 12); extracted document fields are not stored unless the role's policy requires them.

### Integrity detectors

| Signal | How it is measured | Flag raised |
| --- | --- | --- |
| Multiple faces or candidate left frame | Face detector on one video frame every 2 seconds, off the hot path | `multiple_faces` when more than one face persists for 5 seconds; `left_frame` when no face persists for 10 seconds |
| Tab or window switch | Browser Page Visibility and focus events posted by the candidate app with timestamps | `focus_lost` with duration; repeated events summarised |
| Audio anomalies | Second-voice energy and pitch heuristic; speaking-rate and pause pattern consistent with reading; lip-movement to speech correlation on sampled frames | `second_voice`, `reading_cadence`, `lip_sync_mismatch`, each with a confidence |

Flags are time-stamped so a reviewer can jump to the moment in the recording. They are shown as **review** items, never as a verdict, and the report template says so. Periodic face re-match to the verified ID is not enabled in v1; the data model already carries the field so it can be switched on later.

## 12. Security, access control and data residency

Access to any report, recording or ID image requires both a role that allows the action (RBAC) and attributes that match the resource (ABAC): the user's region and business unit must cover the requisition's, and reviewers must be assigned to the requisition. Cerbos evaluates these rules as policy-as-code; Postgres row-level security enforces the region boundary a second time underneath.

### Roles

| Role | Can do |
| --- | --- |
| Recruiter | Create roles, upload topic sheets and resumes, schedule interviews, watch live status, see ID-check verdict and frames for their requisitions, see published reports |
| Reviewer | Read draft reports, transcripts and recordings for assigned requisitions; override grades with a reason; publish |
| Hiring manager | Read published reports and transcripts for their requisitions; comment; cannot override |
| Admin | Manage users and role assignments, retention settings, provider configuration; no access to candidate PII by default |
| Compliance | Read-only across regions they are cleared for: audit log, IDV records, integrity flags, retention evidence |

### Attributes used in policy conditions

- **Principal:** roles, `region` (one or more, or `global`), `business_unit` (one or more, or `all`), `clearance` (`pii`, `idv`), `assigned_requisitions`.
- **Resource:** `region`, `business_unit`, `requisition_id`, `owner_id`, `status` (draft, published), `contains_pii`, `contains_idv`.
- A report in `eu-central-1` for business unit Cloud is readable by a reviewer with `region: [eu-central-1]`, `business_unit: [Cloud]` and that requisition in `assigned_requisitions`; the same reviewer is denied the recording unless they also hold `clearance: pii`.

Policies live in `policies/cerbos/` with unit tests that run in CI; the API calls Cerbos on every request with the principal from the OIDC token and the resource attributes from the row. Every allow and deny decision is written to the Cerbos audit log and mirrored to the application audit table.

### Candidate-facing boundary

The candidate app has its own token type (a one-time, interview-scoped JWT), its own API routes, and no access to any internal resource. The two Next.js apps are separate deployments with separate origins, so a bug in the console cannot leak into the candidate experience.

### Data residency and encryption

- Each candidate record carries a `region`. Recordings, transcripts, ID images and reports are written only to that region's buckets and database partition; cross-region reads require the `global` attribute and are logged.
- All buckets use SSE-KMS with a key per region; the ID vault uses a separate key with a tighter key policy. Objects under the `audit/` prefix are written with S3 Object Lock in compliance mode.
- Transport is TLS 1.2 or higher everywhere; WebRTC media is encrypted (SRTP) end to end between browser, SFU and agent.
- Vendor calls (STT, TTS, LLM, IDV) send only what the step needs: audio and transcript to speech vendors, transcript and plan to the LLM, ID and selfie frames to the IDV provider. Resume PII other than skills and project descriptions is redacted before it reaches the LLM. Each vendor's data-retention terms are recorded per region in the provider configuration, and a region can disable a vendor.

### Audit log

An append-only `audit_events` table (and a nightly export to the Object-Locked prefix) records who did what to which resource and when: logins, policy decisions, uploads, interview start and end, IDV verdicts and human confirmations, every report view, every grade override with its reason, every publish, every retention deletion. Events carry the actor's token id and IP, and are hashed in a chain so tampering is detectable.

### Retention

Defaults per region are configurable: recordings and ID images 90 days after the requisition closes, transcripts and reports 24 months, audit log 7 years. Deletion jobs run per region and write a deletion event to the audit log. A candidate's subject-access or erasure request is a single operation that finds every object by candidate id and region.

## 13. Data model

Every row that can hold candidate data carries a `region` column, and the API connects to Postgres with the caller's region claims set as a session variable so row-level security hides rows from other regions before any policy check runs. Grades are stored at line level and rolled up, never only as a summary, so a reviewer can always trace a grade to the words that earned it.

| Entity | Key fields | Notes |
| --- | --- | --- |
| `requisition` | id, title, band, business\_unit, region, status, closing\_script, owner\_id | The open role; one topic sheet version is active at a time |
| `topic_sheet` | id, requisition\_id, version, source\_file\_key, parsed\_at | Versioned; interviews reference the version they used |
| `topic` | id, topic\_sheet\_id, name, subtopics\[\], weight, must\_cover, target\_depth, band\_notes | Parsed rows of the sheet |
| `candidate` | id, region, full\_name, email, phone, resume\_file\_key, resume\_claims (jsonb), stated\_years | PII columns are encrypted at the application layer in addition to disk encryption |
| `interview` | id, requisition\_id, candidate\_id, topic\_sheet\_id, region, scheduled\_at, state, join\_token\_hash, started\_at, ended\_at, room\_name | State follows the machine in section 5 |
| `interview_plan` | id, interview\_id, version, items (jsonb), minutes\_total, generated\_by | Items hold topic id, origin (sheet, resume, both), minutes, ladders with seed questions |
| `transcript_segment` | id, interview\_id, speaker, text, start\_ms, end\_ms, interrupted, stt\_confidence | The unit evidence spans point at |
| `turn_evaluation` | id, interview\_id, segment\_id, ladder\_id, level, correctness, depth, specificity, composite, hedging, needs\_clarification, evidence\_quote | One per candidate turn from the live scorer |
| `line_grade` | id, interview\_id, topic\_id, ladder\_id, deepest\_level, per\_level\_scores (jsonb), evidence\_segment\_ids\[\], notes, source (live, post) | Two rows per ladder once post-interview grading has run |
| `topic_grade` | id, interview\_id, topic\_id, level, grade, confidence, disagreement, strengths, gaps, narrative, source | Rolled up from line grades |
| `report` | id, interview\_id, version, status (draft, in\_review, published), summary, band\_fit, model\_json, published\_by, published\_at | Model output is kept verbatim in `model_json` |
| `grade_override` | id, report\_id, topic\_id, from\_grade, to\_grade, reason, reviewer\_id, created\_at | Stored beside, never over, the model grade |
| `idv_check` | id, interview\_id, provider, verdict, reason\_codes\[\], match\_score, id\_frame\_key, selfie\_frame\_key, payload\_hash, reviewer\_decision, reviewer\_id | Frame keys point into the region's ID vault |
| `integrity_flag` | id, interview\_id, kind, start\_ms, end\_ms, confidence, details (jsonb) | Kinds listed in section 11 |
| `recording` | id, interview\_id, bucket, object\_key, duration\_ms, egress\_id, checksum | One per interview; transcript JSON stored next to it |
| `audit_event` | id, occurred\_at, actor\_id, actor\_ip, action, resource\_type, resource\_id, region, decision, details (jsonb), prev\_hash, hash | Append-only, hash-chained |
| `user` | id, oidc\_subject, email, roles\[\], regions\[\], business\_units\[\], clearances\[\], assigned\_requisitions\[\] | Synced from OIDC claims on login; assignments managed in the console |

Relationships: a requisition has many topic sheet versions and many interviews; an interview has one plan, many transcript segments, many turn evaluations, many line and topic grades, one report with many overrides, one or more IDV checks, many integrity flags and one recording. Resume claims and topic names also carry pgvector embeddings for the planner's matching step.

Redis holds only live state: the current interview checkpoint (plan position, ladder level, last six turns) keyed by interview id with a 24-hour TTL, and pub/sub channels for the console's live view. Nothing in Redis is a system of record.

## 14. API surface

Three API groups share one FastAPI service: the internal console API (OIDC bearer token, Cerbos on every call), the candidate API (one-time interview-scoped token, no internal data), and the worker and agent interfaces (service tokens, internal network only). Every external vendor sits behind a provider interface with a mock implementation, so the whole system runs with no credentials.

### Internal console API (`/api/v1`)

| Method and path | Purpose |
| --- | --- |
| `POST /requisitions`, `GET /requisitions`, `GET /requisitions/{id}` | Create and read roles with band, business unit, region and closing script |
| `POST /requisitions/{id}/topic-sheets` (multipart) | Upload CSV, JSON or DOCX; returns the parsed, versioned sheet for confirmation |
| `POST /candidates` (multipart resume) | Create a candidate in a region and parse the resume into claims |
| `POST /interviews` | Schedule: requisition, candidate, time; returns the one-time join link |
| `POST /interviews/{id}/plan`, `GET /interviews/{id}/plan`, `PATCH /interviews/{id}/plan` | Generate, preview, pin or exclude topics before the interview |
| `GET /interviews/{id}` and `GET /interviews/{id}/live` (SSE) | Status and a live view: current topic, ladder level, elapsed time, integrity flags as they arrive |
| `GET /interviews/{id}/transcript`, `GET /interviews/{id}/recording-url` | Transcript segments; a 5-minute pre-signed recording URL (needs `pii` clearance) |
| `GET /interviews/{id}/idv`, `POST /interviews/{id}/idv/decision` | IDV verdict, frames via pre-signed URLs (needs `idv` clearance); confirm or reject |
| `GET /reports/{id}`, `POST /reports/{id}/overrides`, `POST /reports/{id}/publish` | Draft report with grades and evidence; override with reason; publish (blocked until IDV is confirmed) |
| `GET /audit` | Filtered audit events for compliance |
| `GET /me` | The caller's effective roles and attributes, used by the console to show or hide actions |

### Candidate API (`/candidate/v1`)

| Method and path | Purpose |
| --- | --- |
| `POST /join` | Exchange the one-time link token for a LiveKit room token and the session's public details (length, recording notice) |
| `POST /consent` | Record consent to recording and ID capture |
| `POST /events` | Browser visibility and focus events, device changes |
| `GET /status` | Whether the room is open, in progress or closed; nothing else |

### Agent and worker interfaces

- The agent worker reads the plan and candidate summary from the API with a service token, checkpoints to Redis after each turn, and posts transcript segments, turn evaluations and integrity flags back in batches.
- Celery tasks are idempotent and keyed by interview id: `plan.generate`, `resume.parse`, `topic_sheet.parse`, `grading.topic` (fan-out), `grading.synthesise`, `integrity.summarise`, `idv.finalise`, `recording.finalise`, `retention.sweep`. All are invoked through a `WorkflowRunner` interface whose Celery implementation can be replaced by a Temporal implementation without touching callers.

### Provider interfaces

| Interface | Methods | Implementations in the prototype |
| --- | --- | --- |
| `LLMProvider` | `complete`, `stream`, `structured` (JSON schema output) | `anthropic`, `mock` (scripted, deterministic) |
| `STTProvider` | `stream(audio) -> interim and final transcripts` | `deepgram`, `whisper_local`, `mock` |
| `TTSProvider` | `stream(text) -> audio chunks` | `cartesia`, `elevenlabs`, `piper_local`, `mock` |
| `IdvProvider` | `verify(id_frame, selfie_frame) -> verdict` | `persona`, `onfido`, `inhouse_facematch`, `mock` |
| `FaceDetector` | `detect(frame) -> faces` | `mediapipe`, `mock` |
| `ObjectStore` | `put`, `get`, `presign`, per-region bucket resolution | `s3` (MinIO locally) |
| `WorkflowRunner` | `submit`, `fan_out`, `status` | `celery`, in-process (tests) |

## 15. Parallelism and performance

The conversational path is the only thing that must be fast, so everything else runs beside it or after it: three fan-outs, each with a join that produces one artefact.

&#91;embedded content: three fan-outs · before, during and after the interview\]

In the middle band only the Sonnet reply is on the hot path; the four Haiku sidecars run concurrently on the same turn and their results reach the next turn's prompt, except the disclosure guard, which checks each sentence of the reply before it is spoken.

### Performance rules

- A sidecar result that arrives after the next agent turn has started is applied to the turn after; the conversation never waits for a sidecar.
- Prompt caching keeps the conversational prefix (persona, guardrails, plan, resume summary) cached for the whole interview; only the last six turns and the ladder position change.
- The agent worker checkpoints to Redis after every turn (under 5 ms); a replacement worker resumes from the checkpoint.
- Post-interview grading for a 10-topic interview finishes in roughly the time of one Opus call, because topics are graded concurrently and only the synthesis call waits for all of them.
- Capacity: one agent worker pod handles 8 to 10 concurrent interviews; the autoscaler adds pods on rooms per pod, and Celery workers scale on queue depth.

### Celery now, Temporal later

All fan-out and join logic sits behind a `WorkflowRunner` interface with `submit`, `fan_out` and `status`. The Celery implementation uses chords for fan-out and join and stores task state in Postgres so a retry is idempotent. The Temporal implementation will map each pre- and post-interview flow to a workflow and each task to an activity; callers do not change. The live conversation is not a queue task in either design: it is a long-lived agent process with Redis checkpoints, which Temporal would wrap as a single long-running workflow.

## 16. Observability, evaluation and calibration

Every agent decision is traceable from the report back to the prompt, the model output and the transcript span, and reviewer overrides are the ground truth that tells us whether the grader is drifting.

### Tracing and metrics

- OpenTelemetry spans cover each turn end to end: VAD end, STT final, LLM first token, guard decision, TTS first byte, audio out. The latency budget in section 10 is a dashboard with p50 and p95 per stage, per region, per vendor.
- Langfuse (self-hosted, in region) stores every LLM call with its cached prefix hash, the live suffix, the output and the sidecar verdicts, linked to the interview id. Prompt versions are tagged so a grading change can be compared across versions.
- Operational metrics: rooms open, agent workers busy, queue depth per Celery task, vendor error rates, cost per interview by vendor.

### Evaluation before release

- A golden set of 60 synthetic interviews (10 per band, with scripted candidate answers at known levels) runs on every prompt or model change. The planner, the live scorer and the post-interview grader each have pass criteria: grade within one step of the scripted level on at least 90% of topics; zero tier-C disclosures; redirect triggered on 100% of scripted digressions.
- Guardrail red-team prompts (candidate tries to extract rubric, grades or internal names) run as unit tests against the disclosure guard.

### Calibration from reviewer overrides

Each override records the model grade, the human grade and a reason category (too lenient, too strict, missed evidence, transcript error, other). A weekly job reports override rate per band, per topic and per prompt version, and surfaces topics where the model is consistently off by a step. Those cases become new golden-set items. Overrides never retrain anything automatically; they change prompts or rubrics through a reviewed change.

## 17. Deployment on AWS

Each serving region is a self-contained cell: its own EKS cluster, Postgres, Redis, buckets and KMS keys, with LiveKit media servers placed in the same region as the candidate so round-trip time stays low. A thin global layer routes a candidate to the cell their record lives in and hosts the console's shared identity.

### Regional cell

| Component | AWS service | Notes |
| --- | --- | --- |
| Compute | EKS (managed node groups; one pool for API and workers, one CPU-heavy pool for agent workers, one for integrity workers) | Horizontal Pod Autoscaler on rooms-per-worker for the agent pool |
| Media | LiveKit on EKS with host networking for UDP, behind a Network Load Balancer; TURN on 443 for restrictive corporate networks | LiveKit Cloud is a configuration switch for regions where self-hosting is not worth it |
| Database | Amazon RDS for PostgreSQL 16 (Multi-AZ), pgvector enabled | Row-level security policies applied by migration |
| Cache and queue | Amazon ElastiCache for Redis (cluster mode disabled, Multi-AZ) | Celery broker and live checkpoints |
| Object storage | S3: `recordings-<region>`, `idv-vault-<region>`, `uploads-<region>`; SSE-KMS; Object Lock on `audit/` | Lifecycle rules implement retention |
| Keys and secrets | KMS (one CMK per bucket class), Secrets Manager for vendor keys, IRSA for pod identity | No static credentials in pods |
| Networking | Private subnets for everything but the NLB and ALB; VPC endpoints for S3, KMS, Secrets Manager; egress to vendors through a NAT with an allow-list | Vendor allow-list is per region |
| Observability | Managed Prometheus and Grafana, OpenTelemetry collector as a DaemonSet, Langfuse on EKS in the same cell | Logs never leave the region |

Initial regions: `ap-south-1` (Mumbai), `eu-central-1` (Frankfurt), `us-east-1` (Northern Virginia). A fourth cell is a Terraform workspace and a DNS record.

### Global layer

- Route 53 with latency-based routing for the candidate app and a region-pinned path for the join link (the link encodes the region, so a candidate in India never lands in Frankfurt).
- The console is served from every cell; the OIDC provider is the customer's own and is global by nature.
- A small global metadata table (candidate id to region) lives in the home region with read replicas, so a recruiter searching across regions gets a pointer, not data.

### Environments and delivery

- `dev` (docker compose on a laptop, mocks by default), `staging` (one cell, real vendors on sandbox keys, synthetic candidates only), `prod` (three cells).
- GitHub Actions builds images, runs backend tests, frontend type checks and Cerbos policy tests, then deploys with Helm per cell behind a manual approval for `prod`.
- Terraform modules: `cell` (everything in the table above), `global`, `vendor-allowlist`. State in S3 with DynamoDB locking.
- Agent worker rollouts are drain-based: a worker stops taking new rooms and exits only when its current interviews end.

## 18. Prototype scope and repository

The prototype is the whole system running locally with no paid credentials: a recruiter can create a role, upload a topic sheet and a resume, schedule an interview, run it in a browser against a mock-LLM agent in a real LiveKit room, and review, override and publish the report. Setting `LLM_PROVIDER=anthropic` and the speech vendor variables switches the same code to real services.

### What is in the prototype

- Backend: interview engine (planner, ladder, sidecars, grading), FastAPI API with OIDC and Cerbos, Postgres models and migrations, Celery workers with pre- and post-interview fan-out, S3 storage with per-region buckets, hash-chained audit log.
- Voice agent: LiveKit Agents worker with the STT, LLM and TTS adapters, barge-in, ID capture step, egress recording, integrity sampling.
- Internal console: roles, uploads, scheduling, plan preview, live monitor, report review with overrides and publish, IDV confirmation, audit view.
- Candidate room: join, consent, device check, ID capture guidance, live conversation with captions, focus-event reporting, closing screen.
- Policies: Cerbos policies for the five roles with region, business unit and assignment conditions, with tests.
- Local stack: docker compose with Postgres (pgvector), Redis, MinIO, LiveKit, Keycloak (dev realm with one user per role), Cerbos.
- Tests: engine unit tests against the deterministic mock LLM, API tests, policy tests, one scripted end-to-end interview.

### What is deliberately out

Real vendor accounts, production Terraform apply, pyannote diarization (replaced by a lighter heuristic), periodic face re-match, ATS connectors, languages other than English, live coding.

### Repository layout

```
interview-agent/
  backend/                 Python 3.13, uv
    interview_agent/
      core/                bands, grades, topics, plan, state machine, ladder, grading
      prompts/             versioned prompt templates and phrase banks
      providers/           llm, stt, tts, idv, face, storage, workflow (+ mocks)
      api/                 FastAPI routers, auth (OIDC), authz (Cerbos), schemas
      db/                  SQLAlchemy models, RLS, repositories
      workers/             Celery app and tasks
      agent/               LiveKit Agents worker
      integrity/           face sampling, focus events, audio heuristics
    alembic/               migrations
    tests/
  frontend/                pnpm workspace
    console/               Next.js internal console (port 3000)
    candidate/             Next.js candidate room (port 3001)
    packages/ui/           shared components
  policies/cerbos/         policies and tests
  infra/                   terraform, helm, livekit and keycloak dev config
  docs/                    this design as markdown, ADRs
  docker-compose.yml       dev stack
  Makefile                 setup, dev-up, api, agent, worker, test, lint
```

### Running it

1. `make setup` installs Python and Node dependencies.
2. `make dev-up` starts Postgres, Redis, MinIO, LiveKit, Keycloak and Cerbos; `make migrate` applies the schema and seeds a demo requisition, topic sheet and candidate.
3. `make api`, `make worker`, `make agent`, `make console`, `make candidate` in separate terminals (or the compose profile `app`).
4. Sign in to the console at `http://localhost:3000` as `recruiter / password`, open the demo interview and copy the join link; open it in another browser window to run the interview against the mock agent.
5. Set `ANTHROPIC_API_KEY` and `LLM_PROVIDER=anthropic` (and the speech vendor keys) in `.env` to switch to real models; nothing else changes.

## 19. Roadmap, risks and open questions

The prototype proves the engine, the guardrails and the access model; the next three phases add real vendors, production hardening and the extensions that were parked.

### Phases

1. **Prototype (this delivery):** everything in section 18, running locally on mocks, switchable to Anthropic and speech vendors by configuration.
2. **Pilot (one region, sandbox vendors):** real Anthropic, Deepgram and Cartesia keys; Persona or Onfido sandbox; golden-set evaluation; 20 internal mock interviews with employees acting as candidates; latency and grade-calibration report.
3. **Production (three cells):** Terraform apply, Entra or Okta OIDC, retention jobs, compliance sign-off per region, on-call runbooks, Temporal replacing Celery behind the `WorkflowRunner` interface.
4. **Extensions:** Hindi and Hinglish, then other languages; periodic face re-match; ATS adapters (Workday, SuccessFactors, Greenhouse); optional live coding segment; second-reviewer rule for senior bands.

### Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Grades drift from human judgement for some bands or topics | Golden set on every prompt change; override-rate dashboard; low-confidence flag sends reviewers to the recording |
| Candidate extracts internal information through clever phrasing | Disclosure guard on every output sentence plus red-team unit tests; tier-C list maintained by compliance |
| Voice latency degrades on poor candidate networks | TURN on 443, adaptive bitrate, typed-answer fallback, and a pre-interview device and network check |
| ID verification false rejects frustrate genuine candidates | One retry, interview proceeds, human resolves; both IDV providers available so a region can pick the better performer |
| Integrity heuristics produce false positives | Flags are review items with timestamps, never verdicts; thresholds tuned on pilot data; the report template states the limits |
| Vendor outage during an interview | Secondary adapters for STT and TTS, filler phrase for slow LLM, checkpoint and resume for worker crash |
| Regional privacy law changes | Vendor allow-list and retention are per-region configuration, not code |

### Open questions for you

- [ ] Which third-party IDV vendor should be the default for the pilot: Persona or Onfido?
- [ ] Should recruiters be allowed to see draft (unpublished) grades, or only published reports?
- [ ] Is a 5-working-day next-step message acceptable as the default closing script, or should each requisition set its own?
- [ ] Which identity provider will the pilot use, so the dev Keycloak realm can be replaced early?
- [ ] Retention defaults: 90 days for recordings and ID images after requisition close, 24 months for transcripts and reports, 7 years for audit. Confirm or change per region.
