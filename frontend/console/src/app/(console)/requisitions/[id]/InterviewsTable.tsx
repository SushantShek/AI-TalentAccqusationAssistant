import Link from "next/link";
import { CalendarClock } from "lucide-react";
import { EmptyState, Skeleton, StatePill, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, Badge } from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import type { InterviewOut } from "@/lib/api/types";
import { INTERVIEW_MODE_LABELS } from "@/lib/api/types";
import { formatDateTime, formatRelative } from "@/lib/format";

export interface InterviewsTableProps {
  interviews: InterviewOut[] | undefined;
  isPending: boolean;
  error: unknown;
  onRetry: () => void;
}

export function InterviewsTable({ interviews, isPending, error, onRetry }: InterviewsTableProps) {
  if (isPending) {
    return (
      <div className="flex flex-col gap-2">
        {Array.from({ length: 3 }).map((_, i) => (
          <Skeleton key={i} className="h-10 w-full" />
        ))}
      </div>
    );
  }
  if (error) return <ErrorNotice error={error} onRetry={onRetry} subject="interviews" />;
  if (!interviews || interviews.length === 0) {
    return (
      <EmptyState
        compact
        icon={<CalendarClock className="h-7 w-7" />}
        title="No interviews scheduled"
        description="Schedule an interview to generate a plan and a one-time join link."
      />
    );
  }
  const sorted = [...interviews].sort((a, b) => new Date(b.scheduled_at).getTime() - new Date(a.scheduled_at).getTime());
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Candidate</TableHead>
          <TableHead>Scheduled</TableHead>
          <TableHead>Format</TableHead>
          <TableHead>State</TableHead>
          <TableHead>Report</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {sorted.map((interview) => (
          <TableRow key={interview.id}>
            <TableCell>
              <Link href={`/interviews/${interview.id}`} className="font-medium text-accent hover:underline">
                {interview.candidate_name ?? "Candidate"}
              </Link>
            </TableCell>
            <TableCell>
              <span className="block">{formatDateTime(interview.scheduled_at)}</span>
              <span className="text-xs text-fg-muted">{formatRelative(interview.scheduled_at)}</span>
            </TableCell>
            <TableCell>
              <Badge size="sm" tone={interview.interview_mode === "copilot" ? "violet" : "neutral"}>
                {interview.interview_mode ? INTERVIEW_MODE_LABELS[interview.interview_mode] : "Default"}
              </Badge>
            </TableCell>
            <TableCell>
              <StatePill state={interview.state} />
            </TableCell>
            <TableCell>
              {interview.report_id ? (
                <Link href={`/reports/${interview.report_id}`} className="text-sm text-accent hover:underline">
                  Open report
                </Link>
              ) : (
                <span className="text-xs text-fg-subtle">-</span>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
