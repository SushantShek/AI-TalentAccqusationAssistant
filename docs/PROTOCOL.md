# Room data-channel protocol (candidate app <-> voice agent)

Both sides publish JSON on the LiveKit data channel, topic `interview`, reliable delivery.
Every message has `type` and `at_ms` (milliseconds since the candidate joined). Unknown
types are ignored. Nothing in these messages may carry internal information (grades,
levels, topic weights, flags, rubric).

## Agent -> candidate

| type | fields | meaning |
| --- | --- | --- |
| `state` | `state` (lobby, id_check, intro, questioning, closing, ended) | UI phase change |
| `caption` | `speaker` (agent, candidate), `text`, `final` (bool), `segment_id` | live captions; non-final captions are replaced by the next with the same `segment_id` |
| `agent_text` | `text` | full text of the agent's turn (for the text fallback and accessibility) |
| `audio_mode` | `mode` (`browser`, `livekit`) | tells the app whether to read agent text aloud in the browser or play LiveKit audio |
| `id_capture` | `phase` (start, hold_still, captured, retry, done, skipped), `hint` (string) | drives the ID overlay; `hint` is spoken and shown |
| `nudge` | `text` | gentle prompt after silence |
| `fallback` | `mode` (voice, text) | agent asks the app to switch input mode (e.g. STT outage) |
| `closing` | `message` | friendly closing text to show on the end screen |

## Candidate -> agent

| type | fields | meaning |
| --- | --- | --- |
| `candidate_text` | `text` | typed answer (text fallback); treated exactly like a final transcript |
| `request_repeat` | - | repeat the current question |
| `request_pause` | - | candidate asks for a moment; agent acknowledges and waits |
| `request_stop` | - | candidate wants to end; agent moves to closing |
| `device` | `camera` (bool), `microphone` (bool) | device availability changes |
| `id_frame` | `frame_b64` (JPEG), `kind` (id, selfie) | optional: app-side capture when the agent cannot read the video track |

Browser focus and visibility events are **not** sent on the data channel; the candidate
app posts them to `POST /candidate/v1/interviews/{id}/events` so they are audited even if
the room is down.

## Participant identities

- Candidate: `candidate-<interview_id>` (LiveKit token issued by `POST /candidate/v1/join`).
- Agent: `agent-<interview_id>`.
- Room name: `interview-<interview_id>`.
