"use client";

import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { GRADE_LABELS, GRADE_LEVEL, GradePill, gradeColorVar, type Grade } from "@interview/ui";
import { CONFIDENCE_LABELS } from "@/lib/api/labels";
import type { TopicGradeOut } from "@/lib/api/types";

interface Datum {
  topic: string;
  level: number;
  grade: Grade;
  confidence: TopicGradeOut["confidence"];
  overridden: boolean;
}

const LEVEL_TICKS: Record<number, string> = { 0: "No evidence", 1: "Beginner", 2: "Intermediate", 3: "High Int.", 4: "Advanced" };

function ChartTooltip({ active, payload }: { active?: boolean; payload?: Array<{ payload: Datum }> }) {
  if (!active || !payload?.length) return null;
  const d = payload[0].payload;
  return (
    <div className="rounded-md border border-border bg-surface-raised px-3 py-2 text-xs shadow-lg">
      <p className="font-medium text-fg">{d.topic}</p>
      <p className="mt-1 flex items-center gap-1.5 text-fg-muted">
        <GradePill grade={d.grade} size="sm" />
        {d.overridden && <span>(overridden)</span>}
      </p>
      <p className="mt-0.5 text-fg-muted">{CONFIDENCE_LABELS[d.confidence]}</p>
    </div>
  );
}

/** Horizontal bars: one ordinal step of a single hue per grade; the axis carries the value so colour is never alone. */
export function GradesChart({ topicGrades }: { topicGrades: TopicGradeOut[] }) {
  const data: Datum[] = topicGrades.map((tg) => {
    const grade = tg.effective_grade ?? tg.grade;
    return { topic: tg.topic_name, level: GRADE_LEVEL[grade] ?? 0, grade, confidence: tg.confidence, overridden: Boolean(tg.effective_grade && tg.effective_grade !== tg.grade) };
  });
  const height = Math.max(120, data.length * 36 + 40);

  return (
    <figure className="flex flex-col gap-3">
      <div style={{ height }} role="img" aria-label={`Grade per topic: ${data.map((d) => `${d.topic} ${GRADE_LABELS[d.grade]}`).join("; ")}`}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} layout="vertical" margin={{ top: 4, right: 16, bottom: 4, left: 8 }} barCategoryGap={12}>
            <CartesianGrid horizontal={false} stroke="var(--chart-grid)" strokeWidth={1} />
            <XAxis type="number" domain={[0, 4]} ticks={[0, 1, 2, 3, 4]} tickFormatter={(v: number) => LEVEL_TICKS[v] ?? String(v)} tick={{ fill: "var(--ui-fg-muted)", fontSize: 11 }} axisLine={false} tickLine={false} />
            <YAxis type="category" dataKey="topic" width={150} tick={{ fill: "var(--ui-fg)", fontSize: 12 }} axisLine={false} tickLine={false} interval={0} />
            <Tooltip cursor={{ fill: "var(--ui-surface-inset)", opacity: 0.6 }} content={<ChartTooltip />} />
            <Bar dataKey="level" barSize={16} radius={[0, 4, 4, 0]} minPointSize={2} isAnimationActive={false}>
              {data.map((d) => (
                <Cell key={d.topic} fill={gradeColorVar(d.grade)} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="flex flex-wrap items-center gap-1.5 text-xs text-fg-muted">
        <span className="mr-1">Grade scale</span>
        {(["not_enough_evidence", "beginner", "intermediate", "high_intermediate", "advanced"] as Grade[]).map((g) => (
          <GradePill key={g} grade={g} size="sm" />
        ))}
      </figcaption>
    </figure>
  );
}
