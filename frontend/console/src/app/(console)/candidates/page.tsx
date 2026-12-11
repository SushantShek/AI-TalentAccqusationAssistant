"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { Plus, Search, Users } from "lucide-react";
import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  Input,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  useToast,
} from "@interview/ui";
import { CandidateForm } from "@/components/candidates/CandidateForm";
import { ErrorNotice } from "@/components/ErrorNotice";
import { PageHeader } from "@/components/PageHeader";
import { useCandidates, useMe } from "@/lib/api/hooks";
import { can } from "@/lib/authz";
import { formatDate } from "@/lib/format";

export default function CandidatesPage() {
  const { data: me } = useMe();
  const candidates = useCandidates();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const { toast } = useToast();

  const filtered = useMemo(() => {
    const list = candidates.data ?? [];
    const q = query.trim().toLowerCase();
    if (!q) return list;
    return list.filter((c) => c.full_name.toLowerCase().includes(q) || c.email.toLowerCase().includes(q));
  }, [candidates.data, query]);

  return (
    <>
      <PageHeader
        title="Candidates"
        description="People scheduled for interviews. Only name and email are shown here."
        actions={
          can.createCandidate(me) ? (
            <Button leftIcon={<Plus className="h-4 w-4" aria-hidden />} onClick={() => setOpen(true)}>
              New candidate
            </Button>
          ) : undefined
        }
      />

      <div className="relative mb-3 w-full max-w-sm">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-subtle" aria-hidden />
        <Input
          aria-label="Filter candidates"
          placeholder="Filter by name or email"
          className="pl-9"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>

      {candidates.isPending ? (
        <div className="flex flex-col gap-2">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full" />
          ))}
        </div>
      ) : candidates.isError ? (
        <ErrorNotice error={candidates.error} onRetry={() => void candidates.refetch()} subject="candidates" />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Users className="h-8 w-8" />}
          title={query ? "No candidates match the filter" : "No candidates yet"}
          description={query ? "Try a different search term." : "Candidates are usually created while scheduling an interview."}
        />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Email</TableHead>
              <TableHead>Region</TableHead>
              <TableHead className="text-right">Stated years</TableHead>
              <TableHead>Resume</TableHead>
              <TableHead>Created</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.map((c) => (
              <TableRow key={c.id}>
                <TableCell>
                  <Link href={`/candidates/${c.id}`} className="font-medium text-accent hover:underline">
                    {c.full_name}
                  </Link>
                </TableCell>
                <TableCell className="text-fg-muted">{c.email}</TableCell>
                <TableCell className="font-mono text-xs">{c.region}</TableCell>
                <TableCell className="text-right tabular-nums">{c.stated_years ?? "-"}</TableCell>
                <TableCell>
                  {c.resume_parsed ? (
                    <Badge tone="success">Parsed</Badge>
                  ) : c.resume_file_key ? (
                    <Badge tone="warning">Parsing</Badge>
                  ) : (
                    <Badge>None</Badge>
                  )}
                </TableCell>
                <TableCell className="text-fg-muted">{formatDate(c.created_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      <Dialog open={open} onClose={() => setOpen(false)} title="New candidate" description="Creates the candidate in their region and parses the resume into claims.">
        <CandidateForm
          onCancel={() => setOpen(false)}
          onCreated={(candidate) => {
            setOpen(false);
            toast({ title: `${candidate.full_name} created`, tone: "success" });
          }}
        />
      </Dialog>
    </>
  );
}
