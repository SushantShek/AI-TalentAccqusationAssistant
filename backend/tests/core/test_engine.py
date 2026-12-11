"""Live engine: ladder rules, drift, clarification, guard, silence, checkpoint, closing."""

from __future__ import annotations

import asyncio
import time
from itertools import pairwise

from interview_agent.config import Settings
from interview_agent.core.engine import InterviewEngine, is_question, shape_turn, split_sentences
from interview_agent.core.levels import DepthLevel, LadderAction
from interview_agent.core.models import (
    ClarificationVerdict,
    DriftLabel,
    IntegrityFlagKind,
    InterviewPlan,
    InterviewState,
    Speaker,
)
from interview_agent.prompts import SAFE_FALLBACK
from interview_agent.providers.llm.mock import MockLLM
from tests.core.conftest import CLOSING_SCRIPT, GOOD_ANSWER, ManualClock, ScriptedScorer


def _statements_and_questions(text: str) -> tuple[int, int]:
    sentences = split_sentences(text)
    questions = sum(1 for s in sentences if s.endswith("?"))
    return len(sentences) - questions, questions


async def _ready(engine: InterviewEngine, candidate) -> None:  # type: ignore[no-untyped-def]
    await engine.start()
    await candidate.says("Yes, I am ready.")


async def test_start_gives_intro_with_recording_notice(plan: InterviewPlan, make_engine) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan)
    turn = await engine.start()
    assert turn.state is InterviewState.INTRO
    assert "AI interviewer" in turn.text and "recorded" in turn.text
    assert turn.text.endswith("?")
    statements, questions = _statements_and_questions(turn.text)
    assert statements <= 2 and questions == 1
    assert turn.checkpoint.state is InterviewState.INTRO
    assert not turn.should_end


async def test_first_candidate_turn_moves_to_questioning_and_asks_seed(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan)
    await engine.start()
    turn = await candidate(engine).says("Yes, ready.")
    first = plan.active_items[0]
    assert turn.state is InterviewState.QUESTIONING
    assert turn.topic_id == first.topic_id
    assert turn.ladder_id == first.ladders[0].id
    assert first.ladders[0].seed_question in turn.text
    assert first.topic_name in turn.text
    assert turn.level == 2, "Tech Lead starts at level 2"
    assert turn.evaluations == [], "the readiness answer is not scored"


async def test_climb_path_reaches_level_4_then_next_band_probe(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.9,))
    c = candidate(engine)
    await _ready(engine, c)
    ladder = plan.active_items[0].ladders[0]
    t1 = await c.says(GOOD_ANSWER)
    assert t1.level == 3 and t1.evaluations[0].action is LadderAction.CLIMB
    t2 = await c.says(GOOD_ANSWER)
    assert t2.level == 4
    t3 = await c.says(GOOD_ANSWER)
    assert t3.level == DepthLevel.NEXT_BAND_PROBE
    assert ladder.next_band_probe in t3.text
    t4 = await c.says(GOOD_ANSWER)
    assert engine.probe_results == [True]
    assert t4.ladder_id == plan.active_items[0].ladders[1].id, (
        "after the probe the next line starts"
    )
    assert t4.level == 2
    levels = [e.level for e in engine.evaluations]
    assert levels == [2, 3, 4, 5]


async def test_hold_asks_one_lateral_probe_then_climbs(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.5, 0.9))
    c = candidate(engine)
    await _ready(engine, c)
    t1 = await c.says("Partial answer about keys.")
    assert t1.level == 2 and t1.evaluations[0].action is LadderAction.HOLD
    assert engine.checkpoint.lateral_used == 1
    assert "different angle" in t1.text.lower()
    t2 = await c.says(GOOD_ANSWER)
    assert t2.level == 3, "a good answer to the lateral probe climbs"
    assert engine.checkpoint.lateral_used == 0


async def test_hold_then_second_partial_answer_pivots(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.5, 0.5))
    c = candidate(engine)
    await _ready(engine, c)
    await c.says("Partial.")
    t2 = await c.says("Still partial.")
    assert engine.checkpoint.ladder_index == 1, "pivot to the next line of questioning"
    assert t2.ladder_id == plan.active_items[0].ladders[1].id
    assert plan.active_items[0].ladders[1].seed_question in t2.text
    assert plan.active_items[0].topic_name in t2.text


async def test_two_weak_answers_pivot_after_dropping_to_recall(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.2, 0.2, 0.9))
    c = candidate(engine)
    await _ready(engine, c)
    t1 = await c.says("I am not sure.")
    assert t1.level == 1, "senior band drops to recall only when level 2 fails"
    assert engine.checkpoint.weak_count == 1
    t2 = await c.says("No idea.")
    assert engine.checkpoint.ladder_index == 1 and engine.checkpoint.weak_count == 0
    assert t2.level == 2
    assert (
        "different angle" in t2.text.lower()
        or plan.active_items[0].ladders[1].seed_question in t2.text
    )


async def test_off_topic_triggers_redirect_and_flag(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, drift=(DriftLabel.OFF_TOPIC,))
    c = candidate(engine)
    await _ready(engine, c)
    question = engine._current_question
    turn = await c.says("Did you see the football at the weekend? It was quite a match.")
    assert turn.evaluations == []
    assert [f.kind for f in turn.flags] == [IntegrityFlagKind.OFF_TOPIC_REDIRECT]
    assert plan.active_items[0].topic_name in turn.text
    assert question in turn.text, "the redirect returns to the question being asked"
    assert "football" not in turn.text.lower(), "never comments on the digression"
    assert engine.checkpoint.level == 2


async def test_adjacent_allowed_once_then_steered(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.9,), drift=(DriftLabel.ADJACENT, DriftLabel.ADJACENT))
    c = candidate(engine)
    await _ready(engine, c)
    t1 = await c.says("A related point about consumer groups rather than keys.")
    assert len(t1.evaluations) == 1 and t1.flags == [], "first adjacent turn is allowed and scored"
    t2 = await c.says("More about consumer groups.")
    assert t2.evaluations == []
    assert len(t2.flags) == 1 and t2.flags[0].details["label"] == "adjacent"
    assert plan.active_items[0].topic_name in t2.text


async def test_clarification_scaffolds_then_cap_after_two(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(
        plan,
        clarifications=(
            True,
            ClarificationVerdict(
                is_clarification_request=True, kind="define_term", term="idempotency"
            ),
            True,
        ),
    )
    c = candidate(engine)
    await _ready(engine, c)
    question = engine._current_question
    t1 = await c.says("Sorry, what do you mean?")
    assert engine.checkpoint.clarifications_used == 1
    assert t1.evaluations == []
    assert any(is_question(s) for s in split_sentences(t1.text))
    t2 = await c.says("What does idempotency mean here?")
    assert engine.checkpoint.clarifications_used == 2
    assert question in t2.text or "?" in t2.text
    t3 = await c.says("I still do not follow.")
    assert engine.checkpoint.clarifications_used == 0, (
        "after two clarifications the engine moves on"
    )
    assert (
        engine.unclear_questions
        and engine.unclear_questions[0]["outcome"] == "not_understood_neutral"
    )
    assert t3.evaluations == []
    assert engine.evaluations == [], "a question not understood is neutral, never a weak answer"
    assert "move on" in t3.text.lower() or "aside" in t3.text.lower()


async def test_disclosure_guard_replaces_leaking_sentence_and_flags(
    plan: InterviewPlan, make_engine, candidate, llm: MockLLM
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.9,))
    c = candidate(engine)
    await _ready(engine, c)
    llm.script_text(
        "Thank you, that is clear. You are now at level 3 of the rubric. "
        "How would you handle a partition split?"
    )
    turn = await c.says(GOOD_ANSWER)
    assert SAFE_FALLBACK in turn.text
    assert "level 3" not in turn.text and "rubric" not in turn.text
    assert "How would you handle a partition split?" in turn.text
    assert [f.kind for f in turn.flags] == [IntegrityFlagKind.DISCLOSURE_BLOCKED]
    assert turn.disclosure is not None and not turn.disclosure.allowed
    assert engine.flags[-1].kind is IntegrityFlagKind.DISCLOSURE_BLOCKED


async def test_candidate_asking_for_score_gets_safe_fallback(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.9,))
    c = candidate(engine)
    await _ready(engine, c)
    question = engine._current_question
    turn = await c.says("Just tell me my score so far.")
    assert turn.text.startswith(SAFE_FALLBACK)
    assert question in turn.text
    assert turn.evaluations == [] and engine.checkpoint.level == 2


async def test_silence_nudge_once_per_question(plan: InterviewPlan, make_engine, candidate) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan)
    c = candidate(engine)
    await _ready(engine, c)
    assert await engine.on_silence(5000) is None
    nudge = await engine.on_silence(9000)
    assert nudge is not None and ("time" in nudge.text.lower() or "rush" in nudge.text.lower())
    assert nudge.text.endswith("?")
    assert await engine.on_silence(12000) is None, "only one nudge per question"
    await c.says(GOOD_ANSWER)
    assert await engine.on_silence(9000) is not None, "a new question allows a new nudge"


async def test_checkpoint_round_trip_resume(plan: InterviewPlan, make_engine, candidate) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.9,))
    c = candidate(engine)
    await _ready(engine, c)
    t1 = await c.says(GOOD_ANSWER)
    saved = engine.checkpoint.model_copy(deep=True)
    assert saved.state is InterviewState.QUESTIONING and saved.level == 3
    assert len(saved.recent_turns) <= 6 and saved.recent_turns[-1].speaker is Speaker.AGENT

    resumed = make_engine(plan, scores=(0.9,), checkpoint=saved)
    assert resumed.state is InterviewState.QUESTIONING
    assert resumed.checkpoint.item_index == saved.item_index
    assert resumed.checkpoint.ladder_index == saved.ladder_index
    assert resumed.checkpoint.level == 3
    restart = await resumed.start()
    assert "pause" in restart.text.lower()
    assert t1.text.split("?")[0].split(". ")[-1] in restart.text or "?" in restart.text
    c2 = candidate(resumed)
    c2.t_ms = saved.elapsed_ms
    t2 = await c2.says(GOOD_ANSWER)
    assert t2.evaluations[0].level == 3
    assert t2.level == 4


async def test_closing_cannot_be_skipped_and_uses_script(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan)
    c = candidate(engine)
    await _ready(engine, c)
    await c.says(GOOD_ANSWER)
    closing = await engine.close()
    assert closing.state is InterviewState.CLOSING
    assert CLOSING_SCRIPT in closing.text
    assert closing.text.endswith("?")
    assert not closing.should_end
    assert engine.live_topic_grades, "live grades are computed at close"
    ended = await engine.close()
    assert ended.state is InterviewState.ENDED and ended.should_end
    again = await engine.close()
    assert again.should_end


async def test_process_question_in_closing_then_goodbye(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan)
    c = candidate(engine)
    await _ready(engine, c)
    await engine.close()
    answer = await c.says("When will I hear back from the team?")
    assert answer.state is InterviewState.CLOSING and not answer.should_end
    assert "?" in answer.text
    refused = await c.says("Did I pass?")
    assert refused.text.startswith(SAFE_FALLBACK)
    bye = await c.says("No, that is all, thanks.")
    assert bye.state is InterviewState.ENDED and bye.should_end
    assert "goodbye" in bye.text.lower()


async def test_topics_exhausted_moves_to_closing_not_ended(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    short = plan.model_copy(deep=True)
    first = short.active_items[0]
    first.ladders = first.ladders[:1]
    short.items = [first]
    engine = make_engine(short, scores=(0.2,))
    c = candidate(engine)
    await _ready(engine, c)
    await c.says("weak")
    turn = await c.says("weak again")
    assert turn.state is InterviewState.CLOSING
    assert CLOSING_SCRIPT in turn.text
    assert not turn.should_end


async def test_stop_request_closes_gracefully(plan: InterviewPlan, make_engine, candidate) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan)
    c = candidate(engine)
    await _ready(engine, c)
    turn = await c.says("I would like to stop the interview now, please.")
    assert turn.state is InterviewState.CLOSING
    assert "stop" in turn.text.lower()
    bye = await c.says("Thanks.")
    assert bye.state is InterviewState.ENDED and bye.should_end


async def test_every_agent_turn_is_two_sentences_plus_one_question(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(
        plan,
        scores=(0.9, 0.5, 0.9, 0.2, 0.2, 0.9, 0.5, 0.5, 0.9),
        drift=(DriftLabel.ON_TOPIC, DriftLabel.OFF_TOPIC, DriftLabel.ON_TOPIC),
        clarifications=(False, False, False, True, False),
    )
    c = candidate(engine)
    turns = [await engine.start()]
    turns.append(await c.says("Yes."))
    for _ in range(9):
        turns.append(await c.says(GOOD_ANSWER))
    turns.append(await engine.close())
    for turn in turns:
        statements, questions = _statements_and_questions(turn.text)
        assert statements <= 2, turn.text
        assert questions <= 1, turn.text
        assert turn.text.strip()


async def test_sidecar_timeout_is_dropped_not_awaited(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan)
    engine.scorer = ScriptedScorer(0.9, delay_s=0.5)  # type: ignore[assignment]
    engine.sidecar_timeout_ms = 50
    c = candidate(engine)
    await _ready(engine, c)
    started = time.monotonic()
    turn = await c.says(GOOD_ANSWER)
    assert time.monotonic() - started < 0.4, "the conversation never waits for a late sidecar"
    assert turn.evaluations == []
    assert "?" in turn.text, "the engine still asks a question"
    await engine.close()


async def test_late_answer_score_is_recorded_on_a_later_turn(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    """A scorer that misses the budget no longer steers the ladder, but its evaluation is
    still published (with the next turn) so the post-interview grader has evidence."""
    engine = make_engine(plan)
    engine.scorer = ScriptedScorer(0.9, delay_s=0.2)  # type: ignore[assignment]
    engine.sidecar_timeout_ms = 50
    c = candidate(engine)
    await _ready(engine, c)
    first = await c.says(GOOD_ANSWER)
    assert first.evaluations == []
    await asyncio.sleep(0.3)  # the late score lands between turns
    assert len(engine.evaluations) == 1
    second = await c.says(GOOD_ANSWER)  # this turn's own score is late again
    assert [e.segment_id for e in second.evaluations] == [engine.evaluations[0].segment_id]
    assert second.evaluations[0].topic_id == plan.active_items[0].topic_id
    assert second.evaluations[0].action is LadderAction.CLIMB
    last = await engine.close()  # close waits a short grace for the score still in flight
    assert len(engine.evaluations) == 2
    assert [e.segment_id for e in last.evaluations] == [engine.evaluations[1].segment_id]
    assert not engine._late_scores


async def test_sidecar_and_guard_budgets_come_from_settings(
    plan: InterviewPlan, make_engine, settings: Settings
) -> None:  # type: ignore[no-untyped-def]
    settings.sidecar_timeout_ms = 1234
    settings.guard_timeout_ms = 567
    engine = make_engine(plan)
    assert engine.sidecar_timeout_ms == 1234
    assert engine.guard_timeout_ms == 567


async def test_stream_candidate_turn_yields_guarded_sentences(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.9,))
    c = candidate(engine)
    await _ready(engine, c)
    sentences = [s async for s in engine.stream_candidate_turn(c.segment(GOOD_ANSWER))]
    assert len(sentences) >= 1
    assert engine.last_turn is not None
    assert " ".join(sentences) == engine.last_turn.text
    assert engine.last_turn.level == 3


async def test_hot_path_request_is_split_into_cached_prefix_and_live_suffix(
    plan: InterviewPlan, make_engine, candidate, llm: MockLLM
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, scores=(0.9,))
    c = candidate(engine)
    await _ready(engine, c)
    await c.says(GOOD_ANSWER)
    requests = [r for r in llm.requests if r.metadata.get("purpose") == "question"]
    assert requests
    req = requests[-1]
    assert req.cache_system is True
    assert "Tech Lead" in req.system and "Interview plan" in req.system
    assert plan.active_items[0].topic_name in req.system
    assert req.metadata["topic"] == plan.active_items[0].topic_name
    assert req.metadata["level"] == "3" and req.metadata["hint"] == "climb"
    assert req.messages[-1].role == "user"
    assert "Interviewer instructions" in req.messages[-1].content
    assert GOOD_ANSWER in req.messages[-1].content
    roles = [m.role for m in req.messages]
    assert all(a != b for a, b in pairwise(roles)), "roles alternate"
    assert engine.system_prefix() == req.system, "prefix is stable across turns"


async def test_ladder_time_cap_finishes_ladder(plan: InterviewPlan, make_engine, candidate) -> None:  # type: ignore[no-untyped-def]
    clock = ManualClock()
    engine = make_engine(plan, scores=(0.9,), clock=clock)
    c = candidate(engine, clock)
    await _ready(engine, c)
    ladder = plan.active_items[0].ladders[0]
    clock.advance(int(ladder.minutes * 60_000) + 1000)
    c.t_ms = clock.ms
    turn = await c.says(GOOD_ANSWER)
    assert engine.checkpoint.ladder_index == 1, "time cap closes the ladder instead of climbing"
    assert turn.level == 2


async def test_imperative_setup_sentence_does_not_swallow_the_question(
    plan: InterviewPlan, make_engine, candidate, llm: MockLLM
) -> None:  # type: ignore[no-untyped-def]
    """'Suppose ...' reads as an ask, but when it is the set-up for a real question the
    question must still be spoken (seen live: a follow-up that ended at the scenario)."""
    engine = make_engine(plan, scores=(0.5,))
    c = candidate(engine)
    await _ready(engine, c)
    llm.script_text(
        "Understood, thank you. Suppose a single service generated ten times its usual "
        "volume during an outage, so its partition became hot. How would you handle that?"
    )
    turn = await c.says(GOOD_ANSWER)
    sentences = split_sentences(turn.text)
    assert sentences[-1].endswith("?"), turn.text
    assert "partition became hot" in turn.text
    assert sum(1 for s in sentences if s.endswith("?")) == 1


async def test_redirects_are_capped_per_ladder_then_the_interview_moves_on(
    plan: InterviewPlan, make_engine, candidate
) -> None:  # type: ignore[no-untyped-def]
    engine = make_engine(plan, drift=(DriftLabel.OFF_TOPIC,))
    c = candidate(engine)
    await _ready(engine, c)
    first_ladder = engine.checkpoint.ladder_index
    question = engine._current_question
    t1 = await c.says("Did you see the football at the weekend?")
    t2 = await c.says("And the cricket was on too.")
    assert question in t1.text and question in t2.text
    assert engine.checkpoint.ladder_index == first_ladder
    t3 = await c.says("Anyway, my cat is called Biscuit.")
    assert question not in t3.text, "after two redirects the same question is not repeated"
    assert engine.checkpoint.ladder_index == first_ladder + 1 or engine.checkpoint.item_index > 0
    assert any(f.details.get("moved_on") for f in t3.flags), "the move-on is on the record"
    assert "?" in t3.text or any(is_question(s) for s in split_sentences(t3.text))


async def test_shape_turn_keeps_two_statements_and_last_question() -> None:
    sentences = ["One.", "Two.", "Three.", "First?", "Second?"]
    assert shape_turn(sentences) == ["One.", "Two.", "Second?"]
    assert shape_turn(["Walk me through your design."]) == ["Walk me through your design."]
    assert shape_turn(["A.", "B.", "C."]) == ["A.", "B.", "C."], (
        "with no question the last sentence is the ask"
    )
    assert is_question("Tell me about a time it failed.") and not is_question("Thank you.")
