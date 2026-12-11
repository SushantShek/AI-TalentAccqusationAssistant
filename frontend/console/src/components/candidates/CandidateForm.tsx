"use client";

import { useEffect, useState, type FormEvent } from "react";
import { z } from "zod";
import { Alert, Button, Field, Input, Select } from "@interview/ui";
import { FileDropZone } from "@/components/FileDropZone";
import { describeError } from "@/lib/api/client";
import { useCreateCandidate, useMe } from "@/lib/api/hooks";
import { REGION_LABELS } from "@/lib/api/labels";
import { REGIONS, type CandidateOut, type Region } from "@/lib/api/types";
import { emptyToUndefined, zodFieldErrors } from "@/lib/forms";

const schema = z.object({
  full_name: z.string().trim().min(2, "Enter the candidate's full name."),
  email: z.email("Enter a valid email address."),
  phone: z.string().trim().max(40).optional(),
  stated_years: z.coerce
    .number({ message: "Years of experience must be a number." })
    .min(0, "Years cannot be negative.")
    .max(60, "Years looks too high.")
    .optional(),
  region: z.string().min(1, "Choose the candidate's region."),
});

export interface CandidateFormProps {
  defaultRegion?: Region;
  /** Lock the region (e.g. to the requisition's region). */
  lockRegion?: boolean;
  onCreated: (candidate: CandidateOut) => void;
  onCancel?: () => void;
  submitLabel?: string;
}

export function CandidateForm({ defaultRegion, lockRegion, onCreated, onCancel, submitLabel = "Create candidate" }: CandidateFormProps) {
  const create = useCreateCandidate();
  const { data: me } = useMe();
  // Flag off: only the HR user's own regions. Flag on (or a global user): every supported region.
  const allRegions: readonly string[] = me?.supported_regions?.length ? me.supported_regions : REGIONS;
  const canPickAny = !!me?.feature_flags?.candidate_create_in_region || !!me?.regions.includes("global");
  const regionOptions = canPickAny ? allRegions : allRegions.filter((r) => me?.regions.includes(r));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [resume, setResume] = useState<File | null>(null);
  const [values, setValues] = useState({
    full_name: "",
    email: "",
    phone: "",
    stated_years: "",
    region: (defaultRegion ?? "") as string,
  });

  // With a single allowed region, preselect it.
  useEffect(() => {
    if (!values.region && regionOptions.length === 1) setValues((prev) => ({ ...prev, region: regionOptions[0]! }));
  }, [values.region, regionOptions]);

  const set = (key: keyof typeof values) => (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setValues((prev) => ({ ...prev, [key]: event.target.value }));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const parsed = schema.safeParse(emptyToUndefined(values));
    if (!parsed.success) {
      setErrors(zodFieldErrors(parsed.error));
      return;
    }
    setErrors({});
    const created = await create.mutateAsync({
      input: {
        region: parsed.data.region as Region,
        full_name: parsed.data.full_name,
        email: parsed.data.email,
        phone: parsed.data.phone ?? null,
        stated_years: parsed.data.stated_years ?? null,
      },
      resume,
    });
    onCreated(created);
  };

  return (
    <form onSubmit={(e) => void submit(e)} noValidate className="flex flex-col gap-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Full name" required error={errors.full_name}>
          <Input value={values.full_name} onChange={set("full_name")} autoComplete="off" />
        </Field>
        <Field label="Email" required error={errors.email}>
          <Input type="email" value={values.email} onChange={set("email")} autoComplete="off" />
        </Field>
        <Field label="Phone" error={errors.phone}>
          <Input type="tel" value={values.phone} onChange={set("phone")} autoComplete="off" />
        </Field>
        <Field label="Stated years of experience" error={errors.stated_years} hint="From the resume; used only to flag a band mismatch.">
          <Input type="number" min={0} max={60} step={0.5} value={values.stated_years} onChange={set("stated_years")} />
        </Field>
      </div>
      <Field label="Region" required error={errors.region} hint={lockRegion ? "Matches the requisition's region." : canPickAny ? undefined : "Limited to your region."}>
        <Select value={values.region} onChange={set("region")} disabled={lockRegion}>
          <option value="">Select a region</option>
          {regionOptions.map((region) => (
            <option key={region} value={region}>
              {REGION_LABELS[region as Region] ?? region}
            </option>
          ))}
        </Select>
      </Field>
      <FileDropZone
        label="Resume (PDF or DOCX)"
        accept=".pdf,.docx"
        file={resume}
        onFile={setResume}
        hint="Optional, but needed for resume-based topics. Parsed into claims; raw PII is redacted before any model sees it."
      />

      {create.isError && (
        <Alert tone="danger" title="The candidate could not be created">
          {describeError(create.error)}
        </Alert>
      )}

      <div className="flex items-center justify-end gap-2">
        {onCancel && (
          <Button type="button" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" loading={create.isPending}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}
