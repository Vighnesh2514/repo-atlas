import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { parseHealthResponse } from "@/lib/api/health";

describe("parseHealthResponse", () => {
  it("accepts a valid payload and keeps only known fields", () => {
    const result = parseHealthResponse({
      status: "ok",
      service: "repo-atlas-api",
      version: "0.1.0",
      unexpected: "ignored",
    });

    expect(result).toEqual({
      status: "ok",
      service: "repo-atlas-api",
      version: "0.1.0",
    });
  });

  it("rejects a non-object payload", () => {
    expect(() => parseHealthResponse(null)).toThrow(ApiError);
    expect(() => parseHealthResponse("ok")).toThrow(ApiError);
    expect(() => parseHealthResponse([1, 2])).toThrow(ApiError);
  });

  it("rejects an unhealthy status", () => {
    expect(() =>
      parseHealthResponse({ status: "degraded", service: "repo-atlas-api", version: "0.1.0" }),
    ).toThrow(/unhealthy/i);
  });

  it("rejects a missing service name", () => {
    expect(() => parseHealthResponse({ status: "ok", version: "0.1.0" })).toThrow(
      /service name/i,
    );
  });

  it("rejects a missing version", () => {
    expect(() => parseHealthResponse({ status: "ok", service: "repo-atlas-api" })).toThrow(
      /version/i,
    );
  });
});
