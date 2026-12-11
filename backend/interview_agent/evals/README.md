# Golden-set grading eval

Measures how closely the post-interview grader agrees with human reviewers (DESIGN §16).

```bash
make eval        # offline replay, gated -- also runs inside pytest (tests/core/test_golden_eval.py)
make eval-live   # real grading model; needs LLM_PROVIDER=anthropic + ANTHROPIC_API_KEY
python -m interview_agent.evals.runner --mode live --record      # store real outputs in the cases
python -m interview_agent.evals.runner --mode live --json new.json --baseline old.json   # diff per case
```

## What each mode tells you

| mode | model called? | catches |
| --- | --- | --- |
| `replay` | no | regressions in parsing, clamping, roll-up, grade mapping (everything in `core/grading.py` around the model) |
| `live` | yes | prompt, model and rubric changes. **This is the run that matters for quality.** |

Replay results are only as real as `reference_model_output`. Cases ship with
`reference_source: "hand_authored"` outputs, so a green replay says nothing about model
quality. Run `--mode live --record` once with real credentials to replace them with
recorded outputs (`reference_source: "recorded"`).

## Golden case (`golden/*.json`)

`id`, `band`, `topic`, `ladders`, `segments` (agent/candidate turns), `human_grade` (the
label), `tags`, optional `reference_model_output`, optional `known_issue`.

* Labels must come from reviewers, not from the model. The seed cases are authored by
  hand and should be replaced or extended with reviewer-labelled interviews (redacted),
  especially override cases from the calibration job. Aim for 10+ per band.
* `known_issue` documents a case where the grader's current behaviour disagrees with the
  human label. It is reported but excluded from the gate, and the run tells you when it
  starts passing so the marker can go.

## Stability

The live grader is not fully deterministic even at temperature 0. `--repeats N` runs every
case N times (live mode), reports the most common grade as the case's grade, and adds
per-case stability (share of runs that agree) plus a list of cases whose grade flipped.
Use it before trusting any single-run difference between two prompt versions. Add
`min_stability` to `thresholds.json` once you have a baseline. Cost scales with N.

## Metrics and gate

Exact and within-one agreement, mean absolute error, signed bias (positive = lenient),
off-by-two-or-more count, Not-enough-evidence agreement and a confusion matrix, overall and
per band and tag. Thresholds are in `thresholds.json`; set them from a live baseline once
one exists. They are placeholders chosen for the seed set.
