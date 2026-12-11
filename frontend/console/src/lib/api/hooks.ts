"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient, type UseQueryOptions } from "@tanstack/react-query";
import { api, ApiError } from "./client";
import { subscribeLiveStatus, type LiveConnectionInfo } from "./sse";
import type {
  AuditQuery,
  CandidateCreate,
  IdvDecisionIn,
  InterviewCreate,
  LiveStatus,
  OverrideIn,
  PlanPatch,
  RequisitionCreate,
  TopicSheetManual,
  CopilotAnswerIn,
  CopilotNextIn,
  CopilotStateOut,
} from "./types";

export const queryKeys = {
  me: ["me"] as const,
  requisitions: ["requisitions"] as const,
  requisition: (id: string) => ["requisitions", id] as const,
  topicSheets: (id: string) => ["requisitions", id, "topic-sheets"] as const,
  candidates: ["candidates"] as const,
  candidate: (id: string) => ["candidates", id] as const,
  resume: (id: string) => ["candidates", id, "resume"] as const,
  interviews: (requisitionId?: string) => ["interviews", { requisitionId: requisitionId ?? null }] as const,
  interview: (id: string) => ["interviews", id] as const,
  plan: (id: string) => ["interviews", id, "plan"] as const,
  transcript: (id: string) => ["interviews", id, "transcript"] as const,
  idv: (id: string) => ["interviews", id, "idv"] as const,
  interviewReport: (id: string) => ["interviews", id, "report"] as const,
  report: (id: string) => ["reports", id] as const,
  audit: (filters: AuditQuery) => ["audit", filters] as const,
};

type QueryOpts<T> = Omit<UseQueryOptions<T, Error>, "queryKey" | "queryFn">;

// ---- identity ------------------------------------------------------------------------

export function useMe(options?: QueryOpts<Awaited<ReturnType<typeof api.me>>>) {
  return useQuery({ queryKey: queryKeys.me, queryFn: api.me, staleTime: 5 * 60 * 1000, ...options });
}

// ---- requisitions --------------------------------------------------------------------

export function useRequisitions() {
  return useQuery({ queryKey: queryKeys.requisitions, queryFn: api.requisitions.list });
}

export function useRequisition(id: string | undefined) {
  return useQuery({
    queryKey: queryKeys.requisition(id ?? ""),
    queryFn: () => api.requisitions.get(id as string),
    enabled: Boolean(id),
  });
}

export function useCreateRequisition() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: RequisitionCreate) => api.requisitions.create(input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.requisitions }),
  });
}

export function useTopicSheets(requisitionId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.topicSheets(requisitionId ?? ""),
    queryFn: () => api.requisitions.topicSheets(requisitionId as string),
    enabled: Boolean(requisitionId),
  });
}

export function useUploadTopicSheet(requisitionId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: { file: File } | { manual: TopicSheetManual }) =>
      "file" in input
        ? api.requisitions.uploadTopicSheet(requisitionId, input.file)
        : api.requisitions.createTopicSheet(requisitionId, input.manual),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.topicSheets(requisitionId) });
      void qc.invalidateQueries({ queryKey: queryKeys.requisition(requisitionId) });
    },
  });
}

// ---- candidates ----------------------------------------------------------------------

export function useCandidates() {
  return useQuery({ queryKey: queryKeys.candidates, queryFn: api.candidates.list });
}

export function useCandidate(id: string | undefined) {
  return useQuery({
    queryKey: queryKeys.candidate(id ?? ""),
    queryFn: () => api.candidates.get(id as string),
    enabled: Boolean(id),
  });
}

export function useResumeProfile(id: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.resume(id ?? ""),
    queryFn: () => api.candidates.resume(id as string),
    enabled: Boolean(id) && enabled,
    retry: false,
  });
}

export function useCreateCandidate() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ input, resume }: { input: CandidateCreate; resume?: File | null }) =>
      api.candidates.create(input, resume),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.candidates }),
  });
}

// ---- interviews ----------------------------------------------------------------------

export function useInterviews(requisitionId?: string, enabled = true) {
  return useQuery({
    queryKey: queryKeys.interviews(requisitionId),
    queryFn: () => api.interviews.list(requisitionId),
    enabled,
  });
}

export function useInterview(id: string | undefined, options?: { refetchInterval?: number | false }) {
  return useQuery({
    queryKey: queryKeys.interview(id ?? ""),
    queryFn: () => api.interviews.get(id as string),
    enabled: Boolean(id),
    refetchInterval: options?.refetchInterval ?? false,
  });
}

export function useCreateInterview() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: InterviewCreate) => api.interviews.create(input),
    onSuccess: (created) => {
      void qc.invalidateQueries({ queryKey: queryKeys.interviews(created.requisition_id) });
      void qc.invalidateQueries({ queryKey: queryKeys.interviews() });
      void qc.invalidateQueries({ queryKey: queryKeys.requisition(created.requisition_id) });
      void qc.invalidateQueries({ queryKey: queryKeys.requisitions });
    },
  });
}

export function useJoinLink() {
  return useMutation({ mutationFn: (interviewId: string) => api.interviews.joinLink(interviewId) });
}

export function useAbortInterview() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (interviewId: string) => api.interviews.abort(interviewId),
    onSuccess: (_result, interviewId) => {
      void qc.invalidateQueries({ queryKey: queryKeys.interview(interviewId) });
      void qc.invalidateQueries({ queryKey: ["interviews"] });
    },
  });
}

export function usePlan(interviewId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.plan(interviewId ?? ""),
    queryFn: () => api.interviews.plan.get(interviewId as string),
    enabled: Boolean(interviewId),
    retry: false,
  });
}

export function useGeneratePlan(interviewId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.interviews.plan.generate(interviewId),
    onSuccess: (plan) => qc.setQueryData(queryKeys.plan(interviewId), plan),
  });
}

export function usePatchPlan(interviewId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: PlanPatch) => api.interviews.plan.patch(interviewId, patch),
    onSuccess: (plan) => qc.setQueryData(queryKeys.plan(interviewId), plan),
  });
}

export function useTranscript(interviewId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.transcript(interviewId ?? ""),
    queryFn: () => api.interviews.transcript(interviewId as string),
    enabled: Boolean(interviewId) && enabled,
  });
}

export function useRecordingUrl() {
  return useMutation({ mutationFn: (interviewId: string) => api.interviews.recordingUrl(interviewId) });
}

export function useIdv(interviewId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.idv(interviewId ?? ""),
    queryFn: () => api.interviews.idv(interviewId as string),
    enabled: Boolean(interviewId) && enabled,
    retry: false,
  });
}

export function useIdvDecision(interviewId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: IdvDecisionIn) => api.interviews.idvDecision(interviewId, input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.idv(interviewId) });
      void qc.invalidateQueries({ queryKey: queryKeys.interviewReport(interviewId) });
      void qc.invalidateQueries({ queryKey: ["reports"] });
    },
  });
}

export function useInterviewReport(interviewId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: queryKeys.interviewReport(interviewId ?? ""),
    queryFn: () => api.interviews.report(interviewId as string),
    enabled: Boolean(interviewId) && enabled,
    retry: false,
  });
}

// ---- reports -------------------------------------------------------------------------

export function useCopilot(interviewId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ["copilot", interviewId],
    queryFn: () => api.interviews.copilot.get(interviewId as string),
    enabled: Boolean(interviewId) && enabled,
    refetchInterval: (query) => (query.state.data && !query.state.data.ready ? 4000 : false),
  });
}

function useCopilotMutation<TInput>(interviewId: string, run: (id: string, input: TInput) => Promise<CopilotStateOut>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: TInput) => run(interviewId, input),
    onSuccess: (state) => {
      qc.setQueryData(["copilot", interviewId], state);
      void qc.invalidateQueries({ queryKey: queryKeys.interview(interviewId) });
      void qc.invalidateQueries({ queryKey: queryKeys.transcript(interviewId) });
    },
  });
}

export function useCopilotStart(interviewId: string) {
  return useCopilotMutation<void>(interviewId, (id) => api.interviews.copilot.start(id));
}

export function useCopilotNext(interviewId: string) {
  return useCopilotMutation<CopilotNextIn>(interviewId, (id, input) => api.interviews.copilot.next(id, input));
}

export function useCopilotAnswer(interviewId: string) {
  return useCopilotMutation<CopilotAnswerIn>(interviewId, (id, input) => api.interviews.copilot.answer(id, input));
}

export function useCopilotEnd(interviewId: string) {
  return useCopilotMutation<void>(interviewId, (id) => api.interviews.copilot.end(id));
}

export function useCopilotTranscribe(interviewId: string) {
  return useMutation({ mutationFn: (clip: Blob) => api.interviews.copilot.transcribe(interviewId, clip) });
}

export function useReport(reportId: string | undefined) {
  return useQuery({
    queryKey: queryKeys.report(reportId ?? ""),
    queryFn: () => api.reports.get(reportId as string),
    enabled: Boolean(reportId),
  });
}

export function useOverride(reportId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: OverrideIn) => api.reports.override(reportId, input),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.report(reportId) }),
  });
}

export function usePublish(reportId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.reports.publish(reportId),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.report(reportId) });
      void qc.invalidateQueries({ queryKey: ["interviews"] });
    },
  });
}

// ---- audit ---------------------------------------------------------------------------

export function useAudit(filters: AuditQuery, enabled = true) {
  return useQuery({
    queryKey: queryKeys.audit(filters),
    queryFn: () => api.audit.list(filters),
    enabled,
  });
}

// ---- live status (SSE) ---------------------------------------------------------------

export interface LiveStatusHook {
  status: LiveStatus | null;
  connection: LiveConnectionInfo;
}

const IDLE: LiveConnectionInfo = { state: "closed", attempt: 0, error: null, retryInMs: null };

/** Subscribe to the live status stream for an interview while `enabled`. */
export function useLiveStatus(interviewId: string | undefined, enabled: boolean): LiveStatusHook {
  const [status, setStatus] = useState<LiveStatus | null>(null);
  const [connection, setConnection] = useState<LiveConnectionInfo>(IDLE);
  const qc = useQueryClient();
  const lastStateRef = useRef<string | null>(null);

  useEffect(() => {
    if (!interviewId || !enabled) {
      setConnection(IDLE);
      return;
    }
    const subscription = subscribeLiveStatus(api.interviews.liveUrl(interviewId), {
      onStatus: (next) => {
        setStatus(next);
        if (lastStateRef.current && lastStateRef.current !== next.state) {
          // State changed: the interview record is stale.
          void qc.invalidateQueries({ queryKey: queryKeys.interview(interviewId) });
        }
        lastStateRef.current = next.state;
      },
      onConnection: setConnection,
    });
    return () => subscription.close();
  }, [interviewId, enabled, qc]);

  return { status, connection };
}

export { ApiError };
