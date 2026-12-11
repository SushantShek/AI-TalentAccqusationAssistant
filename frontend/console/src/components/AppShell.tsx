"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { LayoutDashboard, LogOut, ScrollText, Settings, Users, ShieldCheck } from "lucide-react";
import { Badge, Button, cn } from "@interview/ui";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useMe } from "@/lib/api/hooks";
import { ROLE_LABELS } from "@/lib/api/labels";
import { can } from "@/lib/authz";

interface NavItem {
  href: string;
  label: string;
  icon: ReactNode;
  /** Path prefixes that keep this item active. */
  matches: string[];
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { user, mode, signOut } = useAuth();
  const { data: me } = useMe();

  const items: NavItem[] = [
    {
      href: "/",
      label: "Dashboard",
      icon: <LayoutDashboard className="h-4 w-4" aria-hidden />,
      matches: ["/requisitions", "/interviews", "/reports"],
    },
    { href: "/candidates", label: "Candidates", icon: <Users className="h-4 w-4" aria-hidden />, matches: [] },
  ];
  if (can.viewAudit(me)) {
    items.push({ href: "/audit", label: "Audit log", icon: <ScrollText className="h-4 w-4" aria-hidden />, matches: [] });
  }
  items.push({ href: "/settings", label: "Settings", icon: <Settings className="h-4 w-4" aria-hidden />, matches: [] });

  const isActive = (item: NavItem) =>
    item.href === "/"
      ? pathname === "/" || item.matches.some((m) => pathname.startsWith(m))
      : pathname === item.href || pathname.startsWith(`${item.href}/`);

  const roles = me?.roles ?? user?.roles ?? [];

  return (
    <div className="flex min-h-[calc(100vh-1.5rem)]">
      <aside className="hidden w-60 shrink-0 flex-col border-r border-border bg-surface lg:flex">
        <div className="flex items-center gap-2 px-5 py-5">
          <span className="flex h-8 w-8 items-center justify-center rounded-md bg-accent text-accent-fg">
            <ShieldCheck className="h-4 w-4" aria-hidden />
          </span>
          <div className="leading-tight">
            <p className="text-sm font-semibold">Interview Console</p>
            <p className="text-[11px] text-fg-subtle">Internal</p>
          </div>
        </div>
        <nav aria-label="Primary" className="flex flex-1 flex-col gap-0.5 px-3">
          {items.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              aria-current={isActive(item) ? "page" : undefined}
              className={cn(
                "flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium transition-colors",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-focus",
                isActive(item) ? "bg-accent-soft text-accent" : "text-fg-muted hover:bg-surface-inset hover:text-fg",
              )}
            >
              {item.icon}
              {item.label}
            </Link>
          ))}
        </nav>
        <div className="border-t border-border px-4 py-4">
          <p className="truncate text-sm font-medium" title={user?.email ?? user?.id}>
            {user?.name ?? user?.email ?? user?.id ?? "Signed in"}
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1">
            {roles.map((role) => (
              <Badge key={role} tone="accent" size="sm">
                {(ROLE_LABELS as Record<string, string>)[role] ?? role}
              </Badge>
            ))}
            {mode === "dev" && (
              <Badge tone="warning" size="sm">
                Dev mode
              </Badge>
            )}
          </div>
          <Button
            variant="ghost"
            size="sm"
            className="mt-3 w-full justify-start px-2"
            leftIcon={<LogOut className="h-4 w-4" aria-hidden />}
            onClick={() => void signOut()}
          >
            Sign out
          </Button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-2 overflow-x-auto border-b border-border bg-surface px-3 py-2 lg:hidden">
          <span className="mr-2 flex items-center gap-1.5 text-sm font-semibold">
            <ShieldCheck className="h-4 w-4 text-accent" aria-hidden />
            Console
          </span>
          <nav aria-label="Primary" className="flex items-center gap-1">
            {items.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                aria-current={isActive(item) ? "page" : undefined}
                className={cn(
                  "flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium whitespace-nowrap",
                  isActive(item) ? "bg-accent-soft text-accent" : "text-fg-muted hover:bg-surface-inset",
                )}
              >
                {item.icon}
                {item.label}
              </Link>
            ))}
          </nav>
          <Button
            variant="ghost"
            size="icon-sm"
            className="ml-auto"
            aria-label="Sign out"
            onClick={() => void signOut()}
          >
            <LogOut className="h-4 w-4" aria-hidden />
          </Button>
        </header>
        <main id="main" className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8">
          {children}
        </main>
      </div>
    </div>
  );
}
