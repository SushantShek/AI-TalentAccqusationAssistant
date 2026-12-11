/**
 * Focus / visibility / device-change reporter.
 * Events are queued, drained in order with retry and back-off, and flushed with `keepalive`
 * when the page is hidden or unloading. Nothing here is ever shown to the candidate.
 */

import { getCandidateApi, type CandidateEventIn, type CandidateSession, ApiError } from "./api";
import { sinceJoinedMs } from "./clock";

const FLUSH_DELAY_MS = 1500;
const MAX_QUEUE = 200;
const MAX_BACKOFF_MS = 30_000;

export class EventReporter {
  private queue: CandidateEventIn[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  private draining = false;
  private backoffMs = 1000;
  private stopped = false;

  constructor(private readonly session: CandidateSession) {}

  record(kind: CandidateEventIn["kind"], details: Record<string, unknown> = {}): void {
    if (this.stopped) return;
    if (this.queue.length >= MAX_QUEUE) this.queue.shift();
    this.queue.push({ kind, at_ms: sinceJoinedMs(), details });
    this.schedule(FLUSH_DELAY_MS);
  }

  /** Best-effort synchronous-ish flush for pagehide: fires requests with keepalive. */
  flushNow(): void {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    const pending = this.queue;
    this.queue = [];
    const api = getCandidateApi();
    for (const event of pending) {
      void api.event(this.session, event, { keepalive: true }).catch(() => {
        /* nothing else we can do during unload */
      });
    }
  }

  stop(): void {
    this.stopped = true;
    this.flushNow();
  }

  private schedule(delay: number): void {
    if (this.timer || this.draining) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.drain();
    }, delay);
  }

  private async drain(): Promise<void> {
    if (this.draining) return;
    this.draining = true;
    const api = getCandidateApi();
    try {
      while (this.queue.length > 0 && !this.stopped) {
        const next = this.queue[0];
        try {
          await api.event(this.session, next);
          this.queue.shift();
          this.backoffMs = 1000;
        } catch (error) {
          // A rejected event (4xx other than 429) will never succeed: drop it rather than block the queue.
          if (error instanceof ApiError && error.kind === "http" && error.status !== 429 && error.status < 500) {
            this.queue.shift();
            continue;
          }
          this.draining = false;
          this.schedule(this.backoffMs);
          this.backoffMs = Math.min(this.backoffMs * 2, MAX_BACKOFF_MS);
          return;
        }
      }
    } finally {
      this.draining = false;
    }
  }
}
