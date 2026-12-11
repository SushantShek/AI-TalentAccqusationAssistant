import { Card } from "@/components/ui/Card";

export default function Home() {
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-xl flex-col justify-center px-4 py-10">
      <Card>
        <h1 className="text-2xl font-semibold">Your interview</h1>
        <p className="mt-3 text-muted">
          To join, please open the personal link from your invitation email. If you no longer
          have it, your recruiter can send a new one.
        </p>
      </Card>
    </main>
  );
}
