"""Live probe: joins the room as the candidate (no browser) and prints what the agent does.

Needs the full stack running (API, voice agent, LiveKit, Keycloak). Run:
    uv run --env-file ../.env python scripts/live_probe.py
"""

# ruff: noqa
from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx

API = "http://localhost:8000"
KC = "http://localhost:8080/realms/interview/protocol/openid-connect/token"


async def main() -> int:
    from livekit import rtc

    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(
            KC,
            data={
                "grant_type": "password",
                "client_id": "console",
                "username": "recruiter",
                "password": "password",
            },
        )
        r.raise_for_status()
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cands = (await c.get(f"{API}/api/v1/candidates", headers=h)).json()
        reqs = (await c.get(f"{API}/api/v1/requisitions", headers=h)).json()
        cands = cands["items"] if isinstance(cands, dict) else cands
        reqs = reqs["items"] if isinstance(reqs, dict) else reqs
        r = await c.post(
            f"{API}/api/v1/interviews",
            headers=h,
            json={
                "requisition_id": reqs[0]["id"],
                "candidate_id": cands[0]["id"],
                "scheduled_at": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
            },
        )
        r.raise_for_status()
        iv = r.json()
        token = iv["join_url"].rstrip("/").split("/")[-1]
        j = (await c.post(f"{API}/candidate/v1/join", json={"token": token})).json()
        sess = {"Authorization": f"Bearer {j.get('session_token') or token}"}
        await c.post(
            f"{API}/candidate/v1/interviews/{iv['id']}/consent",
            json={"recording": False, "id_capture": False},
            headers=sess,
        )
    print("interview", iv["id"])
    room = rtc.Room()
    got: list[dict] = []

    @room.on("data_received")
    def on_data(pkt: rtc.DataPacket) -> None:
        try:
            m = json.loads(pkt.data.decode())
        except Exception:
            return
        got.append(m)
        print(
            f"[{time.strftime('%X')}] <- {m.get('type')}: {str(m.get('text') or m.get('state') or '')[:110]}"
        )

    @room.on("participant_connected")
    def on_pc(p: rtc.RemoteParticipant) -> None:
        print("participant joined:", p.identity)

    await room.connect(
        j["livekit_url"] if "livekit_url" in j else "ws://localhost:7880", j["livekit_token"]
    )
    print("connected; remote:", [p.identity for p in room.remote_participants.values()])

    async def send(msg: dict) -> None:
        await room.local_participant.publish_data(
            json.dumps(msg).encode(), topic="interview", reliable=True
        )

    await send({"type": "device", "microphone": False})
    await asyncio.sleep(40)
    print("--- sending text")
    await send({"type": "candidate_text", "text": "Hello, I am ready."})
    await asyncio.sleep(25)
    await send(
        {"type": "candidate_text", "text": "I am a backend engineer with nine years of experience."}
    )
    await asyncio.sleep(25)
    print("--- sending request_stop")
    await send({"type": "request_stop"})
    await asyncio.sleep(40)
    await room.disconnect()
    print("agent messages:", [m.get("type") for m in got])
    return 0


sys.exit(asyncio.run(main()))
