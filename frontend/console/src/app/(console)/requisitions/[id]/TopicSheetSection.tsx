"use client";

import { useEffect, useState } from "react";
import { z } from "zod";
import { FileText, Upload } from "lucide-react";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Skeleton,
  Textarea,
  cn,
  useToast,
} from "@interview/ui";
import { ErrorNotice } from "@/components/ErrorNotice";
import { FileDropZone } from "@/components/FileDropZone";
import { describeError } from "@/lib/api/client";
import { useTopicSheets, useUploadTopicSheet } from "@/lib/api/hooks";
import type { TopicSheetOut } from "@/lib/api/types";
import { formatDateTime } from "@/lib/format";
import { TopicSheetTable } from "./TopicSheetTable";

const manualSchema = z.object({
  topics: z
    .array(
      z.object({
        name: z.string().trim().min(1, "Every topic needs a name."),
        subtopics: z.array(z.string()).optional(),
        weight: z.number().int().min(1).max(5).optional(),
        must_cover: z.boolean().optional(),
        target_depth: z.number().int().min(1).max(4).optional(),
        band_notes: z.string().nullable().optional(),
      }),
    )
    .min(1, "Add at least one topic."),
});

const JSON_EXAMPLE = `{
  "topics": [
    { "name": "Distributed systems", "subtopics": ["consistency", "idempotency"], "weight": 5, "must_cover": true, "target_depth": 4 }
  ]
}`;

export interface TopicSheetSectionProps {
  requisitionId: string;
  activeSheetId: string | null;
  canUpload: boolean;
}

export function TopicSheetSection({ requisitionId, activeSheetId, canUpload }: TopicSheetSectionProps) {
  const sheets = useTopicSheets(requisitionId);
  const upload = useUploadTopicSheet(requisitionId);
  const { toast } = useToast();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [mode, setMode] = useState<"file" | "json">("file");
  const [json, setJson] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);

  const sorted: TopicSheetOut[] = [...(sheets.data ?? [])].sort((a, b) => b.version - a.version);
  const selected = sorted.find((s) => s.id === selectedId) ?? sorted.find((s) => s.id === activeSheetId) ?? sorted[0] ?? null;

  useEffect(() => {
    if (selectedId && !sorted.some((s) => s.id === selectedId)) setSelectedId(null);
  }, [selectedId, sorted]);

  const onUploaded = (sheet: TopicSheetOut) => {
    setSelectedId(sheet.id);
    setFile(null);
    setJson("");
    toast({ title: `Topic sheet v${sheet.version} parsed`, description: `${sheet.topics.length} topics`, tone: "success" });
  };

  const submitFile = () => {
    if (!file) return;
    upload.mutate({ file }, { onSuccess: onUploaded });
  };

  const submitJson = () => {
    setJsonError(null);
    let raw: unknown;
    try {
      raw = JSON.parse(json);
    } catch {
      setJsonError("That is not valid JSON.");
      return;
    }
    const candidate = Array.isArray(raw) ? { topics: raw } : raw;
    const parsed = manualSchema.safeParse(candidate);
    if (!parsed.success) {
      setJsonError(parsed.error.issues[0]?.message ?? "The topics did not validate.");
      return;
    }
    upload.mutate({ manual: parsed.data }, { onSuccess: onUploaded });
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
      <Card className="min-w-0">
        <CardHeader className="flex-row items-start justify-between gap-3">
          <div>
            <CardTitle>Topic sheet</CardTitle>
            <CardDescription>
              Versioned; every interview records which version it used.
              {selected && ` Showing v${selected.version} (${selected.source_format}), parsed ${formatDateTime(selected.parsed_at)}.`}
            </CardDescription>
          </div>
          {sorted.length > 0 && (
            <div className="flex flex-wrap items-center justify-end gap-1" role="group" aria-label="Topic sheet versions">
              {sorted.map((sheet) => (
                <button
                  key={sheet.id}
                  type="button"
                  onClick={() => setSelectedId(sheet.id)}
                  aria-pressed={selected?.id === sheet.id}
                  className={cn(
                    "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus",
                    selected?.id === sheet.id ? "border-accent bg-accent-soft text-accent" : "border-border text-fg-muted hover:bg-surface-sunken",
                  )}
                >
                  v{sheet.version}
                  {sheet.id === activeSheetId && <span className="text-[10px] uppercase">active</span>}
                </button>
              ))}
            </div>
          )}
        </CardHeader>
        <CardContent>
          {sheets.isPending ? (
            <div className="flex flex-col gap-2">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-9 w-full" />
              ))}
            </div>
          ) : sheets.isError ? (
            <ErrorNotice error={sheets.error} onRetry={() => void sheets.refetch()} subject="topic sheets" />
          ) : !selected ? (
            <EmptyState
              compact
              icon={<FileText className="h-7 w-7" />}
              title="No topic sheet yet"
              description="Upload a CSV, JSON or DOCX table of topics. Interviews cannot be scheduled until a sheet exists."
            />
          ) : (
            <TopicSheetTable topics={selected.topics} />
          )}
        </CardContent>
      </Card>

      <Card className="h-fit">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Upload className="h-4 w-4 text-fg-muted" aria-hidden />
            Upload a new version
          </CardTitle>
          <CardDescription>CSV, JSON or DOCX with columns topic, subtopics, weight, must_cover, target_depth, band_notes.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          {!canUpload && <Alert tone="neutral">Only recruiters can upload topic sheets for this requisition.</Alert>}
          <div className="flex gap-1 rounded-md bg-surface-inset p-0.5 text-xs font-medium" role="tablist" aria-label="Upload method">
            {(["file", "json"] as const).map((m) => (
              <button
                key={m}
                type="button"
                role="tab"
                aria-selected={mode === m}
                onClick={() => setMode(m)}
                className={cn(
                  "flex-1 rounded px-2 py-1 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus",
                  mode === m ? "bg-surface text-fg shadow-xs" : "text-fg-muted hover:text-fg",
                )}
              >
                {m === "file" ? "File" : "Paste JSON"}
              </button>
            ))}
          </div>

          {mode === "file" ? (
            <>
              <FileDropZone label="Drop the topic sheet here" accept=".csv,.json,.docx" file={file} onFile={setFile} disabled={!canUpload || upload.isPending} />
              <Button onClick={submitFile} disabled={!file || !canUpload} loading={upload.isPending}>
                Upload and parse
              </Button>
            </>
          ) : (
            <>
              <Textarea
                aria-label="Topics as JSON"
                value={json}
                onChange={(e) => setJson(e.target.value)}
                placeholder={JSON_EXAMPLE}
                rows={8}
                className="font-mono text-xs"
                disabled={!canUpload || upload.isPending}
                invalid={Boolean(jsonError)}
              />
              {jsonError && (
                <p role="alert" className="text-xs font-medium text-danger">
                  {jsonError}
                </p>
              )}
              <Button onClick={submitJson} disabled={!json.trim() || !canUpload} loading={upload.isPending}>
                Save as new version
              </Button>
            </>
          )}

          {upload.isError && (
            <Alert tone="danger" title="Upload failed">
              {describeError(upload.error)}
            </Alert>
          )}
          {upload.isSuccess && (
            <Alert tone="success" title={`Version ${upload.data.version} saved`}>
              <span className="flex items-center gap-1">
                {upload.data.topics.length} topics parsed from <Badge size="sm">{upload.data.source_format}</Badge>
              </span>
            </Alert>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
