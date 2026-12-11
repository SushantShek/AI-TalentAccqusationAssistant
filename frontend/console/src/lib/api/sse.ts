/**
 * Server-sent events over fetch (so auth headers can be attached), with reconnect and backoff.
 * The live endpoint emits `status` events whose data is a LiveStatus JSON document.
 */

import { getAuthHeaders, notifyUnauthorized } from "../auth/session";
import { ApiError, NetworkError } from "./client";
import type { LiveStatus } from "./types";

export type LiveConnectionState = "connecting" | "open" | "reconnecting" | "closed";

export interface LiveConnectionInfo {
  state: LiveConnectionState;
  attempt: number;
  error: Error | null;
  /** Milliseconds until the next reconnect attempt, when reconnecting. */
  retryInMs: number | null;
}

export interface LiveHandlers {
  onStatus: (status: LiveStatus) => void;
  onConnection: (info: LiveConnectionInfo) => void;
}

export interface LiveSubscription {
  close: () => void;
}

const TERMINAL_STATES = new Set(["ended", "grading", "in_review", "published", "aborted"]);
const MAX_BACKOFF_MS = 30_000;

function backoffMs(attempt: number): number {
  const base = Math.min(MAX_BACKOFF_MS, 1000 * 2 ** Math.min(attempt, 5));
  return Math.round(base * (0.8 + Math.random() * 0.4));
}

interface SseEvent {
  event: string;
  data: string;
}

/** Incremental parser for the text/event-stream format. */
function createSseParser(onEvent: (event: SseEvent) => void) {
  let buffer = "";
  let eventName = "";
  let dataLines: string[] = [];

  const flush = () => {
    if (dataLines.length > 0) onEvent({ event: eventName || "message", data: dataLines.join("\n") });
    eventName = "";
    dataLines = [];
  };

  return (chunk: string, done = false) => {
    buffer += chunk;
    let index: number;
    while ((index = buffer.search(/\r\n|\n|\r/)) >= 0) {
      const line = buffer.slice(0, index);
      buffer = buffer.slice(index + (buffer[index] === "\r" && buffer[index + 1] === "\n" ? 2 : 1));
      if (line === "") {
        flush();
      } else if (line.startsWith(":")) {
        // comment / keep-alive
      } else {
        const colon = line.indexOf(":");
        const field = colon === -1 ? line : line.slice(0, colon);
        let value = colon === -1 ? "" : line.slice(colon + 1);
        if (value.startsWith(" ")) value = value.slice(1);
        if (field === "event") eventName = value;
        else if (field === "data") dataLines.push(value);
      }
    }
    if (done) flush();
  };
}

export function subscribeLiveStatus(url: string, handlers: LiveHandlers): LiveSubscription {
  let closed = false;
  let attempt = 0;
  let controller: AbortController | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let lastState: string | null = null;

  const emit = (state: LiveConnectionState, error: Error | null = null, retryInMs: number | null = null) => {
    if (!closed) handlers.onConnection({ state, attempt, error, retryInMs });
  };

  const scheduleReconnect = (error: Error | null) => {
    if (closed) return;
    const delay = backoffMs(attempt);
    attempt += 1;
    emit("reconnecting", error, delay);
    retryTimer = setTimeout(connect, delay);
  };

  const connect = async () => {
    if (closed) return;
    controller = new AbortController();
    emit(attempt === 0 ? "connecting" : "reconnecting", null, null);

    let res: Response;
    try {
      const authHeaders = await getAuthHeaders();
      res = await fetch(url, {
        headers: { Accept: "text/event-stream", ...authHeaders },
        signal: controller.signal,
        cache: "no-store",
      });
    } catch {
      if (closed) return;
      scheduleReconnect(new NetworkError());
      return;
    }

    if (!res.ok || !res.body) {
      const payload = await res.text().catch(() => "");
      let detail: unknown = payload;
      try {
        detail = (JSON.parse(payload) as { detail?: unknown }).detail ?? payload;
      } catch {
        // plain text
      }
      const error = new ApiError(res.status, detail, url);
      if (res.status === 401) notifyUnauthorized();
      if (res.status === 401 || res.status === 403 || res.status === 404) {
        // Not transient: stop here and surface the error.
        closed = true;
        handlers.onConnection({ state: "closed", attempt, error, retryInMs: null });
        return;
      }
      scheduleReconnect(error);
      return;
    }

    attempt = 0;
    emit("open");

    const parser = createSseParser(({ event, data }) => {
      if (event !== "status" && event !== "message") return;
      try {
        const status = JSON.parse(data) as LiveStatus;
        lastState = status.state;
        if (!closed) handlers.onStatus(status);
      } catch {
        // ignore malformed frames
      }
    });

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        parser(decoder.decode(value, { stream: true }));
      }
      parser(decoder.decode(), true);
    } catch (error) {
      if (closed) return;
      scheduleReconnect(error instanceof Error ? error : new NetworkError());
      return;
    }

    if (closed) return;
    if (lastState && TERMINAL_STATES.has(lastState)) {
      closed = true;
      handlers.onConnection({ state: "closed", attempt, error: null, retryInMs: null });
      return;
    }
    scheduleReconnect(null);
  };

  void connect();

  return {
    close: () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      controller?.abort();
    },
  };
}
