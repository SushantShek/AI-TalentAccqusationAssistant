import Link from "next/link";
import { buttonVariants, EmptyState } from "@interview/ui";

export default function NotFound() {
  return (
    <div className="mx-auto max-w-xl px-4 py-16">
      <EmptyState
        title="Page not found"
        description="The page you asked for does not exist or has moved."
        action={
          <Link href="/" className={buttonVariants({ variant: "outline", size: "sm" })}>
            Back to dashboard
          </Link>
        }
      />
    </div>
  );
}
