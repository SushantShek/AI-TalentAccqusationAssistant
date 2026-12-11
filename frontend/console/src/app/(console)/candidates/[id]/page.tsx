"use client";

import { useParams } from "next/navigation";
import { FileText } from "lucide-react";
import {
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  DescriptionItem,
  DescriptionList,
  EmptyState,
  Skeleton,
  SkeletonText,
} from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { PageHeader } from "@/components/PageHeader";
import { ApiError } from "@/lib/api/client";
import { useCandidate, useResumeProfile } from "@/lib/api/hooks";
import { CLAIM_KIND_LABELS } from "@/lib/api/labels";
import type { ClaimKind, ResumeClaim } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";

const KIND_ORDER: ClaimKind[] = ["role", "skill", "project", "achievement"];

export default function CandidatePage() {
  const { id } = useParams<{ id: string }>();
  const candidate = useCandidate(id);
  const resume = useResumeProfile(id, Boolean(candidate.data?.resume_parsed));

  if (candidate.isPending) {
    return (
      <>
        <Skeleton className="mb-6 h-8 w-64" />
        <Card>
          <CardContent className="p-5">
            <SkeletonText lines={5} />
          </CardContent>
        </Card>
      </>
    );
  }
  if (candidate.isError) {
    return <ErrorNotice error={candidate.error} onRetry={() => void candidate.refetch()} subject="this candidate" />;
  }

  const c = candidate.data;
  const grouped = new Map<ClaimKind, ResumeClaim[]>();
  for (const claim of resume.data?.claims ?? []) {
    const list = grouped.get(claim.kind) ?? [];
    list.push(claim);
    grouped.set(claim.kind, list);
  }

  return (
    <>
      <PageHeader
        title={c.full_name}
        description={c.email}
        backHref="/candidates"
        backLabel="Candidates"
        meta={
          <>
            <Badge tone="outline" className="font-mono">
              {c.region}
            </Badge>
            {c.resume_parsed ? <Badge tone="success">Resume parsed</Badge> : c.resume_file_key ? <Badge tone="warning">Resume parsing</Badge> : <Badge>No resume</Badge>}
          </>
        }
      />

      <div className="grid gap-4 lg:grid-cols-[1fr_2fr]">
        <Card className="h-fit">
          <CardHeader>
            <CardTitle>Profile</CardTitle>
            <CardDescription>Contact details beyond name and email are not shown in the console.</CardDescription>
          </CardHeader>
          <CardContent>
            <DescriptionList className="sm:grid-cols-1">
              <DescriptionItem term="Stated experience">
                {c.stated_years != null ? `${c.stated_years} years` : <span className="text-fg-subtle">Not stated</span>}
              </DescriptionItem>
              <DescriptionItem term="Region">
                <span className="font-mono text-xs">{c.region}</span>
              </DescriptionItem>
              <DescriptionItem term="Created">{formatDateTime(c.created_at)}</DescriptionItem>
              <DescriptionItem term="Candidate id">
                <span className="font-mono text-xs">{c.id}</span>
              </DescriptionItem>
            </DescriptionList>
          </CardContent>
        </Card>

        <div className="flex flex-col gap-4">
          <div>
            <h2 className="text-base font-semibold">Resume claims</h2>
            <p className="text-sm text-fg-muted">
              What the candidate asserted, grouped by kind. Each claim keeps the sentence it came from so the agent can quote it back.
            </p>
          </div>

          {!c.resume_parsed ? (
            <EmptyState
              compact
              icon={<FileText className="h-7 w-7" />}
              title={c.resume_file_key ? "The resume is still being parsed" : "No resume uploaded"}
              description={c.resume_file_key ? "Claims appear here once the parser has finished." : "Upload a resume when creating the candidate to get resume-based topics."}
            />
          ) : resume.isPending ? (
            <Card>
              <CardContent className="p-5">
                <SkeletonText lines={6} />
              </CardContent>
            </Card>
          ) : resume.isError ? (
            resume.error instanceof ApiError && resume.error.isNotFound ? (
              <EmptyState compact icon={<FileText className="h-7 w-7" />} title="Resume claims are not exposed by this API build" description="The candidate record says the resume was parsed, but the claims endpoint is not available." />
            ) : (
              <ErrorNotice error={resume.error} onRetry={() => void resume.refetch()} subject="the parsed resume" />
            )
          ) : (
            <>
              {resume.data.summary && (
                <Card>
                  <CardContent className="p-5 text-sm leading-relaxed">{resume.data.summary}</CardContent>
                </Card>
              )}
              {KIND_ORDER.filter((kind) => grouped.has(kind)).map((kind) => (
                <Card key={kind}>
                  <CardHeader className="pb-3">
                    <CardTitle className="flex items-center gap-2">
                      {CLAIM_KIND_LABELS[kind]}
                      <Badge size="sm">{grouped.get(kind)?.length}</Badge>
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <ul className="flex flex-col divide-y divide-border">
                      {grouped.get(kind)?.map((claim) => (
                        <li key={claim.id} className="flex flex-col gap-1.5 py-3 first:pt-0 last:pb-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-sm font-medium">{claim.text}</span>
                            {claim.years != null && (
                              <Badge tone="outline" size="sm">
                                {claim.years} yrs
                              </Badge>
                            )}
                          </div>
                          {claim.technologies.length > 0 && (
                            <div className="flex flex-wrap gap-1">
                              {claim.technologies.map((tech) => (
                                <Badge key={tech} size="sm" tone="accent">
                                  {tech}
                                </Badge>
                              ))}
                            </div>
                          )}
                          {claim.evidence && (
                            <blockquote className="border-l-2 border-border-strong pl-3 text-xs italic text-fg-muted">
                              “{claim.evidence}”
                            </blockquote>
                          )}
                        </li>
                      ))}
                    </ul>
                  </CardContent>
                </Card>
              ))}
              {grouped.size === 0 && <EmptyState compact title="No claims were extracted" description="The parser found nothing it could turn into a topic." />}
            </>
          )}
        </div>
      </div>
    </>
  );
}
