# @interview/candidate

The candidate room: the page a candidate opens from their one-time join link. Next.js 15
(App Router), React 19, Tailwind 4, LiveKit. Runs on <http://localhost:3001>.

## What it does

`/join/[token]` walks the candidate through:

1. **Welcome**: what will happen, how long it takes, the recording notice.
2. **Device check**: camera preview, microphone level meter, speaker test tone, device
   pickers, a round-trip check against the API's `/healthz`. If the microphone cannot be
   used the candidate can continue and type their answers.
3. **Consent**: two explicit confirmations (recording, ID capture), posted to the API.
4. **Room**: a LiveKit room with the AI interviewer. Live captions, the interviewer's
   current text (also announced to screen readers), mute/camera controls, "Repeat the
   question", "I need a moment", a typing fallback, and "End interview". The ID check is a
   guided overlay driven by the agent.
5. **Closing**: the interviewer's goodbye text and generic next steps.

Browser focus and visibility changes are posted to the API (never shown to the candidate).
The UI never shows anything evaluative: no grades, scores, topics, flags or timings.

The data-channel protocol with the agent is in `docs/PROTOCOL.md` and implemented in
`src/lib/protocol.ts` (topic `interview`, reliable, JSON with `type` and `at_ms`).

## Environment variables

All are public (`NEXT_PUBLIC_*`) and inlined at build time.

| Variable | Default | Purpose |
| --- | --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` | `http://localhost:8000` | Candidate API base (`/candidate/v1/...`, `/healthz`). |
| `NEXT_PUBLIC_LIVEKIT_URL` | *(empty)* | Fallback LiveKit URL, used only when the join response has no `livekit_url`. |
| `NEXT_PUBLIC_MOCK_ROOM` | *(unset)* | Set to `1` to fake the API and play a scripted agent with no backend or LiveKit. |

After `POST /candidate/v1/join`, requests carry `Authorization: Bearer <token>` where the
token is the join response's `session_token` when present, otherwise the join-link token.

## Run

From `frontend/`:

```sh
pnpm install
pnpm --filter @interview/candidate dev        # http://localhost:3001
pnpm --filter @interview/candidate lint
pnpm --filter @interview/candidate build
```

Or from the repository root: `make candidate`.

### Mock mode (no backend)

```sh
NEXT_PUBLIC_MOCK_ROOM=1 pnpm --filter @interview/candidate dev
```

Then open <http://localhost:3001/join/demo>. The scripted agent runs the ID check, an intro,
three questions (one in typed mode), and the closing. Special tokens: `/join/expired`
simulates a spent link, `/join/offline` a network failure. "Simulate connection drop" in the
room exercises the reconnect banners. Mock code lives only in `src/lib/mock/` and
`src/components/room/MockRoom.tsx`.

## Layout

```
src/
  app/                 layout, landing page, join/[token]
  components/
    flow/              Welcome, DeviceCheck, Consent, Closing, JoinFlow orchestrator
    room/              LiveRoom (LiveKit), MockRoom, RoomView and its panels
    ui/                small self-contained primitives (Button, Banner, Checkbox, ...)
  hooks/               protocol reducer, device check, focus reporting, lifecycle
  lib/                 api client, protocol codec, event reporter, clock, storage, mock/
```
