/**
 * Dev-mode principals. The API accepts `X-Dev-Principal` (JSON of the Principal model) when
 * `AUTH_MODE=dev`. Presets mirror the users in infra/keycloak/realm-export.json.
 */

export type DevRole = "recruiter" | "reviewer" | "hiring_manager" | "interviewer" | "admin" | "compliance";
export type DevClearance = "pii" | "idv";

export interface DevPrincipal {
  id: string;
  email: string | null;
  roles: DevRole[];
  regions: string[];
  business_units: string[];
  clearances: DevClearance[];
  assigned_requisitions: string[];
}

export const DEV_ROLES: readonly DevRole[] = ["recruiter", "reviewer", "hiring_manager", "interviewer", "admin", "compliance"];

export interface DevPreset {
  role: DevRole;
  title: string;
  description: string;
  principal: DevPrincipal;
}

export const DEV_PRESETS: readonly DevPreset[] = [
  {
    role: "recruiter",
    title: "Recruiter",
    description: "Creates roles, uploads sheets and resumes, schedules interviews, sees IDV for own requisitions.",
    principal: {
      id: "dev-recruiter",
      email: "recruiter@interview.local",
      roles: ["recruiter"],
      regions: ["ap-south-1"],
      business_units: ["Digital"],
      clearances: ["pii", "idv"],
      assigned_requisitions: [],
    },
  },
  {
    role: "reviewer",
    title: "Reviewer",
    description: "Reads draft reports and transcripts for assigned requisitions, overrides with a reason, publishes.",
    principal: {
      id: "dev-reviewer",
      email: "reviewer@interview.local",
      roles: ["reviewer"],
      regions: ["ap-south-1"],
      business_units: ["Digital"],
      clearances: ["pii", "idv"],
      assigned_requisitions: [],
    },
  },
  {
    role: "interviewer",
    title: "Interviewer",
    description: "Runs copilot interviews for assigned requisitions: curated questions, follow-ups, answer capture.",
    principal: {
      id: "dev-interviewer",
      email: "interviewer@interview.local",
      roles: ["interviewer"],
      regions: ["ap-south-1"],
      business_units: ["Digital"],
      clearances: [],
      assigned_requisitions: [],
    },
  },
  {
    role: "hiring_manager",
    title: "Hiring manager",
    description: "Reads published reports for assigned requisitions; cannot override.",
    principal: {
      id: "dev-hiring-manager",
      email: "hiring_manager@interview.local",
      roles: ["hiring_manager"],
      regions: ["eu-central-1"],
      business_units: ["Cloud"],
      clearances: [],
      assigned_requisitions: [],
    },
  },
  {
    role: "admin",
    title: "Admin",
    description: "Manages users and configuration; no candidate PII by default.",
    principal: {
      id: "dev-admin",
      email: "admin@interview.local",
      roles: ["admin"],
      regions: ["global"],
      business_units: ["all"],
      clearances: [],
      assigned_requisitions: [],
    },
  },
  {
    role: "compliance",
    title: "Compliance",
    description: "Read-only across cleared regions: audit log, IDV records, integrity flags.",
    principal: {
      id: "dev-compliance",
      email: "compliance@interview.local",
      roles: ["compliance"],
      regions: ["global"],
      business_units: ["all"],
      clearances: ["pii", "idv"],
      assigned_requisitions: [],
    },
  },
];

export function devPrincipalHeader(principal: DevPrincipal): string {
  return JSON.stringify(principal);
}
