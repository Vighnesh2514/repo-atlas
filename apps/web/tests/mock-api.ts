import { vi } from "vitest";

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

export function noContent(): Response {
  return new Response(null, { status: 204 });
}

type Route = (url: string, init: RequestInit | undefined) => Response | undefined | Promise<Response | undefined>;

/**
 * Route-aware fetch stub. Unmatched requests fail loudly with a 404 envelope so
 * tests never accidentally depend on an unmocked endpoint.
 */
export function installFetch(routes: Route[]) {
  const mock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    for (const route of routes) {
      const response = await route(url, init);
      if (response) {
        return response;
      }
    }
    return jsonResponse(
      { error: { code: "unmocked", message: `No mock route for ${url}` } },
      404,
    );
  });

  vi.stubGlobal("fetch", mock);
  return mock;
}

export function repositoryFixture(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    name: "sample-repo",
    root_path: "C:\\projects\\sample-repo",
    is_git: true,
    git_branch: "main",
    status: "ready",
    created_at: "2026-11-09T10:00:00.000Z",
    last_indexed_at: "2026-11-09T10:00:05.000Z",
    index_generation: 1,
    file_count: 6,
    directory_count: 5,
    supported_file_count: 4,
    total_size_bytes: 2048,
    symbol_count: 12,
    import_count: 4,
    dependency_count: 3,
    ...overrides,
  };
}
