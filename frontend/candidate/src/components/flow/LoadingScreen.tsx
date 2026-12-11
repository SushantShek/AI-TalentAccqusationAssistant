import { Spinner } from "@/components/ui/Spinner";

export function LoadingScreen({ message = "Getting your interview ready…" }: { message?: string }) {
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-4 px-4 text-center" aria-busy="true">
      <Spinner className="size-10 text-accent" />
      <p className="text-lg text-muted" role="status">
        {message}
      </p>
    </main>
  );
}
