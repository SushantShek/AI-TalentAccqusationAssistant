"""Real-time voice loop (design doc section 10).

Two layers again:

* :class:`TurnRunner` is pure Python and shared by text mode and voice mode. It feeds a
  final candidate segment to the engine's ``stream_candidate_turn``, yields guarded
  sentences as they arrive, speaks a filler once per turn when the first sentence takes
  longer than 2.5 s, and after the turn posts the :class:`AgentTurn` evaluations, flags
  and segments to the API in a batch and checkpoints the engine state to Redis.
* The LiveKit bridge (only defined when ``livekit.agents`` is installed) adapts our
  provider ABCs to LiveKit's ``stt.STT`` / ``tts.TTS`` (:class:`ProviderSTTAdapter`,
  :class:`ProviderTTSAdapter`) so vendor selection stays in our registry, and implements
  :class:`EngineLLM`, an ``llm.LLM`` whose stream is the engine itself.

Barge-in: ``AgentSession(allow_interruptions=True)`` stops playback within the VAD's
activation window; the interrupted agent item arrives on ``conversation_item_added`` with
``interrupted=True`` and is recorded as an interrupted transcript segment. When the
candidate interrupts while the engine is still generating, the engine stream is drained in
the background so the answer is still scored and checkpointed.

Speculative start (section 10, step 3): LiveKit's ``preemptive_generation`` option calls the
LLM on the preflight transcript and discards the result if the final transcript differs.
The hook is :func:`build_voice_pipeline`'s ``speculative`` flag; it is off by default because
``InterviewEngine.stream_candidate_turn`` advances the ladder state as a side effect and
would need a cancel/restore path before a speculative call is safe.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

from interview_agent.core.interfaces import AgentTurn
from interview_agent.core.models import Speaker, TranscriptSegment

if TYPE_CHECKING:
    from interview_agent.agent.api_client import AgentApiClient
    from interview_agent.agent.redis_checkpoint import CheckpointStore
    from interview_agent.agent.text_mode import SessionClock, TextModeChannel
    from interview_agent.providers.base import STTProvider, TTSProvider

log = logging.getLogger(__name__)

FILLER_DEFAULT = "Let me think about that for a moment."
FILLER_AFTER_S = 2.5
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

SpeakFn = Callable[[str], Awaitable[bool]]
TurnHook = Callable[[AgentTurn], Awaitable[None]]


def filler_phrase(language: str = "en") -> str:
    """The slow-LLM filler from the engine's phrase bank when importable, else a constant."""
    try:
        from interview_agent.core.phrases import PhraseBank

        value = PhraseBank(language).pick("filler")
        if isinstance(value, str) and value.strip():
            return value.strip()
    except Exception:  # the phrase bank is optional here
        pass
    return FILLER_DEFAULT


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]


class TurnRunner:
    """Engine turn execution shared by text mode and the LiveKit LLM node."""

    def __init__(
        self,
        *,
        interview_id: UUID,
        engine: Any,
        api: AgentApiClient,
        checkpoints: CheckpointStore,
        channel: TextModeChannel,
        clock: SessionClock,
        language: str = "en",
        filler_after_s: float = FILLER_AFTER_S,
        on_turn: TurnHook | None = None,
        voice_mode: bool = False,
    ) -> None:
        self.interview_id = interview_id
        self.engine = engine
        self.api = api
        self.checkpoints = checkpoints
        self.channel = channel
        self.clock = clock
        self.language = language
        self.filler = filler_phrase(language)
        self.filler_after_s = filler_after_s
        self.on_turn = on_turn
        self.voice_mode = voice_mode
        self.last_turn: AgentTurn | None = None
        self.last_agent_text: str = ""
        self.turns_completed = 0
        self.fillers_spoken = 0
        self.last_activity_ms = 0
        self._background: set[asyncio.Task[None]] = set()

    # ---- segments -------------------------------------------------------------------------

    def candidate_segment(
        self,
        text: str,
        *,
        start_ms: int | None = None,
        end_ms: int | None = None,
        confidence: float | None = None,
    ) -> TranscriptSegment:
        now = self.clock.now_ms()
        end = now if end_ms is None else end_ms
        start = max(0, end - max(500, len(text) * 60)) if start_ms is None else start_ms
        return TranscriptSegment(
            interview_id=self.interview_id,
            speaker=Speaker.CANDIDATE,
            text=text,
            start_ms=start,
            end_ms=end,
            stt_confidence=confidence,
        )

    async def record_agent_speech(
        self, text: str, *, start_ms: int, end_ms: int, interrupted: bool = False
    ) -> TranscriptSegment:
        segment = TranscriptSegment(
            interview_id=self.interview_id,
            speaker=Speaker.AGENT,
            text=text,
            start_ms=start_ms,
            end_ms=max(start_ms, end_ms),
            interrupted=interrupted,
        )
        self.api.enqueue_segment(segment)
        return segment

    # ---- streaming ------------------------------------------------------------------------

    async def _engine_sentences(self, segment: TranscriptSegment) -> AsyncIterator[str]:
        stream = getattr(self.engine, "stream_candidate_turn", None)
        if stream is not None:
            async for sentence in stream(segment):
                yield sentence
            return
        turn = await self.engine.on_candidate_turn(segment)
        self._fallback_turn = turn
        for sentence in split_sentences(turn.text):
            yield sentence

    def _turn_after_stream(self) -> AgentTurn | None:
        turn = getattr(self.engine, "last_turn", None)
        if isinstance(turn, AgentTurn):
            return turn
        fallback = getattr(self, "_fallback_turn", None)
        self._fallback_turn = None
        return fallback if isinstance(fallback, AgentTurn) else None

    async def stream_turn(
        self, segment: TranscriptSegment, *, publish_candidate_caption: bool = True
    ) -> AsyncGenerator[str]:
        """Yield the agent's sentences for ``segment``; the filler object is yielded by identity."""
        self.api.enqueue_segment(segment)
        self.last_activity_ms = segment.end_ms
        if publish_candidate_caption:
            await self.channel.send_caption(
                speaker=Speaker.CANDIDATE, text=segment.text, final=True, segment_id=segment.id
            )
        gen = self._engine_sentences(segment)
        exhausted = False
        filler_used = False
        try:
            while True:
                pending: asyncio.Future[str] = asyncio.ensure_future(anext(gen))
                if not filler_used:
                    done, _ = await asyncio.wait({pending}, timeout=self.filler_after_s)
                    filler_used = True
                    if not done:
                        self.fillers_spoken += 1
                        yield self.filler
                try:
                    sentence = await pending
                except StopAsyncIteration:
                    exhausted = True
                    break
                if sentence and sentence.strip():
                    yield sentence.strip()
        finally:
            if exhausted:
                await self._complete_turn(self._turn_after_stream())
            else:
                # consumer stopped early (barge-in or cancel): finish the engine turn off-path
                task = asyncio.create_task(self._drain(gen), name="turn-drain")
                self._background.add(task)
                task.add_done_callback(self._background.discard)

    async def _drain(self, gen: AsyncIterator[str]) -> None:
        try:
            async for _ in gen:
                pass
        except Exception:
            log.exception("engine stream failed while draining after interruption")
            return
        await self._complete_turn(self._turn_after_stream())

    async def _complete_turn(self, turn: AgentTurn | None) -> None:
        if turn is None:
            return
        self.last_turn = turn
        self.last_agent_text = turn.text
        self.turns_completed += 1
        for evaluation in turn.evaluations:
            self.api.enqueue_evaluation(evaluation)
        for flag in turn.flags:
            self.api.enqueue_flag(flag)
        self.api.set_checkpoint(turn.checkpoint)
        self.api.set_last_agent_text(turn.text)
        try:
            await self.checkpoints.save(turn.checkpoint)
        except Exception as exc:
            log.warning("checkpoint save failed: %s", type(exc).__name__)
        if self.on_turn is not None:
            await self.on_turn(turn)

    async def wait_background(self) -> None:
        if self._background:
            await asyncio.gather(*self._background, return_exceptions=True)

    # ---- speaking paths -------------------------------------------------------------------

    async def run_turn(self, segment: TranscriptSegment, speak: SpeakFn) -> AgentTurn | None:
        """Text mode (and typed answers in voice mode): stream, speak, record, publish."""
        start_ms = self.clock.now_ms()
        segment_id = uuid4()
        spoken: list[str] = []
        interrupted = False
        stream = self.stream_turn(segment)
        try:
            async for sentence in stream:
                is_filler = sentence is self.filler
                if not self.voice_mode and not is_filler:
                    await self.channel.send_caption(
                        speaker=Speaker.AGENT,
                        text=" ".join([*spoken, sentence]),
                        final=False,
                        segment_id=segment_id,
                    )
                ok = await speak(sentence)
                if not is_filler:
                    spoken.append(sentence)
                if not ok:
                    interrupted = True
                    break
        finally:
            # `break` does not close an async generator; close it so the engine turn is
            # completed (drained in the background when it was interrupted mid-stream)
            await stream.aclose()
        if not self.voice_mode:
            await self._publish_spoken(spoken, segment_id, start_ms, interrupted)
        return self.last_turn

    async def deliver(self, turn: AgentTurn, speak: SpeakFn) -> bool:
        """Opening and closing turns: speak the text, record it, run the turn bookkeeping."""
        start_ms = self.clock.now_ms()
        segment_id = uuid4()
        spoken: list[str] = []
        interrupted = False
        for sentence in split_sentences(turn.text):
            if not self.voice_mode:
                await self.channel.send_caption(
                    speaker=Speaker.AGENT,
                    text=" ".join([*spoken, sentence]),
                    final=False,
                    segment_id=segment_id,
                )
            ok = await speak(sentence)
            spoken.append(sentence)
            if not ok:
                interrupted = True
                break
        if not self.voice_mode:
            await self._publish_spoken(spoken, segment_id, start_ms, interrupted)
        await self._complete_turn(turn)
        return not interrupted

    async def _publish_spoken(
        self, spoken: list[str], segment_id: UUID, start_ms: int, interrupted: bool
    ) -> None:
        text = " ".join(spoken)
        if text:
            await self.record_agent_speech(
                text, start_ms=start_ms, end_ms=self.clock.now_ms(), interrupted=interrupted
            )
            await self.channel.send_caption(
                speaker=Speaker.AGENT, text=text, final=True, segment_id=segment_id
            )
            await self.channel.send_agent_text(text)


# ---- LiveKit bridge ---------------------------------------------------------------------------

try:
    from livekit import rtc as _rtc
    from livekit.agents import (
        DEFAULT_API_CONNECT_OPTIONS,
        NOT_GIVEN,
        Agent,
        AgentSession,
    )
    from livekit.agents import llm as lk_llm
    from livekit.agents import stt as lk_stt
    from livekit.agents import tts as lk_tts
    from livekit.agents import (
        utils as lk_utils,
    )

    LIVEKIT_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without the voice extra
    LIVEKIT_AVAILABLE = False


def _frame_pcm16_mono(frame: Any) -> bytes:
    """PCM16 bytes of a ``rtc.AudioFrame``, down-mixed to mono when needed."""
    data = bytes(frame.data)
    channels = int(getattr(frame, "num_channels", 1) or 1)
    if channels <= 1:
        return data
    import numpy as np

    samples = np.frombuffer(data, dtype="<i2").reshape(-1, channels)
    return samples.mean(axis=1).astype("<i2").tobytes()


if LIVEKIT_AVAILABLE:

    def _to_speech_event(event: Any, language: str) -> Any:
        kind = (
            lk_stt.SpeechEventType.FINAL_TRANSCRIPT
            if event.is_final
            else lk_stt.SpeechEventType.INTERIM_TRANSCRIPT
        )
        return lk_stt.SpeechEvent(
            type=kind,
            alternatives=[
                lk_stt.SpeechData(
                    language=cast(Any, event.language or language),
                    text=event.text,
                    start_time=event.start_ms / 1000,
                    end_time=event.end_ms / 1000,
                    confidence=event.confidence if event.confidence is not None else 0.0,
                )
            ],
        )

    class ProviderSTTAdapter(lk_stt.STT):
        """Bridge an :class:`STTProvider` into LiveKit's ``stt.STT``.

        ``streaming=True`` (Deepgram) opens one provider stream per LiveKit stream and lets
        the vendor endpoint; ``streaming=False`` (whisper_local) is wrapped by LiveKit's
        ``stt.StreamAdapter`` with the VAD so each utterance is recognised as a unit.
        """

        def __init__(self, provider: STTProvider, *, language: str = "en", streaming: bool = True):
            super().__init__(
                capabilities=lk_stt.STTCapabilities(streaming=streaming, interim_results=streaming)
            )
            self.inner = provider
            self.language = language

        @property
        def provider(self) -> str:
            return f"interview_agent.{self.inner.name}"

        @property
        def model(self) -> str:
            return self.inner.name

        async def _recognize_impl(
            self,
            buffer: Any,
            *,
            language: Any = NOT_GIVEN,
            conn_options: Any = DEFAULT_API_CONNECT_OPTIONS,
        ) -> Any:
            frame = lk_utils.merge_frames(buffer)
            pcm = _frame_pcm16_mono(frame)
            lang = language if isinstance(language, str) and language else self.language

            async def one() -> AsyncIterator[bytes]:
                yield pcm

            final: Any = None
            async for event in self.inner.stream(
                one(), sample_rate=frame.sample_rate, language=lang
            ):
                if event.is_final:
                    final = event
            if final is None:
                return lk_stt.SpeechEvent(
                    type=lk_stt.SpeechEventType.FINAL_TRANSCRIPT,
                    alternatives=[lk_stt.SpeechData(language=cast(Any, lang), text="")],
                )
            return _to_speech_event(final, lang)

        def stream(
            self, *, language: Any = NOT_GIVEN, conn_options: Any = DEFAULT_API_CONNECT_OPTIONS
        ) -> Any:
            lang = language if isinstance(language, str) and language else self.language
            return ProviderRecognizeStream(
                stt=self, provider=self.inner, language=lang, conn_options=conn_options
            )

    class ProviderRecognizeStream(lk_stt.RecognizeStream):
        def __init__(self, *, stt: Any, provider: STTProvider, language: str, conn_options: Any):
            super().__init__(stt=stt, conn_options=conn_options)
            self._provider = provider
            self._language = language

        async def _run(self) -> None:
            first: Any = None
            async for data in self._input_ch:
                if isinstance(data, _rtc.AudioFrame):
                    first = data
                    break
            if first is None:
                return
            queue: asyncio.Queue[bytes | None] = asyncio.Queue()
            queue.put_nowait(_frame_pcm16_mono(first))

            async def pump() -> None:
                try:
                    async for data in self._input_ch:
                        if isinstance(data, _rtc.AudioFrame):
                            queue.put_nowait(_frame_pcm16_mono(data))
                        # flush sentinels: streaming vendors endpoint on their own
                finally:
                    queue.put_nowait(None)

            async def audio() -> AsyncIterator[bytes]:
                while True:
                    chunk = await queue.get()
                    if chunk is None:
                        return
                    yield chunk

            pump_task = asyncio.create_task(pump(), name="stt-pump")
            try:
                async for event in self._provider.stream(
                    audio(), sample_rate=first.sample_rate, language=self._language
                ):
                    self._event_ch.send_nowait(_to_speech_event(event, self._language))
            finally:
                pump_task.cancel()
                with contextlib.suppress(BaseException):
                    await pump_task

    class ProviderTTSAdapter(lk_tts.TTS):
        """Bridge a :class:`TTSProvider` into LiveKit's ``tts.TTS`` (sentence-chunked)."""

        def __init__(
            self, provider: TTSProvider, *, language: str = "en", voice: str | None = None
        ):
            super().__init__(
                capabilities=lk_tts.TTSCapabilities(streaming=False),
                sample_rate=provider.sample_rate,
                num_channels=1,
            )
            self.inner = provider
            self.language = language
            self.voice = voice

        @property
        def provider(self) -> str:
            return f"interview_agent.{self.inner.name}"

        @property
        def model(self) -> str:
            return self.inner.name

        def synthesize(self, text: str, *, conn_options: Any = DEFAULT_API_CONNECT_OPTIONS) -> Any:
            return ProviderChunkedStream(tts=self, input_text=text, conn_options=conn_options)

    class ProviderChunkedStream(lk_tts.ChunkedStream):
        async def _run(self, output_emitter: Any) -> None:
            adapter: Any = self._tts
            output_emitter.initialize(
                request_id=lk_utils.shortuuid(),
                sample_rate=adapter.sample_rate,
                num_channels=1,
                mime_type="audio/pcm",
            )
            async for chunk in adapter.inner.synthesize(
                self._input_text, voice=adapter.voice, language=adapter.language
            ):
                if chunk:
                    output_emitter.push(chunk)
            output_emitter.flush()

    class EngineLLM(lk_llm.LLM):
        """``llm.LLM`` whose completion is the interview engine's next turn."""

        def __init__(
            self,
            runner: TurnRunner,
            *,
            segment_resolver: Callable[[str], TranscriptSegment] | None = None,
        ) -> None:
            super().__init__()
            self.runner = runner
            self.segment_resolver = segment_resolver

        @property
        def model(self) -> str:
            return "interview-engine"

        @property
        def provider(self) -> str:
            return "interview_agent"

        def chat(
            self,
            *,
            chat_ctx: Any,
            tools: Any = None,
            conn_options: Any = DEFAULT_API_CONNECT_OPTIONS,
            parallel_tool_calls: Any = NOT_GIVEN,
            tool_choice: Any = NOT_GIVEN,
            extra_kwargs: Any = NOT_GIVEN,
        ) -> Any:
            return EngineLLMStream(
                self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options
            )

    class EngineLLMStream(lk_llm.LLMStream):
        async def _run(self) -> None:
            llm: Any = self._llm
            text = _last_user_text(self._chat_ctx)
            if not text:
                return
            resolver = llm.segment_resolver
            segment = resolver(text) if resolver else llm.runner.candidate_segment(text)
            request_id = lk_utils.shortuuid()
            async for sentence in llm.runner.stream_turn(segment, publish_candidate_caption=False):
                self._event_ch.send_nowait(
                    lk_llm.ChatChunk(
                        id=request_id,
                        delta=lk_llm.ChoiceDelta(role="assistant", content=sentence + " "),
                    )
                )

    def _last_user_text(chat_ctx: Any) -> str:
        for item in reversed(list(chat_ctx.items)):
            if getattr(item, "type", None) == "message" and getattr(item, "role", None) == "user":
                return str(item.text_content or "").strip()
        return ""

    class VoicePipeline:
        """The LiveKit ``AgentSession`` plus the glue that keeps our protocol and API in sync."""

        def __init__(
            self,
            *,
            runner: TurnRunner,
            channel: TextModeChannel,
            clock: SessionClock,
            stt_provider: STTProvider,
            tts_provider: TTSProvider,
            language: str = "en",
            speculative: bool = False,
            vad: Any = None,
        ) -> None:
            self.runner = runner
            self.channel = channel
            self.clock = clock
            self._pending_segment: TranscriptSegment | None = None
            self._utterance_started_ms: int | None = None
            self._utterance_id: UUID = uuid4()
            self._agent_speech_started_ms: int | None = None
            self._tasks: set[asyncio.Task[None]] = set()

            if vad is None:
                from livekit.plugins import silero

                vad = silero.VAD.load(min_silence_duration=0.4, activation_threshold=0.5)
            streaming = getattr(stt_provider, "utterance_mode", False) is False
            stt_adapter: Any = ProviderSTTAdapter(
                stt_provider, language=language, streaming=streaming
            )
            if not streaming:
                stt_adapter = lk_stt.StreamAdapter(stt=stt_adapter, vad=vad)
            self.stt: Any = stt_adapter
            self.tts: Any = ProviderTTSAdapter(tts_provider, language=language)
            self.llm: Any = EngineLLM(runner, segment_resolver=self._resolve_segment)
            self.agent = Agent(
                instructions=(
                    "You are the interviewer. Turns are produced by the interview engine; "
                    "these instructions are not used for generation."
                )
            )
            self.session: Any = AgentSession(
                stt=self.stt,
                vad=vad,
                llm=self.llm,
                tts=self.tts,
                allow_interruptions=True,
                min_interruption_duration=0.5,
                preemptive_generation=speculative,
                user_away_timeout=None,
            )
            self.session.on("user_input_transcribed", self._on_user_transcribed)
            self.session.on("conversation_item_added", self._on_item_added)
            self.session.on("agent_state_changed", self._on_agent_state)
            self.session.on("user_state_changed", self._on_user_state)

        def _on_user_state(self, event: Any) -> None:
            log.info("candidate voice state: %s -> %s", event.old_state, event.new_state)

        async def start(self, room: Any) -> None:
            await self.session.start(agent=self.agent, room=room)

        async def aclose(self) -> None:
            with contextlib.suppress(Exception):
                await self.session.aclose()

        # ---- Speaker protocol ----------------------------------------------------------------

        async def speak(self, text: str, *, segment_id: UUID | None = None) -> bool:
            handle = self.session.say(text, allow_interruptions=True, add_to_chat_ctx=True)
            await handle.wait_for_playout()
            return not handle.interrupted

        # ---- glue ----------------------------------------------------------------------------

        def _spawn(self, coro: Awaitable[None]) -> None:
            task = asyncio.ensure_future(coro)
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        def _resolve_segment(self, text: str) -> TranscriptSegment:
            pending = self._pending_segment
            self._pending_segment = None
            if pending is not None and pending.text.strip() == text.strip():
                return pending
            return self.runner.candidate_segment(text)

        def _on_user_transcribed(self, event: Any) -> None:
            text = (event.transcript or "").strip()
            log.info("candidate speech transcribed (final=%s): %r", event.is_final, text[:80])
            if not text:
                return
            now = self.clock.now_ms()
            if self._utterance_started_ms is None:
                self._utterance_started_ms = now
                self._utterance_id = uuid4()
            self._spawn(
                self.channel.send_caption(
                    speaker=Speaker.CANDIDATE,
                    text=text,
                    final=bool(event.is_final),
                    segment_id=self._utterance_id,
                )
            )
            if event.is_final:
                self._pending_segment = TranscriptSegment(
                    id=self._utterance_id,
                    interview_id=self.runner.interview_id,
                    speaker=Speaker.CANDIDATE,
                    text=text,
                    start_ms=self._utterance_started_ms,
                    end_ms=now,
                )
                self._utterance_started_ms = None

        def _on_agent_state(self, event: Any) -> None:
            if getattr(event, "new_state", None) == "speaking":
                self._agent_speech_started_ms = self.clock.now_ms()

        def _on_item_added(self, event: Any) -> None:
            item = event.item
            if (
                getattr(item, "type", None) != "message"
                or getattr(item, "role", None) != "assistant"
            ):
                return
            text = str(item.text_content or "").strip()
            if not text:
                return
            now = self.clock.now_ms()
            start = (
                self._agent_speech_started_ms if self._agent_speech_started_ms is not None else now
            )
            self._agent_speech_started_ms = None
            interrupted = bool(getattr(item, "interrupted", False))
            segment_id = uuid4()

            async def publish() -> None:
                await self.runner.record_agent_speech(
                    text, start_ms=start, end_ms=now, interrupted=interrupted
                )
                await self.channel.send_caption(
                    speaker=Speaker.AGENT, text=text, final=True, segment_id=segment_id
                )
                await self.channel.send_agent_text(text)

            self._spawn(publish())

    def build_voice_pipeline(
        *,
        runner: TurnRunner,
        channel: TextModeChannel,
        clock: SessionClock,
        stt_provider: STTProvider,
        tts_provider: TTSProvider,
        language: str = "en",
        speculative: bool = False,
        vad: Any = None,
    ) -> VoicePipeline:
        runner.voice_mode = True
        return VoicePipeline(
            runner=runner,
            channel=channel,
            clock=clock,
            stt_provider=stt_provider,
            tts_provider=tts_provider,
            language=language,
            speculative=speculative,
            vad=vad,
        )
