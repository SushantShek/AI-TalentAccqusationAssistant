"use client";

import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";
import { WifiOff } from "lucide-react";
import { InterviewRoom } from "@/components/room/InterviewRoom";
import type { EndReason } from "@/components/room/types";
import { Banner } from "@/components/ui/Banner";
import { useFocusReporting } from "@/hooks/useFocusReporting";
import { useOnline } from "@/hooks/useOnline";
import {
  ApiError,
  candidateJoinOutSchema,
  getCandidateApi,
  sessionFromJoin,
  type CandidateApi,
  type CandidateJoinOut,
  type InterviewState,
} from "@/lib/api";
import { markJoined } from "@/lib/clock";
import { readJson, storageKeys, writeJson } from "@/lib/storage";
import { ClosingScreen } from "./ClosingScreen";
import { ConsentStep } from "./ConsentStep";
import { DeviceCheckStep } from "./DeviceCheckStep";
import { LinkProblem } from "./LinkProblem";
import { LoadingScreen } from "./LoadingScreen";
import type { DevicePrefs } from "./types";
import { WelcomeStep } from "./WelcomeStep";

type Step = "welcome" | "devices" | "consent" | "room" | "finished";

const CLOSED_STATES: InterviewState[] = ["ended", "grading", "in_review", "published", "aborted"];
const RESUMABLE_STATES: InterviewState[] = ["id_check", "intro", "questioning", "closing"];
const CLOSING_FALLBACK_MS = 90_000;

interface CachedJoin {
  join: CandidateJoinOut;
  joinedAt: number;
}

/**
 * Spends the one-time link once per tab. A reload reuses the cached response (and the same
 * "since joined" clock) and checks whether the interview has since closed.
 */
async function joinWithCache(api: CandidateApi, token: string): Promise<CandidateJoinOut> {
  const cached = readJson<CachedJoin>(storageKeys.join(token));
  if (cached) {
    const parsed = candidateJoinOutSchema.safeParse(cached.join);
    if (parsed.success) {
      markJoined(cached.joinedAt);
      try {
        const status = await api.status(sessionFromJoin(token, parsed.data));
        if (status.state === "closed") return { ...parsed.data, state: "ended" };
      } catch {
        /* status is best effort; fall through with the cached join */
      }
      return parsed.data;
    }
  }
  const out = await api.join(token);
  const joinedAt = Date.now();
  markJoined(joinedAt);
  writeJson(storageKeys.join(token), { join: out, joinedAt } satisfies CachedJoin);
  return out;
}

export function JoinFlow({ token }: { token: string }) {
  const api = getCandidateApi();
  const online = useOnline();
  const [attempt, setAttempt] = useState(0);

  const joinQuery = useQuery({
    queryKey: ["candidate-join", token, attempt],
    queryFn: () => joinWithCache(api, token),
    retry: (count, error) => !(error instanceof ApiError && error.isLinkInvalid) && count < 1,
    staleTime: Infinity,
  });
  const join = joinQuery.data;
  const session = useMemo(() => (join ? sessionFromJoin(token, join) : null), [join, token]);

  const [step, setStep] = useState<Step | null>(null);
  const [returning, setReturning] = useState(false);
  const [prefs, setPrefs] = useState<DevicePrefs | null>(null);
  const [closingMessage, setClosingMessage] = useState<string | null>(null);
  const [endReason, setEndReason] = useState<EndReason | null>(null);

  // Decide where to start once the join response is in.
  useEffect(() => {
    if (!join || step !== null) return;
    if (CLOSED_STATES.includes(join.state)) {
      setStep("finished");
      return;
    }
    const consented = readJson<boolean>(storageKeys.consent(join.interview_id)) === true;
    if (consented && RESUMABLE_STATES.includes(join.state)) setReturning(true);
    setStep("welcome");
  }, [join, step]);

  const reportingActive = step !== null && step !== "finished" && endReason === null;
  const reportEvent = useFocusReporting(session, reportingActive);

  const onClosing = useCallback((message: string | null) => {
    setClosingMessage((current) => current ?? message ?? "");
  }, []);

  const onEnded = useCallback((reason: EndReason) => {
    setEndReason((current) => current ?? reason);
  }, []);

  // Defensive: the room needs device preferences; go back to the check if they are missing.
  useEffect(() => {
    if (step === "room" && prefs === null) setStep("devices");
  }, [step, prefs]);

  // If the agent said goodbye but `ended` never arrives, finish anyway.
  useEffect(() => {
    if (closingMessage === null || endReason !== null) return;
    const timer = setTimeout(() => setEndReason("timeout"), CLOSING_FALLBACK_MS);
    return () => clearTimeout(timer);
  }, [closingMessage, endReason]);

  const submitConsent = useCallback(
    async (consent: { recording: boolean; id_capture: boolean }) => {
      if (!session) return;
      await api.consent(session, consent);
      writeJson(storageKeys.consent(session.interviewId), true);
      setStep("room");
    },
    [api, session],
  );

  // ---- render --------------------------------------------------------------------------

  if (joinQuery.isPending) return <LoadingScreen />;

  if (joinQuery.isError || !join || !session) {
    const error = joinQuery.error;
    if (error instanceof ApiError && error.isLinkInvalid) return <LinkProblem kind="invalid" />;
    const kind = error instanceof ApiError && error.kind === "network" ? "network" : "unknown";
    return <LinkProblem kind={kind} onRetry={() => setAttempt((n) => n + 1)} />;
  }

  if (step === null) return <LoadingScreen />;
  if (step === "finished") return <LinkProblem kind="closed" />;

  const firstName = join.candidate_first_name;

  if (endReason !== null) {
    return (
      <ClosingScreen
        firstName={firstName}
        message={closingMessage || null}
        incomplete={endReason !== "agent" && !closingMessage}
      />
    );
  }

  const offlineNotice =
    !online && step !== "room" ? (
      <div className="mx-auto w-full max-w-3xl px-4 pt-4">
        <Banner tone="danger" live="alert" icon={<WifiOff className="size-5" />}>
          You appear to be offline. Please check your connection.
        </Banner>
      </div>
    ) : null;

  switch (step) {
    case "welcome":
      return (
        <>
          {offlineNotice}
          <WelcomeStep
            firstName={firstName}
            minutesTotal={join.minutes_total}
            recordingNotice={join.recording_notice}
            returning={returning}
            onContinue={() => setStep("devices")}
          />
        </>
      );
    case "devices":
      return (
        <>
          {offlineNotice}
          <DeviceCheckStep
            returning={returning}
            onBack={() => setStep("welcome")}
            onContinue={(nextPrefs) => {
              setPrefs(nextPrefs);
              setStep(returning ? "room" : "consent");
            }}
          />
        </>
      );
    case "consent":
      return (
        <>
          {offlineNotice}
          <ConsentStep onBack={() => setStep("devices")} onSubmit={submitConsent} />
        </>
      );
    case "room":
      if (!prefs) return <LoadingScreen />;
      return (
        <>
          {closingMessage !== null ? (
            <ClosingScreen firstName={firstName} message={closingMessage || null} />
          ) : null}
          {/* Keep the room mounted while the interviewer finishes speaking (audio keeps playing); hide it once the closing text is shown. */}
          <div className={closingMessage !== null ? "hidden" : undefined} inert={closingMessage !== null || undefined}>
            <InterviewRoom
              joinInfo={join}
              session={session}
              prefs={prefs}
              reportEvent={reportEvent}
              onClosing={onClosing}
              onEnded={onEnded}
            />
          </div>
        </>
      );
    default:
      return <LoadingScreen />;
  }
}
