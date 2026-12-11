# ruff: noqa
"""Voice probe: joins as the candidate, publishes synthesized speech as the microphone and
prints what the agent hears. Needs the stack running and the local Piper model configured.

    uv run --env-file ../.env python scripts/voice_probe.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import UTC, datetime, timedelta

import httpx
import numpy as np

API = "http://localhost:8000"
KC = "http://localhost:8080/realms/interview/protocol/openid-connect/token"
SENTENCE = "I am a backend engineer with nine years of experience building payment systems."


async def main() -> int:
    from livekit import rtc

    from interview_agent.providers.tts.piper_local import PiperLocalTTS

    pcm = b"".join([c async for c in PiperLocalTTS().synthesize(SENTENCE)])
    samples = np.frombuffer(pcm, dtype="<i2")
    print(f"synthesized {samples.size / 24000:.1f}s of speech")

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
    asked = asyncio.Event()

    @room.on("data_received")
    def on_data(pkt):
        m = json.loads(pkt.data.decode())
        t = m.get("type")
        if t in ("agent_text", "caption", "state", "error", "fallback", "audio_mode"):
            print(
                f"[{time.strftime('%X')}] <- {t}: {str(m.get('text') or m.get('state') or m.get('mode') or '')[:100]}"
            )
        if t == "agent_text" and "To begin" in (m.get("text") or ""):
            asked.set()

    await room.connect(j["livekit_url"], j["livekit_token"])
    source = rtc.AudioSource(24000, 1)
    track = rtc.LocalAudioTrack.create_audio_track("mic", source)
    await room.local_participant.publish_track(
        track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
    )
    print("mic track published; waiting for the interviewer to ask for the intro")

    async def speak(data: np.ndarray) -> None:
        chunk = 240  # 10 ms
        for i in range(0, data.size, chunk):
            part = data[i : i + chunk]
            if part.size < chunk:
                part = np.pad(part, (0, chunk - part.size))
            frame = rtc.AudioFrame(part.tobytes(), 24000, 1, chunk)
            await source.capture_frame(frame)

    async def silence(seconds: float) -> None:
        await speak(np.zeros(int(24000 * seconds), dtype="<i2"))

    try:
        # keep the mic alive with silence until the question is asked
        async def keepalive():
            while not asked.is_set():
                await silence(0.2)

        await asyncio.wait_for(keepalive(), 120)
    except TimeoutError:
        print("never got the intro question")
        return 1
    await silence(3)
    print(f"[{time.strftime('%X')}] --- speaking: {SENTENCE}")
    await speak(samples)
    await silence(4)
    end = time.monotonic() + 45
    while time.monotonic() < end:
        await silence(0.5)
    await room.disconnect()
    return 0


sys.exit(asyncio.run(main()))
