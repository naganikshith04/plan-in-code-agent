export const API: string = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export function apiPort(): string {
  try {
    return new URL(API).port || "80";
  } catch {
    return "8000";
  }
}

export async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API}${path}`, { cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    const message = body?.error?.message ?? `request failed (${res.status})`;
    throw new ApiFailure(res.status, message);
  }
  return (await res.json()) as T;
}

export class ApiFailure extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function postRun(body: Record<string, unknown>): Promise<number> {
  const res = await fetch(`${API}/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new ApiFailure(res.status, data?.error?.message ?? `request failed (${res.status})`);
  return data.run_id as number;
}
