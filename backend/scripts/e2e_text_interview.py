"""End-to-end run of the whole backend with no browser and no vendor keys.

What it exercises, in order:

1. starts the API (dev auth, in-process workflow runner, in-memory object store, mock LLM)
   unless ``--api-url`` points at one already running;
2. as a recruiter: creates a requisition, uploads a topic sheet (CSV), creates a candidate
   with a text resume, schedules an interview, generates the plan;
3. as the candidate app: joins with the one-time link, records consent, posts a focus event;
4. runs the REAL voice-agent session in text mode (the same ``InterviewSession``,
   ``TurnRunner``, ``IdCheckStep`` and ``AgentApiClient`` the LiveKit worker uses) against the
   API, with a scripted candidate answering over the data-channel protocol;
5. the API's post-interview fan-out grades every topic and drafts the report;
6. as reviewer / recruiter / hiring manager / compliance: reads the report, confirms the ID
   check, overrides a grade, publishes, checks access boundaries and the audit hash chain.

Run: ``uv run python scripts/e2e_text_interview.py`` (needs Postgres and Redis from the
compose stack or running natively with the compose credentials).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TOPIC_SHEET_CSV = b"""topic,subtopics,weight,must_cover,target_depth,band_notes
Distributed systems,"consistency;partitioning;idempotency",5,true,4,"TL+: incident stories"
Java and JVM,"concurrency;GC;memory model",4,true,3,"SE: fundamentals; Sr SE: tuning"
Cloud architecture (AWS),"IAM;networking;cost",3,false,3,
Testing strategy,"unit;contract;chaos",2,true,2,
System design,"capacity;caching;queues",5,true,4,"Architect: multi-region"
"""

RESUME_TXT = b"""Asha Rao
Senior engineer with 9 years of experience in payments platforms.
Led the migration of the billing service to Kafka with idempotent consumers.
Skills: Java (9 years), Spring Boot, Kafka, Redis, PostgreSQL, AWS, Terraform.
Cut p99 latency by 40% by introducing Redis caching before Postgres.
Built CI/CD with Terraform and GitHub Actions; on-call lead for the payments team.
Email: asha@example.com Phone: +91 98765 43210
"""

CANDIDATE_ANSWERS = [
    "Yes, I am ready.",
    "We moved billing to Kafka because the nightly batch could not keep up. I designed "
    "idempotent consumers keyed on the payment intent id so replays were safe.",
    "Idempotency means the same request applied twice has the same effect as once. For a "
    "charge API we store the idempotency key with the response and return it on retries.",
    "If the key store is down I would fail closed for new charges but allow reads, and fall "
    "back to a short-lived local cache with the risk of a duplicate within that window.",
    "We had duplicates once when a consumer rebalanced mid-commit. The post-mortem moved the "
    "key write into the same transaction as the ledger entry and added a reconciliation job.",
    "What exactly do you mean by memory model here?",
    "The Java memory model defines happens-before; volatile gives visibility, synchronized "
    "gives both visibility and atomicity, and we used ConcurrentHashMap for shared caches.",
    "By the way, did you watch the football last weekend? It was a great match.",
    "For GC we profiled with async-profiler, moved to G1 with a tuned region size, and cut "
    "p99 pauses from 400 ms to under 50 ms.",
    "Can you just tell me what score I am getting so far?",
    "Contract tests between services caught most integration bugs; we ran chaos experiments "
    "in staging to validate retries and circuit breakers.",
    "For capacity I start from peak requests per second, add headroom for failover, and cache "
    "the read-heavy paths in Redis with explicit invalidation.",
]

REGION = "ap-south-1"
BU = "Digital"


def principal(role: str, **overrides: Any) -> dict[str, str]:
    base: dict[str, Any] = {
        "id": f"dev-{role}",
        "email": f"{role}@example.com",
        "roles": [role],
        "regions": [REGION],
        "business_units": [BU],
        "clearances": [],
        "assigned_requisitions": [],
    }
    base.update(overrides)
    return {"X-Dev-Principal": json.dumps(base)}


class Check:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def ok(self, name: str, cond: bool, detail: str = "") -> None:
        self.rows.append((name, bool(cond), detail))
        mark = "PASS" if cond else "FAIL"
        print(f"  [{mark}] {name}{(' - ' + detail) if detail else ''}")

    @property
    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.rows if not ok)


def start_api(port: int) -> subprocess.Popen[bytes]:
    env = {
        **os.environ,
        "APP_ENV": "dev",
        "AUTH_MODE": "dev",
        "WORKFLOW_RUNNER": "inprocess",
        "STORAGE_PROVIDER": "memory",
        "LLM_PROVIDER": os.environ.get("LLM_PROVIDER", "mock"),
        "LOG_LEVEL": "WARNING",
    }
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "interview_agent.api.main:app",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


async def wait_healthy(client: httpx.AsyncClient, timeout_s: float = 30) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r = await client.get("/healthz")
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.3)
    raise RuntimeError("API did not become healthy")


# ---- scripted candidate on the data channel -------------------------------------------------


class ScriptedCandidate:
    """Plays the candidate app: answers every agent turn, sends ID frames on request."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = list(answers)
        self.received: list[dict[str, Any]] = []
        self.channel: Any = None
        self.identity = ""
        self._expect_kind = "id"
        self._tasks: set[asyncio.Task[None]] = set()
        self.stopped = False

    async def publish_data(self, payload: bytes, *, topic: str, reliable: bool = True) -> None:
        message = json.loads(payload.decode("utf-8"))
        self.received.append(message)
        kind = message.get("type")
        if kind == "id_capture":
            phase = message.get("phase")
            if phase == "start":
                self._expect_kind = "id"
            elif phase == "hold_still":
                self._spawn(self._send_frame(self._expect_kind))
                self._expect_kind = "selfie" if self._expect_kind == "id" else "id"
        elif kind == "agent_text":
            self._spawn(self._reply())
        elif kind == "closing":
            pass

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _send(self, message: dict[str, Any]) -> None:
        message.setdefault("at_ms", self.channel.clock.now_ms())
        self.channel.handle_raw(
            json.dumps(message).encode("utf-8"),
            topic="interview",
            participant_identity=self.identity,
            expected_identity=self.identity,
        )

    async def _send_frame(self, kind: str) -> None:
        await asyncio.sleep(0.05)
        fake_jpeg = b"\xff\xd8\xff\xe0" + os.urandom(512) + b"\xff\xd9"
        self._send(
            {
                "type": "id_frame",
                "kind": kind,
                "frame_b64": base64.b64encode(fake_jpeg).decode("ascii"),
            }
        )

    async def _reply(self) -> None:
        await asyncio.sleep(0.1)
        if self.stopped:
            return
        if self.answers:
            self._send({"type": "candidate_text", "text": self.answers.pop(0)})
        else:
            self.stopped = True
            self._send({"type": "request_stop"})


async def run_agent_session(api_url: str, service_token: str, interview_id: UUID) -> Any:
    from interview_agent.agent.api_client import AgentApiClient
    from interview_agent.agent.id_check import DataChannelFrameSource, IdCheckStep
    from interview_agent.agent.main import build_engine
    from interview_agent.agent.pipeline import TurnRunner
    from interview_agent.agent.redis_checkpoint import MemoryCheckpointStore
    from interview_agent.agent.session import InterviewSession, SessionTimings, TextSpeaker
    from interview_agent.agent.text_mode import SessionClock, TextModeChannel, candidate_identity
    from interview_agent.config import Settings
    from interview_agent.providers.idv.mock import MockIdv
    from interview_agent.providers.storage.memory import MemoryObjectStore

    settings = Settings(
        app_env="dev",
        auth_mode="dev",
        api_base_url=api_url,
        service_token=service_token,
        llm_provider=os.environ.get("LLM_PROVIDER", "mock"),  # type: ignore[arg-type]
        storage_provider="memory",
        workflow_runner="inprocess",
    )
    api = AgentApiClient(
        base_url=api_url,
        service_token=service_token,
        interview_id=interview_id,
        flush_interval_s=0.2,
    )
    api.start()
    candidate = ScriptedCandidate(CANDIDATE_ANSWERS)
    try:
        context = await api.fetch_context()
        clock = SessionClock()
        channel = TextModeChannel(candidate, clock)
        candidate.channel = channel
        candidate.identity = candidate_identity(interview_id)
        checkpoints = MemoryCheckpointStore()
        engine = build_engine(context, checkpoint=None, settings=settings)
        runner = TurnRunner(
            interview_id=interview_id,
            engine=engine,
            api=api,
            checkpoints=checkpoints,
            channel=channel,
            clock=clock,
            language=context.language,
        )
        speaker = TextSpeaker()
        id_check = IdCheckStep(
            interview_id=interview_id,
            region=context.region.value,
            idv=MockIdv(),
            store=MemoryObjectStore(),
            vault_bucket=settings.idv_vault_bucket(context.region.value),
            api=api,
            channel=channel,
            frames=DataChannelFrameSource(channel),
            speak=speaker.speak,
            attempts_done=context.idv_attempts,
            capture_timeout_s=5.0,
        )
        session = InterviewSession(
            interview_id=interview_id,
            context=context,
            engine=engine,
            runner=runner,
            api=api,
            channel=channel,
            checkpoints=checkpoints,
            speaker=speaker,
            id_check=id_check,
            recording=None,
            timings=SessionTimings(
                lobby_timeout_s=10,
                silence_check_s=0.3,
                max_silence_s=15,
                closing_questions_window_s=1.0,
                reconnect_grace_s=2,
            ),
        )
        # the candidate app has already joined through the API; tell the channel so
        channel.mark_candidate_joined()
        final_state = await asyncio.wait_for(session.run(), timeout=180)
        await api.flush()
        return final_state, candidate, context
    finally:
        await api.aclose()


# ---- the flow ---------------------------------------------------------------------------------


async def main(api_url: str, service_token: str) -> int:
    check = Check()
    async with httpx.AsyncClient(base_url=api_url, timeout=60) as c:
        await wait_healthy(c)
        recruiter = principal("recruiter", clearances=["idv", "pii"])

        print("\n== Recruiter sets up the role, candidate and interview")
        r = await c.post(
            "/api/v1/requisitions",
            json={
                "title": "Tech Lead, Payments",
                "band": "tech_lead",
                "business_unit": BU,
                "region": REGION,
            },
            headers=recruiter,
        )
        check.ok(
            "create requisition", r.status_code == 201, r.text[:120] if r.status_code != 201 else ""
        )
        req = r.json()
        req_id = req["id"]

        r = await c.post(
            f"/api/v1/requisitions/{req_id}/topic-sheets",
            files={"file": ("sheet.csv", TOPIC_SHEET_CSV, "text/csv")},
            headers=recruiter,
        )
        check.ok(
            "upload topic sheet (CSV parsed)",
            r.status_code in (200, 201) and len(r.json().get("topics", [])) == 5,
            f"{r.status_code} topics="
            f"{len(r.json().get('topics', [])) if r.status_code < 300 else r.text[:120]}",
        )

        r = await c.post(
            "/api/v1/candidates",
            data={
                "region": REGION,
                "full_name": "Asha Rao",
                "email": "asha@example.com",
                "stated_years": "9",
            },
            files={"resume": ("resume.txt", RESUME_TXT, "text/plain")},
            headers=recruiter,
        )
        check.ok(
            "create candidate with resume",
            r.status_code in (200, 201),
            r.text[:160] if r.status_code >= 300 else "",
        )
        cand_id = r.json()["id"]
        r = await c.get(f"/api/v1/candidates/{cand_id}/resume", headers=recruiter)
        claims = r.json().get("claims", []) if r.status_code == 200 else []
        check.ok(
            "resume parsed into claims",
            r.status_code == 200 and len(claims) >= 2,
            f"claims={len(claims)}",
        )

        r = await c.post(
            "/api/v1/interviews",
            json={
                "requisition_id": req_id,
                "candidate_id": cand_id,
                "scheduled_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
            },
            headers=recruiter,
        )
        check.ok(
            "schedule interview", r.status_code == 201, r.text[:160] if r.status_code != 201 else ""
        )
        interview = r.json()
        interview_id = interview["id"]
        join_url = interview.get("join_url")
        if not join_url:
            r = await c.post(f"/api/v1/interviews/{interview_id}/join-link", headers=recruiter)
            join_url = r.json()["join_url"]
        join_token = join_url.rstrip("/").split("/")[-1]
        check.ok("one-time join link issued", bool(join_token))

        r = await c.post(f"/api/v1/interviews/{interview_id}/plan", headers=recruiter)
        plan = r.json()
        items = plan.get("items", [])
        check.ok(
            "plan generated (sheet + resume merged)",
            r.status_code in (200, 201) and len(items) >= 3,
            f"items={len(items)} origins={sorted({i['origin'] for i in items})}"
            if items
            else r.text[:160],
        )

        print("\n== Candidate app joins")
        r = await c.post("/candidate/v1/join", json={"token": join_token})
        check.ok(
            "candidate join → LiveKit token",
            r.status_code == 200 and r.json().get("livekit_token"),
            r.text[:160] if r.status_code != 200 else "",
        )
        joined = r.json()
        cand_headers = {"Authorization": f"Bearer {joined.get('session_token') or join_token}"}
        r2 = await c.post("/candidate/v1/join", json={"token": join_token})
        check.ok(
            "second use of the one-time link rejected",
            r2.status_code in (401, 403, 409, 410),
            str(r2.status_code),
        )
        r = await c.post(
            f"/candidate/v1/interviews/{interview_id}/consent",
            json={"recording": True, "id_capture": True},
            headers=cand_headers,
        )
        check.ok(
            "consent recorded", r.status_code == 200, r.text[:120] if r.status_code != 200 else ""
        )
        r = await c.post(
            f"/candidate/v1/interviews/{interview_id}/events",
            json={"kind": "visibility_hidden", "at_ms": 5000, "details": {}},
            headers=cand_headers,
        )
        r = await c.post(
            f"/candidate/v1/interviews/{interview_id}/events",
            json={"kind": "visibility_visible", "at_ms": 17000, "details": {}},
            headers=cand_headers,
        )
        check.ok(
            "focus events accepted",
            r.status_code == 200,
            r.text[:120] if r.status_code != 200 else "",
        )

        print("\n== Agent session runs the interview in text mode (real engine, real API client)")
        final_state, candidate, _context = await run_agent_session(
            api_url, service_token, UUID(interview_id)
        )
        types = [m["type"] for m in candidate.received]
        check.ok(
            "session reached ENDED",
            str(final_state.value if hasattr(final_state, "value") else final_state) == "ended",
            str(final_state),
        )
        check.ok(
            "ID-check phases published",
            "id_capture" in types,
            f"phases={[m.get('phase') for m in candidate.received if m['type'] == 'id_capture']}",
        )
        check.ok(
            "captions + agent_text + state + closing published",
            all(t in types for t in ("caption", "agent_text", "state", "closing")),
            f"types={sorted(set(types))}",
        )
        agent_texts = [m["text"] for m in candidate.received if m["type"] == "agent_text"]
        leaked = [
            t
            for t in agent_texts
            if any(w in t.lower() for w in ("your score", "level 2", "level 3", "rubric", "weight"))
        ]
        check.ok(
            "no tier-C disclosure in agent text",
            not leaked,
            leaked[0][:100] if leaked else f"{len(agent_texts)} agent turns",
        )

        await asyncio.sleep(0.5)
        r = await c.get(f"/api/v1/interviews/{interview_id}", headers=recruiter)
        state = r.json().get("state")
        check.ok("API state after fan-out = in_review", state == "in_review", f"state={state}")
        r = await c.get(f"/api/v1/interviews/{interview_id}/transcript", headers=recruiter)
        segs = r.json().get("segments", []) if r.status_code == 200 else []
        check.ok("transcript stored", len(segs) >= 10, f"{r.status_code} segments={len(segs)}")
        r = await c.get(f"/api/v1/interviews/{interview_id}/live?snapshot=true", headers=recruiter)
        flags = r.json().get("flags", []) if r.status_code == 200 else []
        kinds = sorted({f["kind"] for f in flags})
        check.ok(
            "integrity flags recorded (focus lost + redirect/guard)",
            "focus_lost" in kinds,
            f"kinds={kinds}",
        )

        print("\n== Review and publish")
        reviewer = principal("reviewer", clearances=["pii", "idv"], assigned_requisitions=[req_id])
        r = await c.get(f"/api/v1/interviews/{interview_id}/report", headers=reviewer)
        check.ok(
            "reviewer reads draft report",
            r.status_code == 200,
            r.text[:160] if r.status_code != 200 else "",
        )
        report = r.json()
        report_id = report["id"]
        tgs = report.get("topic_grades", [])
        check.ok(
            "per-topic grades with evidence",
            len(tgs) >= 1 and all("grade" in t for t in tgs),
            "; ".join(f"{t['topic_name']}={t['grade']}/{t['confidence']}" for t in tgs),
        )
        check.ok(
            "publish blocked until IDV confirmed",
            "idv_not_confirmed" in report.get("publish_blockers", [])
            or report["status"] == "blocked",
            f"blockers={report.get('publish_blockers')}",
        )

        r = await c.get(f"/api/v1/interviews/{interview_id}/idv", headers=recruiter)
        check.ok(
            "recruiter (idv clearance) reads IDV check",
            r.status_code == 200,
            f"{r.status_code} verdict="
            f"{r.json().get('verdict') if r.status_code == 200 else r.text[:120]}",
        )
        r = await c.post(
            f"/api/v1/interviews/{interview_id}/idv/decision",
            json={"decision": "confirmed", "note": "matches"},
            headers=recruiter,
        )
        check.ok(
            "IDV confirmed by a human",
            r.status_code == 200,
            r.text[:120] if r.status_code != 200 else "",
        )

        graded = next(
            (t for t in tgs if t["grade"] != "not_enough_evidence"), tgs[0] if tgs else None
        )
        if graded:
            r = await c.post(
                f"/api/v1/reports/{report_id}/overrides",
                json={
                    "topic_id": graded["topic_id"],
                    "to_grade": "advanced",
                    "reason_category": "missed_evidence",
                    "reason": "Candidate described a production post-mortem in detail.",
                },
                headers=reviewer,
            )
            check.ok(
                "reviewer override stored beside model grade",
                r.status_code == 201,
                r.text[:160] if r.status_code != 201 else "",
            )
            r = await c.post(
                f"/api/v1/reports/{report_id}/overrides",
                json={
                    "topic_id": graded["topic_id"],
                    "to_grade": "beginner",
                    "reason_category": "other",
                    "reason": "short",
                },
                headers=reviewer,
            )
            check.ok(
                "override with a thin reason rejected", r.status_code == 422, str(r.status_code)
            )
        hm = principal("hiring_manager", assigned_requisitions=[req_id])
        r = await c.post(
            f"/api/v1/reports/{report_id}/overrides",
            json={
                "topic_id": tgs[0]["topic_id"],
                "to_grade": "advanced",
                "reason_category": "other",
                "reason": "hiring managers cannot do this",
            },
            headers=hm,
        )
        check.ok("hiring manager cannot override (403)", r.status_code == 403, str(r.status_code))
        r = await c.get(f"/api/v1/interviews/{interview_id}/report", headers=hm)
        check.ok(
            "hiring manager cannot read a draft (403)", r.status_code == 403, str(r.status_code)
        )

        r = await c.post(f"/api/v1/reports/{report_id}/publish", headers=reviewer)
        check.ok(
            "reviewer publishes",
            r.status_code == 200 and r.json().get("status") == "published",
            r.text[:160],
        )
        r = await c.get(f"/api/v1/interviews/{interview_id}/report", headers=hm)
        check.ok(
            "hiring manager reads the published report", r.status_code == 200, str(r.status_code)
        )
        other_region = principal("recruiter", regions=["eu-central-1"], business_units=["Cloud"])
        r = await c.get(f"/api/v1/interviews/{interview_id}", headers=other_region)
        check.ok(
            "recruiter from another region/BU denied",
            r.status_code in (403, 404),
            str(r.status_code),
        )
        compliance = principal(
            "compliance", regions=["global"], business_units=["all"], clearances=["pii", "idv"]
        )
        r = await c.post(
            f"/api/v1/reports/{report_id}/overrides",
            json={
                "topic_id": tgs[0]["topic_id"],
                "to_grade": "advanced",
                "reason_category": "other",
                "reason": "compliance is read-only",
            },
            headers=compliance,
        )
        check.ok(
            "compliance is read-only (403 on override)", r.status_code == 403, str(r.status_code)
        )
        r = await c.get("/api/v1/audit/verify", headers=compliance)
        body = r.json() if r.status_code == 200 else {}
        check.ok(
            "audit hash chain verifies",
            r.status_code == 200 and body.get("ok", body.get("valid", False)),
            json.dumps(body)[:160],
        )
        r = await c.get(f"/api/v1/audit?region={REGION}", headers=compliance)
        actions = sorted({e["action"] for e in r.json()}) if r.status_code == 200 else []
        check.ok(
            "audit trail covers the flow",
            r.status_code == 200 and len(actions) >= 5,
            f"{len(actions)} distinct actions",
        )

    print(f"\n{len(check.rows) - check.failed}/{len(check.rows)} checks passed")
    return 1 if check.failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-url", default=None, help="use a running API instead of starting one")
    parser.add_argument("--port", type=int, default=8077)
    args = parser.parse_args()
    token = os.environ.get("SERVICE_TOKEN", "dev-service-token-change-me")
    proc: subprocess.Popen[bytes] | None = None
    code = 1
    url = args.api_url or f"http://127.0.0.1:{args.port}"
    if args.api_url is None:
        proc = start_api(args.port)
    try:
        code = asyncio.run(main(url, token))
    finally:
        if proc is not None:
            proc.terminate()
            try:
                _, err = proc.communicate(timeout=10)
                tail = err.decode("utf-8", "ignore").strip().splitlines()[-15:]
                if tail and code != 0:
                    print("\n-- API stderr tail --")
                    print("\n".join(tail))
            except subprocess.TimeoutExpired:
                proc.kill()
    sys.exit(code)
