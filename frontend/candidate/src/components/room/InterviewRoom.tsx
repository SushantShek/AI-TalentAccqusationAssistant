"use client";

import dynamic from "next/dynamic";
import { LoadingScreen } from "@/components/flow/LoadingScreen";
import { MOCK_ROOM } from "@/lib/env";
import type { RoomControllerProps } from "./types";

const loading = () => <LoadingScreen message="Opening the interview room…" />;

// Media and LiveKit code only run in the browser.
const LiveRoom = dynamic(() => import("./LiveRoom").then((m) => m.LiveRoom), { ssr: false, loading });
const MockRoom = dynamic(() => import("./MockRoom").then((m) => m.MockRoom), { ssr: false, loading });

export function InterviewRoom(props: RoomControllerProps) {
  return MOCK_ROOM ? <MockRoom {...props} /> : <LiveRoom {...props} />;
}
