import { CheckCircle2 } from "lucide-react";
import { Card } from "@/components/ui/Card";

interface ClosingScreenProps {
  firstName: string;
  message: string | null;
  /** True when the interview stopped early (connection lost and not resumed, or the room closed). */
  incomplete?: boolean;
}

export function ClosingScreen({ firstName, message, incomplete }: ClosingScreenProps) {
  const fallback = incomplete
    ? `Thank you${firstName ? `, ${firstName}` : ""}. The interview has ended. If you lost connection before you were finished, please contact your recruiter and they will help you.`
    : `Thank you for your time today${firstName ? `, ${firstName}` : ""}.`;

  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-xl flex-col justify-center px-4 py-10">
      <Card>
        <span className="flex size-14 items-center justify-center rounded-full bg-success-soft text-success" aria-hidden="true">
          <CheckCircle2 className="size-8" />
        </span>
        <h1 className="mt-5 text-2xl font-semibold sm:text-3xl">The interview is finished</h1>
        <p className="mt-4 text-lg" aria-live="polite">
          {message || fallback}
        </p>
        <h2 className="mt-8 text-lg font-semibold">What happens next</h2>
        <ul className="mt-2 list-disc space-y-2 pl-6 text-muted">
          <li>A member of the hiring team will review the conversation.</li>
          <li>Your recruiter will be in touch about next steps.</li>
          <li>If you have questions about the process, your recruiter is the best person to ask.</li>
        </ul>
        <p className="mt-8 rounded-xl bg-surface-muted p-4 text-muted">You can close this window now.</p>
      </Card>
    </main>
  );
}
