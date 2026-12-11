import type { MeOut, Role } from "./api/types";

/**
 * UI affordances derived from the caller's roles (docs/AUTHZ.md). The API is the authority:
 * every call still handles 403, these only decide what to show.
 */

export function hasRole(me: MeOut | null | undefined, ...roles: Role[]): boolean {
  if (!me) return false;
  return roles.some((role) => me.roles.includes(role));
}

export function hasClearance(me: MeOut | null | undefined, clearance: "pii" | "idv"): boolean {
  return Boolean(me?.clearances.includes(clearance));
}

export const can = {
  createRequisition: (me?: MeOut | null) => hasRole(me, "recruiter"),
  uploadTopicSheet: (me?: MeOut | null) => hasRole(me, "recruiter"),
  createCandidate: (me?: MeOut | null) => hasRole(me, "recruiter"),
  scheduleInterview: (me?: MeOut | null) => hasRole(me, "recruiter"),
  editPlan: (me?: MeOut | null) => hasRole(me, "recruiter"),
  abortInterview: (me?: MeOut | null) => hasRole(me, "recruiter"),
  readLive: (me?: MeOut | null) => hasRole(me, "recruiter"),
  decideIdv: (me?: MeOut | null) => hasRole(me, "recruiter", "reviewer"),
  readIdv: (me?: MeOut | null) => hasRole(me, "recruiter", "reviewer", "compliance"),
  override: (me?: MeOut | null) => hasRole(me, "reviewer"),
  publish: (me?: MeOut | null) => hasRole(me, "reviewer"),
  readDraftReport: (me?: MeOut | null) => hasRole(me, "reviewer"),
  viewAudit: (me?: MeOut | null) => hasRole(me, "compliance"),
  viewCandidates: (me?: MeOut | null) => hasRole(me, "recruiter", "admin"),
  runCopilot: (me?: MeOut | null) => hasRole(me, "interviewer", "recruiter"),
};
