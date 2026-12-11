"""LiveKit Agents worker entrypoint: ``python -m interview_agent.agent.main dev|start``.

One job per room ``interview-<id>``. The worker accepts the job as participant
``agent-<id>``, fetches the :class:`AgentContextOut` from the API with the service token,
builds providers from the registry, loads any Redis checkpoint, constructs the engine and
runs :class:`InterviewSession`. With ``STT_PROVIDER=mock`` or ``TTS_PROVIDER=mock`` the room
runs in text mode over the data channel (no vendor keys needed); otherwise the LiveKit
``AgentSession`` voice pipeline is started.

Everything LiveKit-specific is imported lazily so this module imports without the voice
extra; running it without the extra prints how to install it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
from typing import Any
from uuid import UUID

from interview_agent.agent.api_client import AgentApiClient
from interview_agent.agent.frames import encode_frame
from interview_agent.agent.id_check import (
    CompositeFrameSource,
    DataChannelFrameSource,
    IdCheckStep,
    LiveKitFrameGrabber,
    VideoTrackFrameSource,
)
from interview_agent.agent.pipeline import TurnRunner
from interview_agent.agent.recording import RecordingController
from interview_agent.agent.redis_checkpoint import (
    CheckpointStore,
    MemoryCheckpointStore,
    RedisCheckpointStore,
)
from interview_agent.agent.session import InterviewSession, SessionTimings, Speaker, TextSpeaker
from interview_agent.agent.text_mode import (
    LiveKitDataPublisher,
    SessionClock,
    TextModeChannel,
    agent_identity,
    bind_livekit_room,
    candidate_identity,
    interview_id_from_room,
)
from interview_agent.api.schemas import AgentContextOut
from interview_agent.config import Settings, get_settings
from interview_agent.core.models import Checkpoint, IntegrityFlag, InterviewState
from interview_agent.core.modes import InterviewMode, agent_flow, effective_interview_mode
from interview_agent.integrity.audio_anomaly import AudioAnomalyMonitor
from interview_agent.integrity.collector import IntegrityCollector
from interview_agent.integrity.face_monitor import FaceMonitor
from interview_agent.providers import registry

log = logging.getLogger(__name__)

AUDIO_MONITOR_SAMPLE_RATE = 16_000


def is_text_mode(settings: Settings) -> bool:
    return settings.stt_provider == "mock" or settings.tts_provider == "mock"


def build_engine(
    context: AgentContextOut, *, checkpoint: Checkpoint | None, settings: Settings
) -> Any:
    from interview_agent.core.engine import InterviewEngine

    return InterviewEngine(
        context.plan,
        context.band,
        registry.build_llm(settings),
        candidate_first_name=context.candidate_first_name,
        closing_script=context.closing_script,
        language=context.language,
        settings=settings,
        checkpoint=checkpoint,
    )


async def build_checkpoint_store(settings: Settings) -> CheckpointStore:
    try:
        store = RedisCheckpointStore(settings.redis_url)
        await store.load(UUID(int=0))  # connectivity probe
        return store
    except Exception as exc:
        log.warning("redis unavailable (%s); checkpoints kept in memory only", type(exc).__name__)
        return MemoryCheckpointStore()


class _CandidateMedia:
    """Subscribes to the candidate's camera and microphone tracks for the integrity monitors."""

    def __init__(
        self,
        room: Any,
        *,
        candidate: str,
        grabber: LiveKitFrameGrabber,
        audio_monitor: AudioAnomalyMonitor,
        collector: IntegrityCollector,
        clock: SessionClock,
    ) -> None:
        self._room = room
        self._candidate = candidate
        self._grabber = grabber
        self._audio_monitor = audio_monitor
        self._collector = collector
        self._clock = clock
        self._audio_task: asyncio.Task[None] | None = None

    def bind(self) -> None:
        from livekit import rtc

        def on_track(track: Any, publication: Any, participant: Any) -> None:
            if getattr(participant, "identity", None) != self._candidate:
                return
            if track.kind == rtc.TrackKind.KIND_VIDEO:
                self._grabber.start(track)
            elif track.kind == rtc.TrackKind.KIND_AUDIO and self._audio_task is None:
                self._audio_task = asyncio.create_task(
                    self._read_audio(track), name="audio-monitor"
                )

        self._room.on("track_subscribed", on_track)
        participant = self._room.remote_participants.get(self._candidate)
        if participant is not None:
            for publication in participant.track_publications.values():
                if publication.track is not None:
                    on_track(publication.track, publication, participant)

    async def _read_audio(self, track: Any) -> None:
        from livekit import rtc

        stream = rtc.AudioStream(track, sample_rate=AUDIO_MONITOR_SAMPLE_RATE, num_channels=1)
        try:
            async for event in stream:
                frame = event.frame
                flags = self._audio_monitor.feed(bytes(frame.data), self._clock.now_ms())
                for flag in flags:
                    await self._collector.submit(flag)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("audio monitor stopped: %s", type(exc).__name__)
        finally:
            with contextlib.suppress(Exception):
                await stream.aclose()

    async def stop(self) -> None:
        if self._audio_task is not None:
            self._audio_task.cancel()
            with contextlib.suppress(BaseException):
                await self._audio_task
        await self._grabber.stop()


def restore_system_trust_store() -> None:
    """Undo livekit-agents' ``SSL_CERT_FILE=<certifi bundle>`` override.

    The worker sets it when it finds no trust store; behind a TLS-inspecting corporate proxy the
    certifi bundle lacks the proxy's root CA, so every Anthropic call fails with
    ``CERTIFICATE_VERIFY_FAILED`` (surfacing as ``APIConnectionError``) and the interviewer
    never answers. An ``SSL_CERT_FILE`` the operator set themselves is left alone.
    """
    try:
        import certifi
    except ImportError:  # pragma: no cover
        return
    if os.environ.get("SSL_CERT_FILE") == certifi.where():
        os.environ.pop("SSL_CERT_FILE", None)


async def resolve_interview_mode(api: AgentApiClient, settings: Settings) -> InterviewMode:
    """The interview's own mode from the API; the deployment default if the call fails."""
    try:
        resolved = await api.fetch_mode()
    except Exception as exc:
        log.warning(
            "could not fetch the interview mode (%s); using the default %s",
            type(exc).__name__,
            settings.interview_mode,
        )
        return effective_interview_mode(None, settings.interview_mode)
    return effective_interview_mode(resolved.interview_mode, settings.interview_mode)


async def run_interview(ctx: Any, *, settings: Settings | None = None) -> InterviewState:
    restore_system_trust_store()
    settings = settings or get_settings()
    interview_id = interview_id_from_room(ctx.room.name)
    candidate = candidate_identity(interview_id)
    log.info("agent job for interview %s (text_mode=%s)", interview_id, is_text_mode(settings))

    api = AgentApiClient(
        base_url=settings.api_base_url,
        service_token=settings.service_token,
        interview_id=interview_id,
    )
    api.start()
    voice: Any = None
    media: _CandidateMedia | None = None
    face_monitor: FaceMonitor | None = None
    checkpoints: CheckpointStore | None = None
    try:
        # Join the room first: LiveKit gives up on a job that has not connected within ~10 s,
        # and /context can take a minute when it has to generate the interview plan.
        await ctx.connect()

        clock = SessionClock()
        channel = TextModeChannel(
            LiveKitDataPublisher(ctx.room, destination_identity=candidate), clock
        )
        bind_livekit_room(ctx.room, channel, candidate=candidate)

        mode = await resolve_interview_mode(api, settings)
        flow = agent_flow(mode, text_mode=is_text_mode(settings))
        qa_mode = flow not in ("plan", "copilot")
        log.info("interview %s runs the %s flow (%s)", interview_id, mode, flow)
        if flow == "copilot":
            # A human interviewer runs this one from the console; there is nothing for the
            # voice agent to do in the room, so leave it without touching the interview state.
            log.info(
                "interview %s is a copilot interview; the agent does not take part", interview_id
            )
            return InterviewState.SCHEDULED
        if flow == "question_bank_text":
            from interview_agent.agent.qa_live import run_question_bank_interview

            await run_question_bank_interview(
                interview_id=interview_id,
                channel=channel,
                api=api,
                clock=clock,
                llm=registry.build_llm(settings),
            )
            await api.flush()
            return InterviewState.ENDED

        context: Any
        checkpoints = await build_checkpoint_store(settings)
        checkpoint: Checkpoint | None = None
        engine: Any
        if qa_mode:
            # Voice: the question-bank interview as an engine behind the voice pipeline.
            from interview_agent.agent.qa_engine import LiveContext, QABankEngine

            qa_context = await api.fetch_qa_context()
            context = LiveContext.from_qa(qa_context)
            engine = QABankEngine(
                interview_id=interview_id,
                context=qa_context,
                api=api,
                llm=registry.build_llm(settings),
                clock=clock,
            )
        else:
            context = await api.fetch_context()
            try:
                checkpoint = await checkpoints.load(interview_id)
            except Exception as exc:
                log.warning("checkpoint load failed: %s", type(exc).__name__)
            engine = build_engine(context, checkpoint=checkpoint, settings=settings)
        runner = TurnRunner(
            interview_id=interview_id,
            engine=engine,
            api=api,
            checkpoints=checkpoints,
            channel=channel,
            clock=clock,
            language=context.language,
        )

        speaker: Speaker
        if is_text_mode(settings):
            speaker = TextSpeaker()
        else:
            from interview_agent.agent.pipeline import build_voice_pipeline

            voice = build_voice_pipeline(
                runner=runner,
                channel=channel,
                clock=clock,
                stt_provider=registry.build_stt(settings),
                tts_provider=registry.build_tts(settings),
                language=context.language,
                vad=getattr(getattr(ctx, "proc", None), "userdata", {}).get("vad"),
            )
            speaker = voice

        region = context.region.value
        grabber = LiveKitFrameGrabber()
        frames = CompositeFrameSource(
            [VideoTrackFrameSource(grabber.latest), DataChannelFrameSource(channel)]
        )
        id_check = IdCheckStep(
            interview_id=interview_id,
            region=region,
            idv=registry.build_idv(settings),
            store=registry.build_object_store(settings),
            vault_bucket=settings.idv_vault_bucket(region),
            api=api,
            channel=channel,
            frames=frames,
            speak=speaker.speak,
            attempts_done=context.idv_attempts,
        )
        recording = RecordingController(
            interview_id=interview_id,
            room_name=ctx.room.name,
            region=region,
            settings=settings,
            api=api,
            clock=clock,
        )

        async def publish_flag(flag: IntegrityFlag) -> None:
            api.enqueue_flag(flag)

        collector = IntegrityCollector(publish=publish_flag)

        async def grab_encoded() -> bytes | None:
            rgb = await grabber.latest()
            if rgb is None:
                return None
            encoded = await asyncio.to_thread(encode_frame, rgb)
            return encoded.data

        face_monitor = FaceMonitor(
            interview_id=interview_id,
            detector=registry.build_face_detector(settings),
            grab_frame=grab_encoded,
            sink=collector.submit,
            clock_ms=clock.now_ms,
        )
        audio_monitor = AudioAnomalyMonitor(
            interview_id=interview_id, sample_rate=AUDIO_MONITOR_SAMPLE_RATE
        )
        media = _CandidateMedia(
            ctx.room,
            candidate=candidate,
            grabber=grabber,
            audio_monitor=audio_monitor,
            collector=collector,
            clock=clock,
        )

        async def on_candidate_joined() -> None:
            assert media is not None and face_monitor is not None
            media.bind()
            if voice is not None:
                await voice.start(ctx.room)
            face_monitor.start()

        session = InterviewSession(
            interview_id=interview_id,
            context=context,
            engine=engine,
            runner=runner,
            api=api,
            channel=channel,
            checkpoints=checkpoints,
            speaker=speaker,
            # The question-bank flow is greeting -> intro -> questions; it has no ID step.
            id_check=None if qa_mode else id_check,
            recording=recording,
            resumed_from=checkpoint,
            on_candidate_joined=on_candidate_joined,
            voice_mode=voice is not None,
            # The question-bank interview is patient: it nudges at 60 s and allows long answers.
            timings=SessionTimings(max_silence_s=900.0) if qa_mode else None,
        )
        return await session.run()
    finally:
        if face_monitor is not None:
            await face_monitor.stop()
        if media is not None:
            await media.stop()
        if voice is not None:
            await voice.aclose()
        await api.aclose()
        aclose = getattr(checkpoints, "aclose", None)
        if aclose is not None:
            with contextlib.suppress(Exception):
                await aclose()


async def entrypoint(ctx: Any) -> None:
    state = await run_interview(ctx)
    log.info("interview room %s finished in state %s", ctx.room.name, state.value)
    with contextlib.suppress(Exception):
        ctx.shutdown(reason="interview ended")


async def request_fnc(req: Any) -> None:
    try:
        interview_id = interview_id_from_room(req.room.name)
    except ValueError:
        log.info("rejecting job for non-interview room %s", req.room.name)
        await req.reject()
        return
    await req.accept(identity=agent_identity(interview_id), name="Interviewer")


def prewarm(proc: Any) -> None:
    """Load the voice-activity model once per job process.

    livekit plugins may only be imported on the main thread; ``main()`` imports silero there
    (on Windows jobs run on threads of that process, so the import is already done)."""
    from livekit.plugins import silero

    proc.userdata["vad"] = silero.VAD.load(min_silence_duration=0.4, activation_threshold=0.5)


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level.upper())
    try:
        from livekit.agents import WorkerOptions, cli
    except ImportError:
        print(
            "livekit-agents is not installed. Install the voice extra first:\n"
            "    uv sync --extra voice\n"
            "then run: python -m interview_agent.agent.main dev",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    if settings.stt_provider != "mock" and settings.tts_provider != "mock":
        # register the plugin here, on the main thread; job threads cannot
        import livekit.plugins.silero  # noqa: F401
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            request_fnc=request_fnc,
            prewarm_fnc=prewarm,
            ws_url=settings.livekit_url,
            api_key=settings.livekit_api_key,
            api_secret=settings.livekit_api_secret,
        )
    )


if __name__ == "__main__":
    main()
