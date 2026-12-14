// One way to call the Monicomm API: JSON in, JSON out, any non-2xx answer as an ApiError.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** The server's reason, when it sent one (e.g. why a parse failed). */
    readonly detail?: string,
    /** The server's whole detail, when it is an object ({code, ...}). */
    readonly info?: Record<string, unknown>,
  ) {
    super(message);
  }
}

// FastAPI sends {"detail": "..."}; some routes nest it: {"detail": {"detail": "..."}} or
// {"detail": {"code": "...", ...}}.
function detailOf(body: unknown): string | undefined {
  const d = (body as { detail?: unknown } | null)?.detail;
  if (typeof d === "string") return d;
  const inner = d as { detail?: unknown; code?: unknown } | null;
  if (typeof inner?.detail === "string") return inner.detail;
  return typeof inner?.code === "string" ? inner.code : undefined;
}

function infoOf(body: unknown): Record<string, unknown> | undefined {
  const d = (body as { detail?: unknown } | null)?.detail;
  return d && typeof d === "object" && !Array.isArray(d)
    ? (d as Record<string, unknown>)
    : undefined;
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    const body: unknown = await res.json().catch(() => null);
    throw new ApiError(res.status, `Request failed (${res.status})`, detailOf(body), infoOf(body));
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}
