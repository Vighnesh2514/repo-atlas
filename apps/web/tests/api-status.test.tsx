import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiHealthProvider, ApiStatusCard } from "@/components/system/api-status";

const HEALTHY_PAYLOAD = {
  status: "ok",
  service: "repo-atlas-api",
  version: "0.1.0",
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function renderCard() {
  return render(
    <ApiHealthProvider>
      <ApiStatusCard />
    </ApiHealthProvider>,
  );
}

describe("ApiStatusCard", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows a loading state while the request is in flight", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    renderCard();

    expect(screen.getByText("Checking")).toBeInTheDocument();
    expect(screen.getByText(/contacting the local api/i)).toBeInTheDocument();
  });

  it("shows the service and version on success", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(HEALTHY_PAYLOAD)));
    renderCard();

    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("repo-atlas-api")).toBeInTheDocument();
    expect(screen.getByText("v0.1.0")).toBeInTheDocument();
    expect(screen.getByText("/api/v1/health")).toBeInTheDocument();
  });

  it("explains the failure and recovers on retry", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(jsonResponse(HEALTHY_PAYLOAD));
    vi.stubGlobal("fetch", fetchMock);

    renderCard();

    expect(await screen.findByText("Unreachable")).toBeInTheDocument();
    expect(screen.getByText(/is the api running/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /retry connection/i }));

    await waitFor(() => expect(screen.getByText("Connected")).toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
