import { Check, Minus } from "lucide-react";
import { Badge, Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@interview/ui";
import { LEVEL_LABELS } from "@/lib/api/labels";
import type { Topic } from "@/lib/api/types";

function Weight({ value }: { value: number }) {
  return (
    <span className="inline-flex items-center gap-0.5" aria-label={`Weight ${value} of 5`} title={`Weight ${value} of 5`}>
      {Array.from({ length: 5 }).map((_, i) => (
        <span key={i} aria-hidden className={`h-2 w-2 rounded-sm ${i < value ? "bg-accent" : "bg-surface-inset"}`} />
      ))}
      <span className="ml-1 text-xs tabular-nums text-fg-muted">{value}</span>
    </span>
  );
}

export function TopicSheetTable({ topics }: { topics: Topic[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Topic</TableHead>
          <TableHead>Subtopics</TableHead>
          <TableHead>Weight</TableHead>
          <TableHead>Must cover</TableHead>
          <TableHead>Target depth</TableHead>
          <TableHead>Band notes</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {topics.map((topic) => (
          <TableRow key={topic.id ?? topic.name}>
            <TableCell className="font-medium">{topic.name}</TableCell>
            <TableCell>
              <span className="flex flex-wrap gap-1">
                {topic.subtopics.length === 0 ? (
                  <span className="text-fg-subtle">-</span>
                ) : (
                  topic.subtopics.map((s) => (
                    <Badge key={s} size="sm" tone="outline">
                      {s}
                    </Badge>
                  ))
                )}
              </span>
            </TableCell>
            <TableCell>
              <Weight value={topic.weight} />
            </TableCell>
            <TableCell>
              {topic.must_cover ? (
                <span className="inline-flex items-center gap-1 text-success">
                  <Check className="h-4 w-4" aria-hidden />
                  <span className="text-xs font-medium">Yes</span>
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 text-fg-subtle">
                  <Minus className="h-4 w-4" aria-hidden />
                  <span className="text-xs">Optional</span>
                </span>
              )}
            </TableCell>
            <TableCell>
              <span className="text-xs">
                Level {topic.target_depth}
                <span className="text-fg-muted"> · {LEVEL_LABELS[topic.target_depth] ?? ""}</span>
              </span>
            </TableCell>
            <TableCell className="max-w-xs text-xs text-fg-muted">{topic.band_notes || "-"}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
