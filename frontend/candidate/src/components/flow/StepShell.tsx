import type { ReactNode } from "react";
import { Card } from "@/components/ui/Card";

interface StepShellProps {
  step?: { index: number; total: number };
  title: string;
  lead?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}

export function StepShell({ step, title, lead, children, footer, wide }: StepShellProps) {
  return (
    <main className={`mx-auto flex min-h-dvh w-full flex-col px-4 py-6 sm:py-10 ${wide ? "max-w-3xl" : "max-w-xl"}`}>
      <Card className="flex flex-1 flex-col">
        {step ? (
          <p className="text-sm font-medium uppercase tracking-wide text-muted">
            Step {step.index} of {step.total}
          </p>
        ) : null}
        <h1 className="mt-1 text-2xl font-semibold sm:text-3xl">{title}</h1>
        {lead ? <div className="mt-3 text-muted">{lead}</div> : null}
        <div className="mt-6 flex-1">{children}</div>
        {footer ? <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:justify-end">{footer}</div> : null}
      </Card>
    </main>
  );
}
