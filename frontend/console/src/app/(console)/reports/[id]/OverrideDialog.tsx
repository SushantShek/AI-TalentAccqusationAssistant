"use client";

import { useEffect, useState } from "react";
import { z } from "zod";
import { Alert, Button, Dialog, Field, GRADE_LABELS, GradePill, Select, Textarea, useToast } from "@interview/ui";
import { describeError } from "@/lib/api/client";
import { useOverride } from "@/lib/api/hooks";
import { OVERRIDE_REASON_LABELS } from "@/lib/api/labels";
import { GRADES, OVERRIDE_REASONS, type TopicGradeOut } from "@/lib/api/types";
import { zodFieldErrors } from "@/lib/forms";

const schema = z.object({
  to_grade: z.enum(GRADES, { message: "Choose the grade you are overriding to." }),
  reason_category: z.enum(OVERRIDE_REASONS, { message: "Choose a reason category." }),
  reason: z.string().trim().min(10, "Explain the override in at least 10 characters; it is stored beside the model's grade."),
});

export interface OverrideDialogProps {
  open: boolean;
  onClose: () => void;
  reportId: string;
  topic: TopicGradeOut | null;
}

export function OverrideDialog({ open, onClose, reportId, topic }: OverrideDialogProps) {
  const override = useOverride(reportId);
  const { toast } = useToast();
  const [toGrade, setToGrade] = useState("");
  const [category, setCategory] = useState("");
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!open) {
      setToGrade("");
      setCategory("");
      setReason("");
      setErrors({});
      override.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const current = topic ? (topic.effective_grade ?? topic.grade) : null;

  const submit = () => {
    if (!topic) return;
    const parsed = schema.safeParse({ to_grade: toGrade, reason_category: category, reason });
    if (!parsed.success) {
      setErrors(zodFieldErrors(parsed.error));
      return;
    }
    if (parsed.data.to_grade === current) {
      setErrors({ to_grade: "That is already the effective grade." });
      return;
    }
    setErrors({});
    override.mutate(
      { topic_id: topic.topic_id, ...parsed.data },
      {
        onSuccess: () => {
          toast({ title: `${topic.topic_name} overridden to ${GRADE_LABELS[parsed.data.to_grade]}`, tone: "success" });
          onClose();
        },
      },
    );
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={topic ? `Override grade: ${topic.topic_name}` : "Override grade"}
      description="Stored beside the model's grade, never over it, so calibration can measure drift. Every override needs a reason before the report can be published."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={submit} loading={override.isPending}>
            Save override
          </Button>
        </>
      }
    >
      {topic && (
        <div className="flex flex-col gap-4">
          <div className="flex items-center gap-2 text-sm">
            <span className="text-fg-muted">Current</span>
            <GradePill grade={current ?? topic.grade} />
            {topic.level != null && <span className="text-xs text-fg-muted">(level {topic.level} reached)</span>}
          </div>
          <Field label="New grade" required error={errors.to_grade}>
            <Select value={toGrade} onChange={(e) => setToGrade(e.target.value)}>
              <option value="">Select a grade</option>
              {GRADES.map((grade) => (
                <option key={grade} value={grade} disabled={grade === current}>
                  {GRADE_LABELS[grade]}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Reason category" required error={errors.reason_category}>
            <Select value={category} onChange={(e) => setCategory(e.target.value)}>
              <option value="">Select a category</option>
              {OVERRIDE_REASONS.map((r) => (
                <option key={r} value={r}>
                  {OVERRIDE_REASON_LABELS[r]}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Reason" required error={errors.reason} hint={`${reason.trim().length}/10 characters minimum. Point at the evidence you relied on.`}>
            <Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={4} />
          </Field>
          {override.isError && (
            <Alert tone="danger" title="The override was not saved">
              {describeError(override.error)}
            </Alert>
          )}
        </div>
      )}
    </Dialog>
  );
}
