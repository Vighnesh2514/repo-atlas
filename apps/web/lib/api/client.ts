/**
 * Minimal typed API client.
 *
 * The browser talks to same-origin `/api/*` only; Next rewrites those requests
 * to the FastAPI process (see next.config.ts). No backend origin or secret is
 * ever present in client code.
 */

/** True when an id came from a generation that has since been replaced. */
export function isStaleGeneration(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    error.code === "stale_generation"
  );
}

export class ApiError extends Error {
  readonly status: number | undefined;
  readonly code: string | undefined;

  constructor(message: string, options: { status?: number; code?: string } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = options.status;
    this.code = options.code;
  }
}

export interface ApiFetchOptions extends RequestInit {
  /** Abort the request after this many milliseconds. Default: 8000. */
  timeoutMs?: number;
}

function readErrorEnvelope(payload: unknown): { message?: string; code?: string } {
  if (typeof payload !== "object" || payload === null) {
    return {};
  }
  const envelope = (payload as { error?: unknown }).error;
  if (typeof envelope !== "object" || envelope === null) {
    return {};
  }
  const record = envelope as Record<string, unknown>;
  return {
    message: typeof record.message === "string" ? record.message : undefined,
    code: typeof record.code === "string" ? record.code : undefined,
  };
}

export async function apiFetch<T>(path: string, options: ApiFetchOptions = {}): Promise<T> {
  const { timeoutMs = 8000, headers, ...init } = options;
  const requestHeaders = new Headers(headers);
  if (!requestHeaders.has("Accept")) {
    requestHeaders.set("Accept", "application/json");
  }

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);

  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      cache: "no-store",
      headers: requestHeaders,
      signal: controller.signal,
    });
  } catch {
    if (controller.signal.aborted) {
      throw new ApiError("The request timed out.");
    }
    throw new ApiError("Network request failed. Is the API running?");
  } finally {
    clearTimeout(timeout);
  }

  const isJson = response.headers.get("content-type")?.includes("application/json") ?? false;
  const payload: unknown = isJson ? await response.json().catch(() => null) : null;

  if (!response.ok) {
    const { message, code } = readErrorEnvelope(payload);
    throw new ApiError(message ?? `Request failed with status ${response.status}.`, {
      status: response.status,
      code,
    });
  }

  return payload as T;
}
