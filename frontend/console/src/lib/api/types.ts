/**
 * Wire types mirroring backend/interview_agent/api/schemas.py (and the domain enums in
 * core/levels.py and core/models.py). Field names are snake_case on the wire and stay so here.
 * UUIDs and datetimes are strings.
 */

// ---- enums ---------------------------------------------------------------------------

export type ExperienceBand =
  | "software_engineer"
  | "senior_software_engineer"
  | "tech_lead"
  | "senior_tech_lead"
  | "architect"
  | "senior_architect";

export type Grade = "beginner" | "intermediate" | "high_intermediate" | "advanced" | "not_enough_evidence";

export type Confidence = "low" | "medium" | "high";

export type InterviewState =
  | "scheduled"
  | "lobby"
  | "id_check"
  | "intro"
  | "questioning"
  | "closing"
  | "ended"
  | "grading"
  | "in_review"
  | "published"
  | "aborted";

export type ReportStatus = "draft" | "in_review" | "published" | "blocked" | "incomplete";

export type BandFit = "at_band" | "below_band" | "above_band" | "undetermined";

export type IdvVerdictKind = "pass" | "fail" | "needs_review";

export type IntegrityFlagKind =
  | "multiple_faces"
  | "left_frame"
  | "focus_lost"
  | "second_voice"
  | "reading_cadence"
  | "lip_sync_mismatch"
  | "disclosure_blocked"
  | "off_topic_redirect";

export type Role = "recruiter" | "reviewer" | "hiring_manager" | "interviewer" | "admin" | "compliance";

export type Region = "ap-south-1" | "eu-central-1" | "us-east-1";

export type RequisitionStatus = "open" | "closed";

export type TopicOrigin = "sheet" | "resume" | "both";

export type Speaker = "agent" | "candidate" | "system";

export type Clearance = "pii" | "idv";

export type OverrideReason = "too_lenient" | "too_strict" | "missed_evidence" | "transcript_error" | "other";

export type GradeSource = "live" | "post";

export type ClaimKind = "skill" | "project" | "role" | "achievement";

export type ReviewerDecision = "confirmed" | "rejected";

export type AuditDecision = "allow" | "deny" | "n/a";

export const EXPERIENCE_BANDS: readonly ExperienceBand[] = [
  "software_engineer",
  "senior_software_engineer",
  "tech_lead",
  "senior_tech_lead",
  "architect",
  "senior_architect",
];

export const REGIONS: readonly Region[] = ["ap-south-1", "eu-central-1", "us-east-1"];

export const ROLES: readonly Role[] = ["recruiter", "reviewer", "hiring_manager", "admin", "compliance"];

export const GRADES: readonly Grade[] = [
  "beginner",
  "intermediate",
  "high_intermediate",
  "advanced",
  "not_enough_evidence",
];

export const OVERRIDE_REASONS: readonly OverrideReason[] = [
  "too_lenient",
  "too_strict",
  "missed_evidence",
  "transcript_error",
  "other",
];

export const INTEGRITY_FLAG_KINDS: readonly IntegrityFlagKind[] = [
  "multiple_faces",
  "left_frame",
  "focus_lost",
  "second_voice",
  "reading_cadence",
  "lip_sync_mismatch",
  "disclosure_blocked",
  "off_topic_redirect",
];

// ---- requisitions and topic sheets ---------------------------------------------------

export interface RequisitionCreate {
  title: string;
  band: ExperienceBand;
  business_unit: string;
  region: Region;
  closing_script?: string | null;
}

export interface RequisitionOut {
  id: string;
  title: string;
  band: ExperienceBand;
  business_unit: string;
  region: Region;
  status: RequisitionStatus;
  owner_id: string | null;
  closing_script: string;
  created_at: string;
  active_topic_sheet_id: string | null;
  interview_count: number;
}

export interface Topic {
  id: string;
  name: string;
  subtopics: string[];
  weight: number;
  must_cover: boolean;
  target_depth: number;
  band_notes: string | null;
}

export interface TopicSheetOut {
  id: string;
  requisition_id: string;
  version: number;
  topics: Topic[];
  source_file_key: string | null;
  source_format: "csv" | "json" | "docx" | "manual";
  parsed_at: string;
}

export interface TopicSheetManual {
  topics: Array<Partial<Topic> & { name: string }>;
}

// ---- candidates ----------------------------------------------------------------------

export interface CandidateCreate {
  region: Region;
  full_name: string;
  email: string;
  phone?: string | null;
  stated_years?: number | null;
}

export interface CandidateOut {
  id: string;
  region: Region;
  full_name: string;
  email: string;
  phone: string | null;
  resume_file_key: string | null;
  stated_years: number | null;
  created_at: string;
  resume_parsed: boolean;
}

export interface ResumeClaim {
  id: string;
  kind: ClaimKind;
  text: string;
  evidence: string;
  years: number | null;
  technologies: string[];
}

export interface ResumeProfileOut {
  candidate_id: string;
  stated_years: number | null;
  claims: ResumeClaim[];
  summary: string;
  parsed_at: string;
}

// ---- interviewer copilot -------------------------------------------------------------

export interface CopilotQuestionOut {
  ladder_id: string;
  topic_id: string;
  topic_name: string;
  title: string;
  question: string;
  level: number;
  kind: "seed" | "follow_up";
  answer_guide: string | null;
  references: string[];
}

export interface CopilotTopicOut {
  topic_id: string;
  topic_name: string;
  origin: TopicOrigin;
  claims: string[];
  questions: CopilotQuestionOut[];
  asked: number;
}

export interface CopilotExchangeOut {
  question: CopilotQuestionOut;
  answer: string | null;
  composite: number | null;
  action: string | null;
  at_ms: number;
}

export interface CopilotResumeClaimOut {
  kind: string;
  text: string;
  technologies: string[];
  years: number | null;
}

export interface CopilotStateOut {
  interview_id: string;
  interview_mode: "copilot";
  state: InterviewState;
  ready: boolean;
  candidate_name: string;
  resume_summary: string;
  resume_claims: CopilotResumeClaimOut[];
  topics: CopilotTopicOut[];
  current: CopilotQuestionOut | null;
  awaiting_answer: boolean;
  history: CopilotExchangeOut[];
  stt_provider: string;
}

export interface CopilotNextIn {
  choice: "follow_up" | "new_topic";
  topic_id?: string;
}

export interface CopilotAnswerIn {
  text: string;
  source?: "typed" | "transcribed";
}

export interface CopilotTranscriptOut {
  text: string;
  confidence: number | null;
  duration_ms: number;
  provider: string;
}

// ---- interviews ----------------------------------------------------------------------

/** Which interviewer runs the room: the fixed question bank or the adaptive topic-sheet plan. */
export type InterviewMode = "question_bank" | "plan" | "copilot";

export const INTERVIEW_MODE_LABELS: Record<InterviewMode, string> = {
  question_bank: "Question bank",
  plan: "Adaptive plan",
  copilot: "Interviewer copilot",
};

export interface InterviewCreate {
  requisition_id: string;
  candidate_id: string;
  scheduled_at: string;
  language?: string;
  /** Omitted = the deployment default (INTERVIEW_MODE). */
  interview_mode?: InterviewMode;
}

export interface InterviewOut {
  id: string;
  requisition_id: string;
  candidate_id: string;
  topic_sheet_id: string;
  region: Region;
  band: ExperienceBand;
  scheduled_at: string;
  state: InterviewState;
  room_name: string | null;
  started_at: string | null;
  ended_at: string | null;
  language: string;
  /** null on interviews scheduled before the mode existed: they follow the deployment default. */
  interview_mode: InterviewMode | null;
  created_at: string;
  candidate_name: string | null;
  requisition_title: string | null;
  /** Only present on creation / reissue. */
  join_url: string | null;
  report_id: string | null;
}

export interface JoinLinkOut {
  interview_id: string;
  join_url: string;
  expires_at: string;
}

export interface Ladder {
  id: string;
  topic_id: string;
  title: string;
  starting_level: number;
  max_level: number;
  seed_question: string;
  context: string | null;
  minutes: number;
  next_band_probe: string | null;
}

export interface PlanItem {
  topic_id: string;
  topic_name: string;
  origin: TopicOrigin;
  must_cover: boolean;
  weight: number;
  target_depth: number;
  minutes: number;
  order: number;
  ladders: Ladder[];
  resume_claim_ids: string[];
  pinned: boolean;
  excluded: boolean;
  cut_for_time: boolean;
}

export interface PlanOut {
  id: string;
  interview_id: string;
  version: number;
  band: ExperienceBand;
  minutes_total: number;
  minutes_questioning: number;
  items: PlanItem[];
  band_mismatch_note: string | null;
  generated_at: string;
  generated_by: string;
}

export interface PlanPatch {
  pin_topic_ids?: string[];
  exclude_topic_ids?: string[];
  include_topic_ids?: string[];
}

export interface IntegrityFlag {
  id: string;
  interview_id: string;
  kind: IntegrityFlagKind;
  start_ms: number;
  end_ms: number;
  confidence: number;
  details: Record<string, unknown>;
  created_at: string;
}

export interface LiveStatus {
  interview_id: string;
  state: InterviewState;
  elapsed_ms: number;
  current_topic: string | null;
  current_level: number | null;
  topics_done: number;
  topics_total: number;
  flags: IntegrityFlag[];
  last_agent_text: string | null;
  updated_at: string;
}

export interface TranscriptSegment {
  id: string;
  interview_id: string;
  speaker: Speaker;
  text: string;
  start_ms: number;
  end_ms: number;
  interrupted: boolean;
  stt_confidence: number | null;
  created_at: string;
}

export interface TranscriptOut {
  interview_id: string;
  segments: TranscriptSegment[];
}

export interface PresignedUrlOut {
  url: string;
  expires_in_seconds: number;
}

// ---- IDV -----------------------------------------------------------------------------

export interface IdvCheckOut {
  id: string;
  interview_id: string;
  attempt: number;
  provider: string;
  verdict: IdvVerdictKind;
  reason_codes: string[];
  match_score: number | null;
  id_frame_key: string | null;
  selfie_frame_key: string | null;
  payload_hash: string;
  reviewer_decision: ReviewerDecision | null;
  reviewer_id: string | null;
  created_at: string;
  id_frame_url: string | null;
  selfie_frame_url: string | null;
}

export interface IdvDecisionIn {
  decision: ReviewerDecision;
  note?: string | null;
}

// ---- reports -------------------------------------------------------------------------

export interface LineGrade {
  id: string;
  interview_id: string;
  topic_id: string;
  ladder_id: string;
  ladder_title: string;
  deepest_level: number | null;
  per_level_scores: Record<string, number>;
  evidence_segment_ids: string[];
  scored_answers: number;
  notes: string;
  source: GradeSource;
}

export interface TopicGradeOut {
  id: string;
  interview_id: string;
  topic_id: string;
  topic_name: string;
  level: number | null;
  grade: Grade;
  confidence: Confidence;
  disagreement: boolean;
  strengths: string[];
  gaps: string[];
  narrative: string;
  evidence_segment_ids: string[];
  source: GradeSource;
  /** Grade after overrides, when any. */
  effective_grade: Grade | null;
  evidence: TranscriptSegment[];
}

export interface GradeOverride {
  id: string;
  report_id: string;
  topic_id: string;
  from_grade: Grade;
  to_grade: Grade;
  reason_category: OverrideReason;
  reason: string;
  reviewer_id: string;
  created_at: string;
}

export interface ReportOut {
  id: string;
  interview_id: string;
  version: number;
  status: ReportStatus;
  band: ExperienceBand;
  summary: string;
  band_fit: BandFit;
  band_fit_rationale: string;
  next_steps: string;
  topic_grades: TopicGradeOut[];
  line_grades: LineGrade[];
  integrity_flags: IntegrityFlag[];
  idv: IdvCheckOut | null;
  overrides: GradeOverride[];
  publish_blockers: string[];
  qa_result: QAInterviewOut | null;
  created_at: string;
  published_by: string | null;
  published_at: string | null;
}

export interface QAInterviewOut {
  started_at: string;
  ended_at: string;
  end_reason: "completed" | "time_limit" | "candidate_left";
  score_out_of_10: number;
  answers: QAInterviewAnswerOut[];
}

export interface QAInterviewAnswerOut {
  position: number;
  question_id: string;
  question_text: string;
  kind: "concept" | "screening";
  answer_text: string;
  definition_score: number;
  why_score: number;
  score: number;
  red_flag: boolean;
  notes: string | null;
}

export interface OverrideIn {
  topic_id: string;
  to_grade: Grade;
  reason_category: OverrideReason;
  /** At least 10 characters. */
  reason: string;
}

export interface PublishOut {
  report_id: string;
  status: ReportStatus;
  published_at: string | null;
}

// ---- audit and identity --------------------------------------------------------------

export interface AuditEventOut {
  id: string;
  occurred_at: string;
  actor_id: string;
  action: string;
  resource_type: string;
  resource_id: string;
  region: Region | null;
  decision: AuditDecision | string;
  details: Record<string, unknown>;
  hash: string;
}

export interface AuditQuery {
  region?: Region | "";
  action?: string;
  from?: string;
  to?: string;
}

export interface MeOut {
  id: string;
  email: string | null;
  roles: Role[];
  regions: string[];
  business_units: string[];
  clearances: string[];
  assigned_requisitions: string[];
  supported_regions: string[];
  feature_flags: { candidate_create_in_region?: boolean };
}
