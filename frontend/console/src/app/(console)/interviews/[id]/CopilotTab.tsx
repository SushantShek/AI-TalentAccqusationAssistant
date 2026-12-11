"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { ArrowRight, BookOpen, CornerDownRight, Mic, MonitorSpeaker, Square } from "lucide-react";
import {
  Alert,
  Badge,
  Button,
  buttonVariants,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  SkeletonText,
  Spinner,
  Textarea,
  cn,
  useToast,
} from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { describeError } from "@/lib/api/client";
import {
  useCopilot,
  useCopilotAnswer,
  useCopilotEnd,
  useCopilotNext,
  useCopilotStart,
  useCopilotTranscribe,
} from "@/lib/api/hooks";
import type { CopilotQuestionOut, CopilotStateOut, InterviewOut } from "@/lib/api/types";

const POST_INTERVIEW = new Set(["ended", "grading", "in_review", "published", "aborted"]);
const RUNNING = new Set(["questioning", "closing"]);

// ---- audio capture: microphone or the Teams window, to 16 kHz PCM16 WAV -------------------

type CaptureSource = "mic" | "screen";

interface Recorder {
  stop: () => Promise<Blob>;
}

async function startCapture(source: CaptureSource): Promise<Recorder> {
  const stream =
    source === "mic"
      ? await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      : await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
  if (stream.getAudioTracks().length === 0) {
    stream.getTracks().forEach((t) => t.stop());
    throw new Error(
      source === "screen"
        ? "No audio was shared. Pick the Teams window or tab and tick “Share audio” (on Windows, “Share system audio”)."
        : "No microphone track was captured.",
    );
  }
  stream.getVideoTracks().forEach((t) => t.stop());
  const context = new AudioContext();
  const input = context.createMediaStreamSource(stream);
  const processor = context.createScriptProcessor(4096, 1, 1);
  const chunks: Float32Array[] = [];
  processor.onaudioprocess = (event) => chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
  input.connect(processor);
  processor.connect(context.destination);
  const sourceRate = context.sampleRate;
  return {
    stop: async () => {
      processor.disconnect();
      input.disconnect();
      stream.getTracks().forEach((t) => t.stop());
      await context.close();
      return encodeWav(downsample(concat(chunks), sourceRate, 16000), 16000);
    },
  };
}

function concat(chunks: Float32Array[]): Float32Array {
  const length = chunks.reduce((n, c) => n + c.length, 0);
  const out = new Float32Array(length);
  let offset = 0;
  for (const c of chunks) {
    out.set(c, offset);
    offset += c.length;
  }
  return out;
}

function downsample(samples: Float32Array, from: number, to: number): Float32Array {
  if (from === to) return samples;
  const ratio = from / to;
  const out = new Float32Array(Math.floor(samples.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(samples.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += samples[j];
    out[i] = end > start ? sum / (end - start) : 0;
  }
  return out;
}

function encodeWav(samples: Float32Array, rate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const write = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i));
  };
  write(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  write(8, "WAVE");
  write(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  write(36, "data");
  view.setUint32(40, samples.length * 2, true);
  let offset = 44;
  for (let i = 0; i < samples.length; i++, offset += 2) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }
  return new Blob([buffer], { type: "audio/wav" });
}

// ---- the tab ---------------------------------------------------------------------------------

export function CopilotTab({ interview }: { interview: InterviewOut }) {
  const copilot = useCopilot(interview.id);
  const start = useCopilotStart(interview.id);
  const next = useCopilotNext(interview.id);
  const answer = useCopilotAnswer(interview.id);
  const end = useCopilotEnd(interview.id);
  const transcribe = useCopilotTranscribe(interview.id);
  const { toast } = useToast();

  const [draft, setDraft] = useState("");
  const [capturing, setCapturing] = useState<CaptureSource | null>(null);
  const [guideOpen, setGuideOpen] = useState(false);
  const recorder = useRef<Recorder | null>(null);
  const [confirmEnd, setConfirmEnd] = useState(false);

  const state = copilot.data;
  const running = state ? RUNNING.has(state.state) : false;
  const finished = state ? POST_INTERVIEW.has(state.state) : false;
  const current = state?.current ?? null;
  const lastExchange = state?.history.length ? state.history[state.history.length - 1] : null;
  const answered = Boolean(lastExchange && lastExchange.answer && current && lastExchange.question.question === current.question);
  const asked = useMemo(() => (state ? state.topics.reduce((n, t) => n + t.asked, 0) : 0), [state]);
  const total = useMemo(() => (state ? state.topics.reduce((n, t) => n + t.questions.length, 0) : 0), [state]);

  useEffect(() => {
    setDraft("");
    setGuideOpen(false);
  }, [current?.question]);

  useEffect(() => () => void recorder.current?.stop().catch(() => undefined), []);

  const fail = (title: string, error: unknown) => toast({ title, description: describeError(error), tone: "danger" });

  const toggleCapture = async (source: CaptureSource) => {
    if (capturing) {
      const rec = recorder.current;
      recorder.current = null;
      setCapturing(null);
      if (!rec) return;
      try {
        const clip = await rec.stop();
        const result = await transcribe.mutateAsync(clip);
        if (!result.text) {
          toast({ title: "Nothing transcribed", description: `The clip was ${Math.round(result.duration_ms / 1000)} s long; try again closer to the speaker.`, tone: "info" });
          return;
        }
        setDraft((d) => (d ? `${d.trim()} ${result.text}` : result.text));
      } catch (error) {
        fail("Transcription failed", error);
      }
      return;
    }
    try {
      recorder.current = await startCapture(source);
      setCapturing(source);
    } catch (error) {
      toast({ title: source === "screen" ? "Teams audio not captured" : "Microphone not available", description: error instanceof Error ? error.message : String(error), tone: "danger" });
    }
  };

  if (copilot.isPending) return <SkeletonText lines={8} />;
  if (copilot.isError) return <ErrorNotice error={copilot.error} onRetry={() => void copilot.refetch()} subject="the copilot" />;
  if (!state) return null;

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
      {/* ---- left: resume and curated topics ---- */}
      <div className="flex flex-col gap-4">
        <Card>
          <CardHeader>
            <CardTitle>Resume claims</CardTitle>
            <CardDescription>What the parser found; the questions verify these.</CardDescription>
          </CardHeader>
          <CardContent>
            {state.resume_summary && <p className="mb-2 text-sm text-fg-muted">{state.resume_summary}</p>}
            {state.resume_claims.length > 0 ? (
              <ul className="flex flex-col gap-2 text-sm">
                {state.resume_claims
                  .filter((c) => c.kind !== "role")
                  .slice(0, 12)
                  .map((c, i) => (
                    <li key={`${c.kind}-${i}`} className="rounded-md border border-border bg-surface-sunken px-2.5 py-1.5">
                      <span className="mr-2 text-xs uppercase tracking-wide text-fg-subtle">{c.kind}</span>
                      {c.text}
                      {c.technologies.length > 0 && <span className="block text-xs text-fg-muted">{c.technologies.join(" · ")}</span>}
                    </li>
                  ))}
              </ul>
            ) : (
              <p className="text-sm text-fg-muted">No parsed resume; the list falls back to the topic sheet.</p>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Curated topics</CardTitle>
            <CardDescription>
              {state.ready ? `${asked} of ${total} questions asked. Pick a topic to jump to it.` : "Building the list from the resume…"}
            </CardDescription>
          </CardHeader>
          <CardContent>
            {!state.ready ? (
              <div className="flex items-center gap-2 text-sm text-fg-muted">
                <Spinner /> Curating questions
              </div>
            ) : (
              <ul className="flex flex-col gap-1.5">
                {state.topics.map((topic) => {
                  const active = current?.topic_id === topic.topic_id;
                  const done = topic.asked >= topic.questions.length;
                  return (
                    <li key={topic.topic_id}>
                      <button
                        type="button"
                        disabled={!running || next.isPending || (done && !active)}
                        onClick={() => next.mutate({ choice: "new_topic", topic_id: topic.topic_id }, { onError: (e) => fail("Could not switch topic", e) })}
                        className={cn(
                          "flex w-full items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-left text-sm transition-colors",
                          active ? "border-accent bg-accent-soft" : "border-border hover:bg-surface-inset",
                          "disabled:cursor-not-allowed disabled:opacity-60",
                        )}
                      >
                        <span className="truncate">{topic.topic_name}</span>
                        <Badge size="sm" tone={done ? "success" : active ? "accent" : "neutral"}>
                          {topic.asked}/{topic.questions.length}
                        </Badge>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      {/* ---- right: the question, the answer, the history ---- */}
      <div className="flex flex-col gap-4">
        {!running && !finished && (
          <Card>
            <CardHeader>
              <CardTitle>Interviewer copilot</CardTitle>
              <CardDescription>
                You ask the questions; this tab hands you one at a time from the candidate&apos;s resume, captures the answers and grades them
                afterwards. Nothing here is visible to the candidate.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              <Alert tone="info" title="Before you start">
                Make sure the candidate has been told the conversation is recorded for review. If the interview is on Teams, keep this tab on
                your own screen; use “Capture Teams audio” and share the Teams window with audio when the candidate answers.
              </Alert>
              <div>
                <Button onClick={() => start.mutate(undefined, { onError: (e) => fail("Could not start", e) })} loading={start.isPending}>
                  Start interview
                </Button>
              </div>
            </CardContent>
          </Card>
        )}

        {running && (
          <Card>
            <CardHeader>
              <div className="flex items-start justify-between gap-3">
                <div>
                  <CardTitle>{current ? current.topic_name : "Ready"}</CardTitle>
                  <CardDescription>
                    {current ? (
                      <>
                        {current.title} · depth L{current.level} · {current.kind === "follow_up" ? "follow-up" : "curated question"}
                      </>
                    ) : (
                      "Choose a topic on the left or take the next one."
                    )}
                  </CardDescription>
                </div>
                {current && <Badge tone="outline">{asked}/{total}</Badge>}
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              {current ? (
                <p className="text-lg font-medium leading-snug">{current.question}</p>
              ) : (
                <EmptyState title="No question yet" description="Take the first curated question to begin." />
              )}

              {current && (current.answer_guide || current.references.length > 0) && (
                <div className="rounded-md border border-border bg-surface-sunken p-3 text-sm">
                  <button type="button" className="flex items-center gap-2 font-medium" onClick={() => setGuideOpen((o) => !o)}>
                    <BookOpen className="h-4 w-4" aria-hidden /> What a strong answer covers {guideOpen ? "(hide)" : "(show)"}
                  </button>
                  {guideOpen && (
                    <div className="mt-2 flex flex-col gap-2">
                      {current.answer_guide && <p className="text-fg-muted">{current.answer_guide}</p>}
                      {current.references.length > 0 && (
                        <ul className="list-disc pl-5 text-xs text-fg-muted">
                          {current.references.map((r) => (
                            <li key={r}>{r}</li>
                          ))}
                        </ul>
                      )}
                      <p className="text-xs text-fg-subtle">For you only. Never read this to the candidate.</p>
                    </div>
                  )}
                </div>
              )}

              <div className="flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  leftIcon={<CornerDownRight className="h-4 w-4" aria-hidden />}
                  disabled={!current || !answered || next.isPending}
                  loading={next.isPending && next.variables?.choice === "follow_up"}
                  onClick={() => next.mutate({ choice: "follow_up" }, { onError: (e) => fail("Could not write a follow-up", e) })}
                >
                  Follow up on this topic
                </Button>
                <Button
                  variant={current ? "outline" : "primary"}
                  leftIcon={<ArrowRight className="h-4 w-4" aria-hidden />}
                  disabled={next.isPending || asked >= total}
                  loading={next.isPending && next.variables?.choice === "new_topic"}
                  onClick={() => next.mutate({ choice: "new_topic" }, { onError: (e) => fail("No more questions", e) })}
                >
                  {current ? "New topic" : "First question"}
                </Button>
                {current && !answered && <span className="self-center text-xs text-fg-muted">Record an answer to unlock the follow-up.</span>}
              </div>

              {current && (
                <div className="flex flex-col gap-2 border-t border-border pt-4">
                  <div className="flex items-center justify-between">
                    <p className="text-sm font-medium">Candidate&apos;s answer</p>
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        variant={capturing === "mic" ? "danger" : "ghost"}
                        leftIcon={capturing === "mic" ? <Square className="h-3.5 w-3.5" aria-hidden /> : <Mic className="h-3.5 w-3.5" aria-hidden />}
                        disabled={(capturing !== null && capturing !== "mic") || transcribe.isPending}
                        onClick={() => void toggleCapture("mic")}
                      >
                        {capturing === "mic" ? "Stop and transcribe" : "Microphone"}
                      </Button>
                      <Button
                        size="sm"
                        variant={capturing === "screen" ? "danger" : "ghost"}
                        leftIcon={capturing === "screen" ? <Square className="h-3.5 w-3.5" aria-hidden /> : <MonitorSpeaker className="h-3.5 w-3.5" aria-hidden />}
                        disabled={(capturing !== null && capturing !== "screen") || transcribe.isPending}
                        onClick={() => void toggleCapture("screen")}
                      >
                        {capturing === "screen" ? "Stop and transcribe" : "Capture Teams audio"}
                      </Button>
                    </div>
                  </div>
                  {capturing && (
                    <p className="flex items-center gap-2 text-xs text-fg-muted">
                      <span className="h-2 w-2 animate-pulse rounded-full bg-danger" aria-hidden /> Listening from the {capturing === "mic" ? "microphone" : "shared window"}. Press
                      stop when the candidate finishes.
                    </p>
                  )}
                  {transcribe.isPending && (
                    <p className="flex items-center gap-2 text-xs text-fg-muted">
                      <Spinner /> Transcribing with {state.stt_provider}…
                    </p>
                  )}
                  <Textarea
                    rows={5}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    placeholder="Type or paste what the candidate said, or capture it above. Edit before recording if the transcript needs fixing."
                  />
                  <div className="flex items-center gap-3">
                    <Button
                      disabled={!draft.trim() || answer.isPending || capturing !== null}
                      loading={answer.isPending}
                      onClick={() =>
                        answer.mutate(
                          { text: draft.trim(), source: transcribe.data?.text && draft.includes(transcribe.data.text) ? "transcribed" : "typed" },
                          { onError: (e) => fail("Could not record the answer", e) },
                        )
                      }
                    >
                      Record answer
                    </Button>
                    {answered && lastExchange?.composite !== null && lastExchange?.composite !== undefined && (
                      <span className="text-xs text-fg-muted">
                        Scored {Math.round(lastExchange.composite * 100)}/100 · next: {lastExchange.action}
                      </span>
                    )}
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        )}

        {(running || finished) && state.history.length > 0 && (
          <Card>
            <CardHeader>
              <CardTitle>This interview so far</CardTitle>
              <CardDescription>{state.history.filter((e) => e.answer).length} answers recorded.</CardDescription>
            </CardHeader>
            <CardContent>
              <ol className="flex flex-col gap-3 text-sm">
                {[...state.history].reverse().map((e, i) => (
                  <li key={`${e.question.ladder_id}-${e.at_ms}-${i}`} className="rounded-md border border-border p-3">
                    <p className="text-xs text-fg-subtle">
                      {e.question.topic_name} · L{e.question.level} · {e.question.kind === "follow_up" ? "follow-up" : "curated"}
                    </p>
                    <p className="font-medium">{e.question.question}</p>
                    {e.answer ? <p className="mt-1 text-fg-muted">{e.answer}</p> : <p className="mt-1 italic text-fg-subtle">No answer recorded.</p>}
                    {e.composite !== null && e.composite !== undefined && (
                      <p className="mt-1 text-xs text-fg-subtle">
                        score {Math.round(e.composite * 100)}/100 · {e.action}
                      </p>
                    )}
                  </li>
                ))}
              </ol>
            </CardContent>
          </Card>
        )}

        {running && (
          <Card>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-6">
              <p className="text-sm text-fg-muted">When the conversation is over, end the interview to grade the answers and draft the report.</p>
              {confirmEnd ? (
                <div className="flex gap-2">
                  <Button variant="ghost" onClick={() => setConfirmEnd(false)}>
                    Keep going
                  </Button>
                  <Button variant="danger" loading={end.isPending} onClick={() => end.mutate(undefined, { onError: (e) => fail("Could not end", e), onSuccess: () => setConfirmEnd(false) })}>
                    End and grade
                  </Button>
                </div>
              ) : (
                <Button variant="outline" onClick={() => setConfirmEnd(true)} disabled={end.isPending}>
                  End interview
                </Button>
              )}
            </CardContent>
          </Card>
        )}

        {finished && (
          <Alert tone="success" title="Interview ended">
            Grading runs in the background; the draft report appears for the reviewer when it is done.{" "}
            {interview.report_id ? (
              <Link href={`/reports/${interview.report_id}`} className={buttonVariants({ variant: "outline", size: "sm" })}>
                Open report
              </Link>
            ) : (
              <span className="text-fg-muted">Check the Transcript tab meanwhile.</span>
            )}
          </Alert>
        )}
      </div>
    </div>
  );
}

export type { CopilotQuestionOut, CopilotStateOut };
