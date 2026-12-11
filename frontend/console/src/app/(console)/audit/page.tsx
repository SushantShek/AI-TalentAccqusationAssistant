"use client";

import { Fragment, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight, ScrollText } from "lucide-react";
import {
  Badge,
  Button,
  EmptyState,
  Field,
  Input,
  Select,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@interview/ui";
import { CopyButton } from "@/components/CopyButton";
import { ErrorNotice } from "@/components/ErrorNotice";
import { JsonView } from "@/components/JsonView";
import { PageHeader } from "@/components/PageHeader";
import { useAudit } from "@/lib/api/hooks";
import { REGION_LABELS } from "@/lib/api/labels";
import { REGIONS, type AuditQuery, type Region } from "@/lib/api/types";
import { formatDateTime, truncateMiddle } from "@/lib/format";

interface Draft {
  region: Region | "";
  action: string;
  from: string;
  to: string;
}

const EMPTY: Draft = { region: "", action: "", from: "", to: "" };

function toQuery(draft: Draft): AuditQuery {
  const iso = (v: string) => (v ? new Date(v).toISOString() : undefined);
  return {
    region: draft.region || undefined,
    action: draft.action.trim() || undefined,
    from: iso(draft.from),
    to: iso(draft.to),
  };
}

function decisionTone(decision: string): "success" | "danger" | "neutral" {
  if (decision === "allow") return "success";
  if (decision === "deny") return "danger";
  return "neutral";
}

export default function AuditPage() {
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [applied, setApplied] = useState<AuditQuery>({});
  const [expanded, setExpanded] = useState<string | null>(null);
  const audit = useAudit(applied);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setApplied(toQuery(draft));
  };

  return (
    <>
      <PageHeader
        title="Audit log"
        description="Append-only, hash-chained record of who did what to which resource. Read-only."
      />

      <form onSubmit={submit} className="mb-4 grid gap-3 rounded-lg border border-border bg-surface p-4 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_1fr_1fr_auto] lg:items-end">
        <Field label="Region">
          <Select value={draft.region} onChange={(e) => setDraft({ ...draft, region: e.target.value as Region | "" })}>
            <option value="">All regions</option>
            {REGIONS.map((region) => (
              <option key={region} value={region}>
                {REGION_LABELS[region]}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Action" hint="Exact action name, e.g. report.publish">
          <Input value={draft.action} onChange={(e) => setDraft({ ...draft, action: e.target.value })} placeholder="Any action" />
        </Field>
        <Field label="From">
          <Input type="datetime-local" value={draft.from} onChange={(e) => setDraft({ ...draft, from: e.target.value })} />
        </Field>
        <Field label="To">
          <Input type="datetime-local" value={draft.to} onChange={(e) => setDraft({ ...draft, to: e.target.value })} />
        </Field>
        <div className="flex gap-2">
          <Button type="submit">Apply</Button>
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              setDraft(EMPTY);
              setApplied({});
            }}
          >
            Clear
          </Button>
        </div>
      </form>

      {audit.isPending ? (
        <div className="flex flex-col gap-2">
          {Array.from({ length: 8 }).map((_, i) => (
            <Skeleton key={i} className="h-10 w-full" />
          ))}
        </div>
      ) : audit.isError ? (
        <ErrorNotice error={audit.error} onRetry={() => void audit.refetch()} subject="the audit log" />
      ) : audit.data.length === 0 ? (
        <EmptyState icon={<ScrollText className="h-8 w-8" />} title="No audit events match" description="Widen the filters or clear them." />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-8">
                <span className="sr-only">Details</span>
              </TableHead>
              <TableHead>When</TableHead>
              <TableHead>Actor</TableHead>
              <TableHead>Action</TableHead>
              <TableHead>Resource</TableHead>
              <TableHead>Region</TableHead>
              <TableHead>Decision</TableHead>
              <TableHead>Hash</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {audit.data.map((event) => {
              const open = expanded === event.id;
              return (
                <Fragment key={event.id}>
                  <TableRow>
                    <TableCell className="pr-0">
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        aria-expanded={open}
                        aria-label={open ? "Hide details" : "Show details"}
                        onClick={() => setExpanded(open ? null : event.id)}
                      >
                        {open ? <ChevronDown className="h-4 w-4" aria-hidden /> : <ChevronRight className="h-4 w-4" aria-hidden />}
                      </Button>
                    </TableCell>
                    <TableCell className="whitespace-nowrap text-fg-muted">{formatDateTime(event.occurred_at)}</TableCell>
                    <TableCell className="max-w-[12rem] truncate font-mono text-xs" title={event.actor_id}>
                      {event.actor_id}
                    </TableCell>
                    <TableCell className="font-medium">{event.action}</TableCell>
                    <TableCell>
                      <span className="text-fg-muted">{event.resource_type}</span>{" "}
                      <span className="font-mono text-xs" title={event.resource_id}>
                        {truncateMiddle(event.resource_id, 8, 4)}
                      </span>
                    </TableCell>
                    <TableCell className="font-mono text-xs">{event.region ?? "-"}</TableCell>
                    <TableCell>
                      <Badge tone={decisionTone(event.decision)}>{event.decision}</Badge>
                    </TableCell>
                    <TableCell>
                      <span className="inline-flex items-center gap-1">
                        <code className="font-mono text-xs" title={event.hash}>
                          {truncateMiddle(event.hash, 10, 6)}
                        </code>
                        <CopyButton value={event.hash} label="Copy hash" variant="ghost" size="icon-sm">
                          <span className="sr-only">Copy hash</span>
                        </CopyButton>
                      </span>
                    </TableCell>
                  </TableRow>
                  {open && (
                    <TableRow className="bg-surface-sunken/60 hover:bg-surface-sunken/60">
                      <TableCell colSpan={8} className="py-3">
                        <div className="grid gap-3 lg:grid-cols-[auto_1fr]">
                          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                            <dt className="text-fg-subtle">Event id</dt>
                            <dd className="font-mono">{event.id}</dd>
                            <dt className="text-fg-subtle">Resource id</dt>
                            <dd className="font-mono">{event.resource_id}</dd>
                            <dt className="text-fg-subtle">Hash</dt>
                            <dd className="font-mono break-all">{event.hash}</dd>
                          </dl>
                          <JsonView value={event.details} />
                        </div>
                      </TableCell>
                    </TableRow>
                  )}
                </Fragment>
              );
            })}
          </TableBody>
        </Table>
      )}
    </>
  );
}
