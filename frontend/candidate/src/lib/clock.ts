/**
 * Shared "since joined" clock. Every protocol message and focus event carries `at_ms`,
 * milliseconds since the candidate joined.
 */

let joinedAtWall: number | null = null;

export function markJoined(whenWallMs: number = Date.now()): void {
  joinedAtWall = whenWallMs;
}

export function joinedAt(): number | null {
  return joinedAtWall;
}

export function sinceJoinedMs(): number {
  if (joinedAtWall === null) return 0;
  return Math.max(0, Math.round(Date.now() - joinedAtWall));
}
