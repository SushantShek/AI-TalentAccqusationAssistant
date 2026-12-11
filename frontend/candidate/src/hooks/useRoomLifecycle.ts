"use client";

import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import type { EndReason } from "@/components/room/types";
import type { ProtocolState } from "@/hooks/useInterviewProtocol";
import { getCandidateApi, type CandidateSession } from "@/lib/api";

const STOP_FALLBACK_MS = 20_000;
const STATUS_POLL_MS = 15_000;

interface Options {
  session: CandidateSession;
  protocol: ProtocolState;
  disconnected: boolean;
  onClosing: (message: string | null) => void;
  onEnded: (reason: EndReason) => void;
}

/**
 * Shared end-of-interview plumbing for the live and mock rooms:
 * - surfaces `closing` and `state: ended` to the parent,
 * - polls the status endpoint while disconnected and ends when the room has closed,
 * - gives "End interview" a fallback if the agent never answers `request_stop`.
 */
export function useRoomLifecycle({ session, protocol, disconnected, onClosing, onEnded }: Options) {
  const [ending, setEnding] = useState(false);
  const stopTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const endedRef = useRef(false);
  const closingSent = useRef<string | null>(null);

  useEffect(() => {
    if (protocol.closingMessage !== null && closingSent.current !== protocol.closingMessage) {
      closingSent.current = protocol.closingMessage;
      onClosing(protocol.closingMessage);
    }
  }, [protocol.closingMessage, onClosing]);

  useEffect(() => {
    if (protocol.ended && !endedRef.current) {
      endedRef.current = true;
      if (stopTimer.current) clearTimeout(stopTimer.current);
      onEnded("agent");
    }
  }, [protocol.ended, onEnded]);

  const statusQuery = useQuery({
    queryKey: ["candidate-status", session.interviewId],
    queryFn: () => getCandidateApi().status(session),
    enabled: disconnected && !endedRef.current,
    refetchInterval: disconnected ? STATUS_POLL_MS : false,
    retry: 1,
  });

  useEffect(() => {
    if (statusQuery.data?.state === "closed" && !endedRef.current) {
      endedRef.current = true;
      onEnded("room_closed");
    }
  }, [statusQuery.data, onEnded]);

  const beginStop = useCallback(() => {
    setEnding(true);
    if (stopTimer.current) clearTimeout(stopTimer.current);
    stopTimer.current = setTimeout(() => {
      if (endedRef.current) return;
      endedRef.current = true;
      onClosing(null);
      onEnded("timeout");
    }, STOP_FALLBACK_MS);
  }, [onClosing, onEnded]);

  useEffect(() => {
    return () => {
      if (stopTimer.current) clearTimeout(stopTimer.current);
    };
  }, []);

  return { ending, beginStop };
}
