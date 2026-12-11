"""Interview session orchestration (design doc section 5 lifecycle, section 10 degraded modes).

``LOBBY`` (wait for the candidate participant) -> ``ID_CHECK`` -> ``INTRO`` / ``QUESTIONING``
(driven by the engine's turns) -> ``CLOSING`` -> ``ENDED``. Every state change is published
on the data channel and posted to the API; the engine's :class:`Checkpoint` is written to
Redis after each turn by the :class:`TurnRunner`. On start with an existing checkpoint the
engine is constructed from it and its first turn is the "sorry about the pause" recap from
the phrase bank, so the session skips the ID step and resumes the conversation.

The same loop serves both modes. In text mode (mock STT/TTS) ``candidate_text`` messages
are the candidate's turns; in voice mode the LiveKit ``AgentSession`` runs the audio turns
through :class:`EngineLLM` and this loop only handles the control messages, silence nudges,
the candidate dropping out, and the closing sequence.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol
from uuid import UUID, uuid4

from interview_agent.agent.text_mode import WAKE, CandidateMessage
from interview_agent.core.interfaces import AgentTurn
from interview_agent.core.models import Checkpoint, IdvVerdictKind, InterviewState
from interview_agent.core.state import TRANSITIONS, can_transition

if TYPE_CHECKING:
    from interview_agent.agent.api_client import AgentApiClient
    from interview_agent.agent.id_check import IdCheckStep
    from interview_agent.agent.pipeline import TurnRunner
    from interview_agent.agent.recording import RecordingController
    from interview_agent.agent.redis_checkpoint import CheckpointStore
    from interview_agent.agent.text_mode import TextModeChannel
    from interview_agent.api.schemas import AgentContextOut

log = logging.getLogger(__name__)

PAUSE_ACK = "Of course, take your time. Let me know when you are ready to continue."
REPEAT_FALLBACK = "Let me repeat the question."
RECAP_PREFIX = "Welcome back. We were on this question:"
S = InterviewState


class Speaker(Protocol):
    async def speak(self, text: str, *, segment_id: UUID | None = None) -> bool: ...


class TextSpeaker:
    """Text mode has nothing to play; captions and ``agent_text`` come from the TurnRunner."""

    async def speak(self, text: str, *, segment_id: UUID | None = None) -> bool:
        return True


@dataclass(frozen=True)
class SessionTimings:
    lobby_timeout_s: float = 600.0
    silence_check_s: float = 5.0
    max_silence_s: float = 180.0
    closing_questions_window_s: float = 90.0
    reconnect_grace_s: float = 600.0
    max_duration_s: float = 50 * 60.0


class InterviewSession:
    def __init__(
        self,
        *,
        interview_id: UUID,
        context: AgentContextOut,
        engine: object,
        runner: TurnRunner,
        api: AgentApiClient,
        channel: TextModeChannel,
        checkpoints: CheckpointStore,
        speaker: Speaker,
        id_check: IdCheckStep | None = None,
        recording: RecordingController | None = None,
        resumed_from: Checkpoint | None = None,
        timings: SessionTimings | None = None,
        on_candidate_joined: Callable[[], Awaitable[None]] | None = None,
        voice_mode: bool = False,
    ) -> None:
        self.interview_id = interview_id
        self.context = context
        self.engine = engine
        self.runner = runner
        self.api = api
        self.channel = channel
        self.checkpoints = checkpoints
        self.speaker = speaker
        self.id_check = id_check
        self.recording = recording
        self.resumed_from = resumed_from
        self.timings = timings or SessionTimings()
        self.on_candidate_joined = on_candidate_joined
        self.voice_mode = voice_mode
        self.state: InterviewState = context.interview.state
        self.states_visited: list[InterviewState] = []
        self.idv_verdict: IdvVerdictKind | None = None
        self._should_end = asyncio.Event()
        self._closing_requested = False
        self._stop_requested = False
        self._time_limit_reached = False
        self._paused = False
        self._fallback_text = False
        self.runner.on_turn = self._on_turn

    # ---- lifecycle ------------------------------------------------------------------------

    async def run(self) -> InterviewState:
        try:
            await self._enter(S.LOBBY)
            if not await self._wait_for_candidate():
                await self._enter(S.ABORTED)
                return self.state
            if self.on_candidate_joined is not None:
                await self.on_candidate_joined()
            await self.channel.send_audio_mode("livekit" if self.voice_mode else "browser")
            if self.recording is not None:
                await self.recording.start()

            resumed = self.resumed_from
            if resumed is not None and resumed.state in {S.INTRO, S.QUESTIONING, S.CLOSING}:
                log.info(
                    "interview %s resuming from checkpoint in %s", self.interview_id, resumed.state
                )
                await self._enter(resumed.state)
                await self.channel.send_state(self.state)
            else:
                await self._enter(S.ID_CHECK)
                if self.id_check is not None:
                    try:
                        self.idv_verdict = await self.id_check.run()
                    except Exception as exc:  # the interview continues; publishing is blocked
                        log.warning("id check step failed: %s", type(exc).__name__)
                await self._enter(S.INTRO)

            opening = await self.engine.start()  # type: ignore[attr-defined]
            await self.runner.deliver(opening, self.speaker.speak)
            if not opening.should_end and not self._should_end.is_set():
                await self._conversation_loop()
            await self._close()
            return self.state
        finally:
            await self.runner.wait_background()
            try:
                await self.api.flush()
            except Exception as exc:
                log.warning("final flush failed: %s", type(exc).__name__)

    async def _wait_for_candidate(self) -> bool:
        try:
            await asyncio.wait_for(
                self.channel.candidate_joined.wait(), self.timings.lobby_timeout_s
            )
        except TimeoutError:
            log.info("interview %s: candidate did not join; aborting", self.interview_id)
            return False
        return True

    # ---- conversation ---------------------------------------------------------------------

    async def _conversation_loop(self) -> None:
        elapsed_s = self.channel.clock.now_ms() / 1000
        deadline = asyncio.get_running_loop().time() + max(
            0.0, self.timings.max_duration_s - elapsed_s
        )
        last_activity_ms = self.channel.clock.now_ms()
        while not self._should_end.is_set() and not self._closing_requested:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                self._time_limit_reached = True
                log.info("interview %s reached its time limit", self.interview_id)
                break
            message = await self.channel.next_message(
                timeout=min(self.timings.silence_check_s, remaining)
            )
            if self._should_end.is_set() or self._closing_requested:
                break
            if asyncio.get_running_loop().time() >= deadline:
                self._time_limit_reached = True
                log.info("interview %s reached its time limit", self.interview_id)
                break
            now = self.channel.clock.now_ms()
            if message is None or message.type == WAKE:
                if self.channel.candidate_left.is_set():
                    if not await self._wait_for_rejoin():
                        log.info(
                            "interview %s: candidate did not return; closing", self.interview_id
                        )
                        break
                    last_activity_ms = self.channel.clock.now_ms()
                    continue
                if self._paused:
                    continue
                idle_ms = now - max(last_activity_ms, self.runner.last_activity_ms)
                if idle_ms >= self.timings.max_silence_s * 1000:
                    log.info("interview %s: %d ms of silence; closing", self.interview_id, idle_ms)
                    break
                nudge = await self.engine.on_silence(idle_ms)  # type: ignore[attr-defined]
                if nudge is not None and nudge.text:
                    await self.channel.send_nudge(nudge.text)
                    await self.runner.deliver(nudge, self.speaker.speak)
                    last_activity_ms = self.channel.clock.now_ms()
                continue

            last_activity_ms = now
            self._paused = False
            await self._handle(message)
            if self._stop_requested:
                break

    async def _handle(self, message: CandidateMessage) -> None:
        if message.type == "candidate_text":
            segment = self.runner.candidate_segment(message.text, end_ms=message.received_ms)
            await self.runner.run_turn(segment, self.speaker.speak)
        elif message.type == "request_repeat":
            await self._announce(self.runner.last_agent_text or REPEAT_FALLBACK)
        elif message.type == "request_pause":
            self._paused = True
            await self._announce(PAUSE_ACK)
        elif message.type == "request_stop":
            self._stop_requested = True
        elif message.type == "device":
            await self._on_device(message)

    async def _on_device(self, message: CandidateMessage) -> None:
        if not self.voice_mode or "microphone" not in message.payload:
            return
        if message.payload["microphone"] is False and not self._fallback_text:
            self._fallback_text = True
            await self.channel.send_fallback("text")
        elif message.payload["microphone"] is True and self._fallback_text:
            self._fallback_text = False
            await self.channel.send_fallback("voice")

    async def _wait_for_rejoin(self) -> bool:
        self.channel.candidate_joined.clear()
        try:
            await asyncio.wait_for(
                self.channel.candidate_joined.wait(), self.timings.reconnect_grace_s
            )
        except TimeoutError:
            return False
        await self.channel.send_state(self.state)
        question = self.runner.last_agent_text
        if question:
            await self._announce(f"{RECAP_PREFIX} {question}")
        return True

    async def _announce(self, text: str) -> None:
        """Speak (voice) and/or publish (text) a scripted line outside an engine turn."""
        start_ms = self.channel.clock.now_ms()
        ok = await self.speaker.speak(text, segment_id=uuid4())
        if not self.voice_mode:
            await self.channel.send_agent_text(text)
            await self.runner.record_agent_speech(
                text, start_ms=start_ms, end_ms=self.channel.clock.now_ms(), interrupted=not ok
            )

    # ---- closing --------------------------------------------------------------------------

    async def _close(self) -> None:
        if self.state in {S.ENDED, S.ABORTED}:
            await self._finish()
            return
        if not self._should_end.is_set():
            closing_should_end = False
            if not self._closing_requested:
                # the engine has not delivered the closing script yet (stop, silence, drop)
                closing = await self.engine.close()  # type: ignore[attr-defined]
                await self.runner.deliver(closing, self.speaker.speak)
                closing_should_end = closing.should_end
            if (
                not closing_should_end
                and not self._stop_requested
                and not self._time_limit_reached
                and not self._should_end.is_set()
            ):
                await self._process_questions_window()
        if not self._should_end.is_set():
            goodbye = await self.engine.close()  # type: ignore[attr-defined]
            await self.runner.deliver(goodbye, self.speaker.speak)
        await self._finish()

    async def _process_questions_window(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timings.closing_questions_window_s
        while not self._should_end.is_set():
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            message = await self.channel.next_message(timeout=remaining)
            if message is None:
                return
            if message.type == "candidate_text":
                segment = self.runner.candidate_segment(message.text, end_ms=message.received_ms)
                await self.runner.run_turn(segment, self.speaker.speak)
            elif message.type == "request_stop":
                return
            elif message.type == "request_repeat":
                await self._announce(self.runner.last_agent_text or REPEAT_FALLBACK)

    async def _finish(self) -> None:
        if self.recording is not None:
            await self.recording.stop()
        try:
            await self.api.flush()
        except Exception as exc:
            log.warning("flush before ending failed: %s", type(exc).__name__)
        if self.state not in {S.ENDED, S.ABORTED}:
            if self.state is not S.CLOSING and can_transition(self.state, S.CLOSING):
                await self._enter(S.CLOSING)
            await self._enter(S.ENDED)
        try:
            await self.checkpoints.clear(self.interview_id)
        except Exception as exc:
            log.warning("checkpoint clear failed: %s", type(exc).__name__)

    # ---- state ----------------------------------------------------------------------------

    async def _on_turn(self, turn: AgentTurn) -> None:
        if turn.should_end or turn.state in {S.ENDED, S.ABORTED}:
            # terminal states are entered by _finish(), after the last text is published
            # and the final batch is flushed, so ``state: ended`` is the last message
            self._should_end.set()
            self.channel.wake()
            return
        if turn.state != self.state:
            await self._enter(turn.state)
        if turn.state is S.CLOSING and not self._closing_requested:
            self._closing_requested = True
            self.channel.wake()

    async def _enter(self, state: InterviewState) -> None:
        """Move to ``state``, walking through intermediate states when the engine skips one."""
        if state == self.state:
            return
        path = transition_path(self.state, state)
        if path is None:
            log.warning(
                "interview %s: ignoring transition %s -> %s", self.interview_id, self.state, state
            )
            return
        for step in path:
            self.state = step
            self.states_visited.append(step)
            await self.channel.send_state(step)
            if step is S.CLOSING:
                # the end-screen text goes out before ``state: ended`` so the app has it
                await self.channel.send_closing(self.context.closing_script)
            try:
                await self.api.post_state(step)
            except Exception as exc:  # the API may already be there or briefly down
                log.warning("posting state %s failed: %s", step.value, type(exc).__name__)


def transition_path(current: InterviewState, target: InterviewState) -> list[InterviewState] | None:
    """Shortest legal path from ``current`` to ``target`` (excluding ``current``), or None."""
    if current == target:
        return []
    frontier: deque[list[InterviewState]] = deque([[current]])
    seen = {current}
    while frontier:
        path = frontier.popleft()
        for nxt in TRANSITIONS[path[-1]]:
            if nxt in seen:
                continue
            if nxt == target:
                return [*path[1:], nxt]
            seen.add(nxt)
            frontier.append([*path, nxt])
    return None
