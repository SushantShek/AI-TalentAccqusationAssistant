import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";

type Kind = "invalid" | "network" | "closed" | "unknown";

const copy: Record<Kind, { title: string; body: string }> = {
  invalid: {
    title: "This link cannot be used",
    body: "This link has already been used or has expired. Please contact your recruiter.",
  },
  network: {
    title: "We could not reach the interview service",
    body: "Please check your internet connection and try again. If the problem continues, contact your recruiter.",
  },
  closed: {
    title: "This interview has finished",
    body: "There is nothing more to do here. If you believe this is a mistake, please contact your recruiter.",
  },
  unknown: {
    title: "Something went wrong",
    body: "We could not open your interview. Please try again in a moment, or contact your recruiter.",
  },
};

export function LinkProblem({ kind, onRetry }: { kind: Kind; onRetry?: () => void }) {
  const { title, body } = copy[kind];
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-xl flex-col justify-center px-4 py-10">
      <Card role="alert">
        <h1 className="text-2xl font-semibold">{title}</h1>
        <p className="mt-3 text-muted">{body}</p>
        {onRetry ? (
          <div className="mt-6">
            <Button onClick={onRetry}>Try again</Button>
          </div>
        ) : null}
      </Card>
    </main>
  );
}
