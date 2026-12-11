"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { Briefcase, Plus, Search, Users } from "lucide-react";
import {
  Badge,
  buttonVariants,
  Card,
  CardContent,
  EmptyState,
  Input,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { PageHeader } from "@/components/PageHeader";
import { useMe, useRequisitions } from "@/lib/api/hooks";
import { BAND_LABELS } from "@/lib/api/labels";
import { can } from "@/lib/authz";
import { formatDate } from "@/lib/format";

export default function DashboardPage() {
  const { data: me } = useMe();
  const requisitions = useRequisitions();
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const list = requisitions.data ?? [];
    const q = query.trim().toLowerCase();
    if (!q) return list;
    return list.filter(
      (r) =>
        r.title.toLowerCase().includes(q) ||
        r.business_unit.toLowerCase().includes(q) ||
        r.region.toLowerCase().includes(q) ||
        BAND_LABELS[r.band].toLowerCase().includes(q),
    );
  }, [requisitions.data, query]);

  const stats = useMemo(() => {
    const list = requisitions.data ?? [];
    return {
      open: list.filter((r) => r.status === "open").length,
      total: list.length,
      interviews: list.reduce((sum, r) => sum + (r.interview_count ?? 0), 0),
    };
  }, [requisitions.data]);

  return (
    <>
      <PageHeader
        title="Requisitions"
        description="Roles being interviewed for, with their band, region and business unit."
        actions={
          <>
            <Link href="/candidates" className={buttonVariants({ variant: "outline" })}>
              <Users className="h-4 w-4" aria-hidden />
              Candidates
            </Link>
            {can.createRequisition(me) && (
              <Link href="/requisitions/new" className={buttonVariants()}>
                <Plus className="h-4 w-4" aria-hidden />
                New requisition
              </Link>
            )}
          </>
        }
      />

      <div className="mb-6 grid gap-3 sm:grid-cols-3">
        <StatTile label="Open requisitions" value={requisitions.isPending ? null : stats.open} />
        <StatTile label="All requisitions" value={requisitions.isPending ? null : stats.total} />
        <StatTile label="Interviews scheduled" value={requisitions.isPending ? null : stats.interviews} />
      </div>

      <div className="mb-3 flex items-center gap-2">
        <div className="relative w-full max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-subtle" aria-hidden />
          <Input
            aria-label="Filter requisitions"
            placeholder="Filter by title, band, region or business unit"
            className="pl-9"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>

      {requisitions.isPending ? (
        <Card>
          <CardContent className="flex flex-col gap-3 p-5">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-9 w-full" />
            ))}
          </CardContent>
        </Card>
      ) : requisitions.isError ? (
        <ErrorNotice error={requisitions.error} onRetry={() => void requisitions.refetch()} subject="requisitions" />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Briefcase className="h-8 w-8" />}
          title={query ? "No requisitions match the filter" : "No requisitions yet"}
          description={
            query
              ? "Try a different search term."
              : "Create a requisition to upload a topic sheet and start scheduling interviews."
          }
          action={
            !query && can.createRequisition(me) ? (
              <Link href="/requisitions/new" className={buttonVariants({ size: "sm" })}>
                <Plus className="h-4 w-4" aria-hidden />
                New requisition
              </Link>
            ) : undefined
          }
        />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Title</TableHead>
              <TableHead>Band</TableHead>
              <TableHead>Region</TableHead>
              <TableHead>Business unit</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="text-right">Interviews</TableHead>
              <TableHead>Created</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.map((r) => (
              <TableRow key={r.id}>
                <TableCell>
                  <Link href={`/requisitions/${r.id}`} className="font-medium text-accent hover:underline">
                    {r.title}
                  </Link>
                  {!r.active_topic_sheet_id && (
                    <Badge tone="warning" size="sm" className="ml-2">
                      No topic sheet
                    </Badge>
                  )}
                </TableCell>
                <TableCell>{BAND_LABELS[r.band] ?? r.band}</TableCell>
                <TableCell className="font-mono text-xs">{r.region}</TableCell>
                <TableCell>{r.business_unit}</TableCell>
                <TableCell>
                  <Badge tone={r.status === "open" ? "success" : "neutral"}>{r.status}</Badge>
                </TableCell>
                <TableCell className="text-right tabular-nums">{r.interview_count}</TableCell>
                <TableCell className="text-fg-muted">{formatDate(r.created_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </>
  );
}

function StatTile({ label, value }: { label: string; value: number | null }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium text-fg-muted">{label}</p>
        {value === null ? (
          <Skeleton className="mt-1 h-7 w-16" />
        ) : (
          <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
        )}
      </CardContent>
    </Card>
  );
}
