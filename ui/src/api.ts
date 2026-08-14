/**
 * API client.
 *
 * Same-origin only. There is no configuration that points this at a third-party
 * host: governance B3 requires self-hosted annotation tooling and forbids any
 * commercial SaaS platform touching the corpus.
 */

import type { QueueResponse, Score, ScoreResult } from "./types";

const BASE = "/api";

function authHeaders(token: string): HeadersInit {
  return { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function handle<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // Body was not JSON; the status text stands.
    }
    throw new ApiError(detail, response.status);
  }
  return (await response.json()) as T;
}

export async function nextTask(token: string): Promise<QueueResponse> {
  const response = await fetch(`${BASE}/annotation/next`, {
    method: "POST",
    headers: authHeaders(token),
  });
  return handle<QueueResponse>(response);
}

export async function submitScore(
  token: string,
  assignmentId: string,
  score: Score,
  rationale: string | null,
): Promise<ScoreResult> {
  const response = await fetch(`${BASE}/annotation/score`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({
      assignment_id: assignmentId,
      score,
      rationale: rationale && rationale.trim() ? rationale.trim() : null,
    }),
  });
  return handle<ScoreResult>(response);
}

/**
 * End the session immediately.
 *
 * No reason is sent because none is collected. Protocol C4 gives every annotator
 * the right to stop without stating a reason, and a form field asking why would
 * make that right conditional in practice.
 */
export async function stopSession(token: string): Promise<void> {
  const response = await fetch(`${BASE}/wellbeing/stop`, {
    method: "POST",
    headers: authHeaders(token),
  });
  await handle<unknown>(response);
}
