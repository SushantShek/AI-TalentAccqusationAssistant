import type { Metadata } from "next";
import { JoinFlow } from "@/components/flow/JoinFlow";

export const metadata: Metadata = {
  title: "Join your interview",
};

export default async function JoinPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <JoinFlow token={decodeURIComponent(token)} />;
}
