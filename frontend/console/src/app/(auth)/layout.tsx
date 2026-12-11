import type { ReactNode } from "react";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return <div className="mx-auto flex min-h-[calc(100vh-1.5rem)] w-full max-w-2xl items-start px-4 py-12">{children}</div>;
}
