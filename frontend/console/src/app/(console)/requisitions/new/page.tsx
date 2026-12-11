"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { z } from "zod";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  Field,
  Input,
  Select,
  Textarea,
} from "@interview/ui";
import { PageHeader } from "@/components/PageHeader";
import { describeError } from "@/lib/api/client";
import { useCreateRequisition } from "@/lib/api/hooks";
import { BAND_LABELS, BAND_YEARS, REGION_LABELS } from "@/lib/api/labels";
import { EXPERIENCE_BANDS, REGIONS } from "@/lib/api/types";
import { emptyToUndefined, zodFieldErrors } from "@/lib/forms";

const schema = z.object({
  title: z.string().trim().min(3, "Give the role a title of at least 3 characters."),
  band: z.enum(EXPERIENCE_BANDS, { message: "Choose an experience band." }),
  business_unit: z.string().trim().min(1, "Business unit is required."),
  region: z.enum(REGIONS, { message: "Choose the data residency region." }),
  closing_script: z.string().trim().max(1000, "Keep the closing script under 1000 characters.").optional(),
});

const DEFAULT_CLOSING =
  "Thank you for your time today. The team will review the conversation and be in touch within five working days.";

export default function NewRequisitionPage() {
  const router = useRouter();
  const create = useCreateRequisition();
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [values, setValues] = useState({
    title: "",
    band: "" as string,
    business_unit: "",
    region: "" as string,
    closing_script: DEFAULT_CLOSING,
  });

  const set = (key: keyof typeof values) => (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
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
      ...parsed.data,
      closing_script: parsed.data.closing_script ?? null,
    });
    router.push(`/requisitions/${created.id}`);
  };

  return (
    <>
      <PageHeader
        title="New requisition"
        description="A role to interview for. The band drives the question ladders and grading expectations."
        backHref="/"
        backLabel="Dashboard"
      />
      <Card className="max-w-2xl">
        <CardHeader>
          <CardTitle>Role details</CardTitle>
          <CardDescription>You can upload the topic sheet on the next screen.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={(e) => void submit(e)} noValidate className="flex flex-col gap-5">
            <Field label="Title" required error={errors.title}>
              <Input value={values.title} onChange={set("title")} placeholder="e.g. Tech Lead, Payments platform" autoFocus />
            </Field>
            <div className="grid gap-5 sm:grid-cols-2">
              <Field label="Experience band" required error={errors.band}>
                <Select value={values.band} onChange={set("band")}>
                  <option value="">Select a band</option>
                  {EXPERIENCE_BANDS.map((band) => (
                    <option key={band} value={band}>
                      {BAND_LABELS[band]} ({BAND_YEARS[band]})
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Region" required error={errors.region} hint="Where recordings, transcripts and reports are stored.">
                <Select value={values.region} onChange={set("region")}>
                  <option value="">Select a region</option>
                  {REGIONS.map((region) => (
                    <option key={region} value={region}>
                      {REGION_LABELS[region]}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <Field label="Business unit" required error={errors.business_unit}>
              <Input value={values.business_unit} onChange={set("business_unit")} placeholder="e.g. Digital" />
            </Field>
            <Field
              label="Closing script"
              error={errors.closing_script}
              hint="What the agent says about next steps at the end of every interview for this role."
            >
              <Textarea value={values.closing_script} onChange={set("closing_script")} rows={3} />
            </Field>

            {create.isError && (
              <Alert tone="danger" title="The requisition could not be created">
                {describeError(create.error)}
              </Alert>
            )}

            <div className="flex items-center justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => router.back()}>
                Cancel
              </Button>
              <Button type="submit" loading={create.isPending}>
                Create requisition
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </>
  );
}
