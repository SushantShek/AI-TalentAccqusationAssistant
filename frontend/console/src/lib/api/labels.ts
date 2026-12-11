import type {
  BandFit,
  ClaimKind,
  Confidence,
  ExperienceBand,
  IdvVerdictKind,
  IntegrityFlagKind,
  OverrideReason,
  Region,
  ReportStatus,
  Role,
  Speaker,
  TopicOrigin,
} from "./types";

export const BAND_LABELS: Record<ExperienceBand, string> = {
  software_engineer: "Software Engineer",
  senior_software_engineer: "Senior Software Engineer",
  tech_lead: "Tech Lead",
  senior_tech_lead: "Senior Tech Lead",
  architect: "Architect",
  senior_architect: "Senior Architect",
};

export const BAND_YEARS: Record<ExperienceBand, string> = {
  software_engineer: "0-3 years",
  senior_software_engineer: "3-7 years",
  tech_lead: "7-11 years",
  senior_tech_lead: "11-15 years",
  architect: "15-19 years",
  senior_architect: "19+ years",
};

export const REGION_LABELS: Record<Region, string> = {
  "ap-south-1": "ap-south-1 (Mumbai)",
  "eu-central-1": "eu-central-1 (Frankfurt)",
  "us-east-1": "us-east-1 (N. Virginia)",
};

export const ROLE_LABELS: Record<Role, string> = {
  recruiter: "Recruiter",
  reviewer: "Reviewer",
  hiring_manager: "Hiring manager",
  admin: "Admin",
  compliance: "Compliance",
  interviewer: "Interviewer",
};

export const BAND_FIT_LABELS: Record<BandFit, string> = {
  at_band: "At band",
  below_band: "Below band",
  above_band: "Above band",
  undetermined: "Undetermined",
};

export const REPORT_STATUS_LABELS: Record<ReportStatus, string> = {
  draft: "Draft",
  in_review: "In review",
  published: "Published",
  blocked: "Blocked",
  incomplete: "Incomplete",
};

export const IDV_VERDICT_LABELS: Record<IdvVerdictKind, string> = {
  pass: "Pass",
  fail: "Fail",
  needs_review: "Needs review",
};

export const INTEGRITY_FLAG_LABELS: Record<IntegrityFlagKind, string> = {
  multiple_faces: "Multiple faces",
  left_frame: "Candidate left frame",
  focus_lost: "Tab or window focus lost",
  second_voice: "Second voice",
  reading_cadence: "Reading cadence",
  lip_sync_mismatch: "Lip-sync mismatch",
  disclosure_blocked: "Disclosure guard triggered",
  off_topic_redirect: "Off-topic redirect",
};

export const INTEGRITY_FLAG_DESCRIPTIONS: Record<IntegrityFlagKind, string> = {
  multiple_faces: "More than one face persisted in the video for at least 5 seconds.",
  left_frame: "No face was detected for at least 10 seconds.",
  focus_lost: "The candidate's browser tab or window lost focus.",
  second_voice: "Audio heuristics suggest a second speaker.",
  reading_cadence: "Speaking rate and pause pattern consistent with reading.",
  lip_sync_mismatch: "Lip movement did not correlate with the speech heard.",
  disclosure_blocked: "The agent's own output was replaced by the disclosure guard.",
  off_topic_redirect: "The agent steered the conversation back to the topic.",
};

export const OVERRIDE_REASON_LABELS: Record<OverrideReason, string> = {
  too_lenient: "Model was too lenient",
  too_strict: "Model was too strict",
  missed_evidence: "Model missed evidence",
  transcript_error: "Transcript error",
  other: "Other",
};

export const TOPIC_ORIGIN_LABELS: Record<TopicOrigin, string> = {
  sheet: "Sheet",
  resume: "Resume",
  both: "Both",
};

export const CONFIDENCE_LABELS: Record<Confidence, string> = {
  low: "Low confidence",
  medium: "Medium confidence",
  high: "High confidence",
};

export const LEVEL_LABELS: Record<number, string> = {
  1: "Recall",
  2: "Apply",
  3: "Analyse",
  4: "Evaluate and extend",
  5: "Next-band probe",
};

export const LEVEL_DESCRIPTIONS: Record<number, string> = {
  1: "Recall: define or name the concept",
  2: "Apply: use it correctly in a standard case and explain why",
  3: "Analyse: compare alternatives, find edge cases, state trade-offs",
  4: "Evaluate and extend: failure modes, scale, cost, evolution, real experience",
  5: "Next-band probe: one question written for the band above",
};

export const SPEAKER_LABELS: Record<Speaker, string> = {
  agent: "Agent",
  candidate: "Candidate",
  system: "System",
};

export const CLAIM_KIND_LABELS: Record<ClaimKind, string> = {
  skill: "Skills",
  project: "Projects",
  role: "Roles held",
  achievement: "Achievements",
};

export function bandLabel(band: string): string {
  return (BAND_LABELS as Record<string, string>)[band] ?? band;
}

export function levelLabel(level: number | null | undefined): string {
  if (level == null) return "No level reached";
  return `Level ${level} - ${LEVEL_LABELS[level] ?? "Unknown"}`;
}
