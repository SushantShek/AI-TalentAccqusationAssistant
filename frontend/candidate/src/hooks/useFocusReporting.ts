"use client";

import { useCallback, useEffect, useRef } from "react";
import type { CandidateEventKind, CandidateSession } from "@/lib/api";
import { EventReporter } from "@/lib/events";

/**
 * Posts page visibility, window focus and device-change events to the API while `active`.
 * Returns a `record` function the room can use for device changes it detects itself.
 */
export function useFocusReporting(session: CandidateSession | null, active: boolean) {
  const reporterRef = useRef<EventReporter | null>(null);

  useEffect(() => {
    if (!session || !active) return;
    const reporter = new EventReporter(session);
    reporterRef.current = reporter;

    const onVisibility = () => {
      reporter.record(document.visibilityState === "hidden" ? "visibility_hidden" : "visibility_visible", {
        visibility_state: document.visibilityState,
      });
      if (document.visibilityState === "hidden") reporter.flushNow();
    };
    const onBlur = () => reporter.record("focus_lost");
    const onFocus = () => reporter.record("focus_gained");
    const onPageHide = () => reporter.flushNow();
    const onDeviceChange = () => reporter.record("device_change", { source: "mediadevices" });

    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("blur", onBlur);
    window.addEventListener("focus", onFocus);
    window.addEventListener("pagehide", onPageHide);
    navigator.mediaDevices?.addEventListener?.("devicechange", onDeviceChange);

    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("pagehide", onPageHide);
      navigator.mediaDevices?.removeEventListener?.("devicechange", onDeviceChange);
      reporter.stop();
      if (reporterRef.current === reporter) reporterRef.current = null;
    };
  }, [session, active]);

  return useCallback((kind: CandidateEventKind, details: Record<string, unknown> = {}) => {
    reporterRef.current?.record(kind, details);
  }, []);
}
