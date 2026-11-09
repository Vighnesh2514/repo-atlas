import { ApiError, apiFetch } from "@/lib/api/client";

export interface HealthResponse {
  status: "ok";
  service: string;
  version: string;
}

/** Validates the payload at runtime — a 200 response is not trusted blindly. */
export function parseHealthResponse(value: unknown): HealthResponse {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new ApiError("Health check returned an unexpected payload.");
  }

  const record = value as Record<string, unknown>;

  if (record.status !== "ok") {
    throw new ApiError("The API reported an unhealthy status.");
  }
  if (typeof record.service !== "string" || record.service.trim() === "") {
    throw new ApiError("Health response is missing the service name.");
  }
  if (typeof record.version !== "string" || record.version.trim() === "") {
    throw new ApiError("Health response is missing the version.");
  }

  return {
    status: "ok",
    service: record.service,
    version: record.version,
  };
}

export async function fetchHealth(): Promise<HealthResponse> {
  const payload = await apiFetch<unknown>("/api/v1/health", { timeoutMs: 5000 });
  return parseHealthResponse(payload);
}
