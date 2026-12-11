import { ArrowRight } from "lucide-react";
import { GradePill, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@interview/ui";
import { OVERRIDE_REASON_LABELS } from "@/lib/api/labels";
import type { GradeOverride, TopicGradeOut } from "@/lib/api/types";
import { formatDateTime, truncateMiddle } from "@/lib/format";

export function OverrideHistory({ overrides, topics }: { overrides: GradeOverride[]; topics: TopicGradeOut[] }) {
  const name = (topicId: string) => topics.find((t) => t.topic_id === topicId)?.topic_name ?? truncateMiddle(topicId, 8, 4);
  const sorted = [...overrides].sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>When</TableHead>
          <TableHead>Topic</TableHead>
          <TableHead>Change</TableHead>
          <TableHead>Category</TableHead>
          <TableHead>Reason</TableHead>
          <TableHead>Reviewer</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {sorted.map((o) => (
          <TableRow key={o.id}>
            <TableCell className="whitespace-nowrap text-fg-muted">{formatDateTime(o.created_at)}</TableCell>
            <TableCell className="font-medium">{name(o.topic_id)}</TableCell>
            <TableCell>
              <span className="inline-flex items-center gap-1.5">
                <GradePill grade={o.from_grade} size="sm" />
                <ArrowRight className="h-3.5 w-3.5 text-fg-subtle" aria-label="to" />
                <GradePill grade={o.to_grade} size="sm" />
              </span>
            </TableCell>
            <TableCell className="whitespace-nowrap">{OVERRIDE_REASON_LABELS[o.reason_category] ?? o.reason_category}</TableCell>
            <TableCell className="max-w-md text-fg-muted">{o.reason}</TableCell>
            <TableCell className="font-mono text-xs" title={o.reviewer_id}>
              {truncateMiddle(o.reviewer_id, 8, 4)}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
