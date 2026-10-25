import type { AskResponse, Meta, ProfileId, ReviewItem } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (res.status === 401) {
    window.location.href = "/login"; // password gate: session missing or expired
    throw new ApiError(401, "Sign in required");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  meta: () => call<Meta>("/api/meta"),
  ask: (question: string, profile: ProfileId, overrides: Record<string, string>) =>
    call<AskResponse>("/api/ask", { method: "POST", body: JSON.stringify({ question, profile, overrides }) }),
  review: () => call<{ items: ReviewItem[] }>("/api/review"),
  decide: (id: string, body: { choice: string; rationale: string; cited: string[]; reviewer: string }) =>
    call<{ id: string }>(`/api/review/${id}`, { method: "POST", body: JSON.stringify(body) }),
};
